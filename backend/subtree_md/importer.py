"""The IMPORT direction — an md-folder zip → a Lore subtree: pass A (empty rows), asset refs, link rewriting, pass B (final content)."""
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from urllib.parse import unquote

import settings
from agent import doc_state
from agent.collab_writes import create_document_via_collab
from artifacts import ARTIFACT_MEDIA_TYPE, HTML_SUFFIXES
from fastapi import HTTPException
from files_util import mime_for_filename, save_upload, validate_magic
from markdown_grammar import EMBED_RE
from markdown_normalize import normalize_markdown

import event_bus
from db import SAFE_ID_RE, get_db
from mentions import rebuild_doc_mentions
from table_serialize import expand_tables, import_gfm_tables
from ydoc_store import set_content

from .common import _LINK_RE, _strip_dims, _sub_async, sanitize_name
from .zip_tree import _decode_md, _prevalidate_tree, _ZipTree, read_zip_tree

# Wiki links: [[Note]], [[Note|alias]], [[Note#heading]]; embeds: ![[Note]].
_WIKI_EMBED_RE = re.compile(r"!\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
_WIKI_LINK_RE = re.compile(r"(?<!\!)\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")


@dataclass
class _ImportDoc:
    """One planned document: where it lives in the zip and what feeds it."""

    doc_id: str
    title: str
    #: zip dir this doc's FILE sits in ("" for the archive root).
    dir_path: str
    #: raw md text (None for a dir whose INDEX/README is absent).
    text: str | None
    tables_json: str = "{}"


async def _create_import_docs(
    root: _ZipTree, *, project_id: str, parent_id: str | None,
    user: dict, scope_root: str | None,
) -> tuple[list[_ImportDoc], dict[str, str], str | None]:
    """Pass A: create every doc row EMPTY (pass B writes final content).

    Returns (docs, path→doc_id map for every importable file/dir, root_id).
    A dir becomes a document (its INDEX.md/README.md is CONTENT, not a child);
    an `X.md` file becomes a leaf titled `X`; an `X.html`/`X.htm` file outside
    `_assets/` becomes an html page titled `X`, created WITH its verbatim
    content (text None — pass B never rewrites a page, mirroring the
    exporter); every other file stays an asset (imported as a reference in
    pass B, never a document)."""
    state = _ImportState(project_id=project_id, user=user, scope_root=scope_root)
    await _walk_zip_docs(root, "", parent_id, state)
    if not state.docs:
        raise HTTPException(
            status_code=400,
            detail="Archive holds no documents to import",
        )
    root_id: str | None = None
    top_dirs = list(root.dirs)
    if len(top_dirs) == 1 and not root.files:
        root_id = state.paths.get(top_dirs[0])
    return state.docs, state.paths, root_id


@dataclass
class _ImportState:
    """Pass-A mutable context: the created docs (tree order) and the
    zip-path → doc-id map every later pass resolves links against."""

    project_id: str
    user: dict
    scope_root: str | None
    docs: list = field(default_factory=list)
    paths: dict = field(default_factory=dict)

    async def create(self, title: str, parent: str | None, dir_path: str,
                     text: str | None, html: str | None = None) -> str:
        created = await create_document_via_collab(
            title=title, content=html or "", parent_id=parent,
            project_id=self.project_id, user=self.user,
            scope_root=self.scope_root,
            media_type=ARTIFACT_MEDIA_TYPE if html is not None else "markdown",
        )
        doc_id = created["doc_id"]
        self.docs.append(_ImportDoc(doc_id=doc_id, title=title,
                                    dir_path=dir_path, text=text))
        return doc_id


async def _walk_zip_docs(
    node: _ZipTree, dir_path: str, parent: str | None, st: _ImportState,
) -> None:
    """Create a document per directory / md / html file, depth-first, children
    alphabetical — mirrors the exporter's sibling order. A DIR doc's
    dir_path is its OWN dir (its INDEX.md lives inside it; links and assets
    resolve relative to it). An `_assets` directory is NOT a document — it
    is the binary bucket (its files become references in pass B and via
    _import_unlinked_assets), so the walk skips it entirely."""
    for name in sorted([*node.dirs, *node.files]):
        if name in node.dirs and name == "_assets":
            continue
        child_path = f"{dir_path}{name}"
        if name in node.dirs:
            sub = node.dirs[name]
            text = None
            for index_name in ("INDEX.md", "README.md"):
                if index_name in sub.files:
                    text = _decode_md(sub.files.pop(index_name), index_name)
                    break
            doc_id = await st.create(name, parent, f"{child_path}/", text)
            st.paths[child_path] = doc_id
            # A vault may link the parent's content file directly
            # (`[f](Folder/INDEX.md)`); both reserved names map to the dir's
            # doc (INDEX wins as content by the pop order above).
            st.paths[f"{child_path}/INDEX.md"] = doc_id
            st.paths[f"{child_path}/README.md"] = doc_id
            await _walk_zip_docs(sub, f"{child_path}/", doc_id, st)
        elif name.lower().endswith((".md", ".markdown")):
            doc_id = await st.create(
                name.rsplit(".", 1)[0], parent, dir_path,
                _decode_md(node.files[name], name),
            )
            st.paths[child_path] = doc_id
        elif name.lower().endswith(HTML_SUFFIXES):
            st.paths[child_path] = await st.create(
                name.rsplit(".", 1)[0], parent, dir_path, None,
                html=_decode_md(node.files[name], name),
            )


class _AssetImporter:
    """Pass-B binary channel: zip path → reference, created once and cached.

    An image lands as an image reference (magic-checked, thumbnail enqueued by
    save_upload); anything else lands as a generic `file` reference. The host
    is the document of the containing directory — an asset never dangles at
    the import root."""

    def __init__(self, *, project_id: str, user: dict):
        self.project_id = project_id
        self.user = user
        self.by_path: dict[str, dict] = {}
        self.count = 0

    async def ref_for(self, zip_path: str, data: bytes,
                      host_id: str) -> dict | None:
        if zip_path in self.by_path:
            return self.by_path[zip_path]
        name = PurePosixPath(zip_path).name
        stem = sanitize_name(PurePosixPath(zip_path).stem) or name
        mime = mime_for_filename(name)
        if mime.startswith("image/"):
            cap = await settings.get("MAX_IMAGE_SIZE_MB")
            if len(data) > cap * 1024 * 1024:
                raise HTTPException(413, detail=f"File too large (max {cap}MB)")
            if not validate_magic(data, mime):
                raise HTTPException(
                    400, detail=f"File content does not match declared type: {name}",
                )
            media = "image"
        else:
            cap = await settings.get("MAX_ARCHIVE_SIZE_MB")
            if len(data) > cap * 1024 * 1024:
                raise HTTPException(413, detail=f"File too large (max {cap}MB)")
            mime = mime or "application/octet-stream"
            media = "file"
        ref_id, result = await save_upload(
            data, mime, name, self.project_id, host_id,
            title=stem, media_type=media, processing_status=None,
            created_by=self.user.get("user_id"),
            created_by_name=self.user.get("name"),
        )
        record = {"ref_id": ref_id, "result": result}
        self.by_path[zip_path] = record
        self.count += 1
        return record


def _asset_dims(record: dict) -> str:
    """The `|WxH` dimension suffix an image embed carries (parity with
    extract_and_replace_images); empty for unknown dims."""
    meta = (record.get("result") or {}).get("file_meta") or {}
    w, h = meta.get("width"), meta.get("height")
    return f"{w}x{h}" if w and h else ""


def _resolve_rel_path(link_dir: str, target: str) -> str:
    """A markdown link target → a normalized in-archive path, or "" when it is
    external (scheme/anchor), malformed, or escapes the archive root."""
    decoded = unquote(target).split("#", 1)[0]
    if (
        not decoded
        or "://" in decoded
        or decoded.startswith(("mailto:", "#", "data:"))
        or "\\" in decoded
        or re.match(r"^[A-Za-z]:", decoded)
        or ".." in PurePosixPath(decoded).parts
    ):
        return ""
    combined = posixpath.normpath(posixpath.join(link_dir, decoded))
    if combined.startswith("..") or combined.startswith("/"):
        return ""
    return combined


def _node_files(root: _ZipTree, path: str) -> bytes | None:
    """The bytes of an in-archive file path, or None when it names no file."""
    node = root
    parts = PurePosixPath(path).parts
    for part in parts[:-1]:
        node = node.dirs.get(part)
        if node is None:
            return None
    return node.files.get(parts[-1])


def _find_asset_by_name(root: _ZipTree, filename: str) -> str | None:
    """First in-archive file NAMED `filename` (Obsidian's vault-wide name
    resolution for `![[pic.png]]`), or None. Deterministic: alphabetical
    depth-first walk."""
    def _walk(node: _ZipTree, dir_path: str) -> str | None:
        for name in sorted(node.files):
            if name == filename:
                return f"{dir_path}{name}"
        for name in sorted(node.dirs):
            found = _walk(node.dirs[name], f"{dir_path}{name}/")
            if found:
                return found
        return None

    return _walk(root, "")


@dataclass
class _StemEntry:
    stem: str
    dir_path: str
    doc_id: str


def _doc_id_by_stem(index: list[_StemEntry], stem: str,
                    from_dir: str) -> str | None:
    """Wiki resolution: a same-folder match wins, else a UNIQUE stem match in
    the whole import; else None — never a guess among duplicates."""
    same = [e for e in index if e.stem == stem and e.dir_path == from_dir]
    if same:
        return same[0].doc_id
    hits = [e for e in index if e.stem == stem]
    return hits[0].doc_id if len(hits) == 1 else None


async def _rewrite_content(
    text: str, doc: _ImportDoc, root: _ZipTree, paths: dict[str, str],
    index: list[_StemEntry], assets: _AssetImporter, asset_host: str,
) -> str:
    """Pass-B text translation for one document: embeds first
    (_rewrite_embeds), then wiki/relative links (_rewrite_links).

    Relative image links and `![[asset]]` embeds → `![alt|WxH](ref:id)`
    (binaries imported once, hosted on the containing dir's doc); wiki
    links/embeds and relative md links → mention links `[t](<id>)` and doc
    embeds `![alt](doc:<id>)`; everything that does not resolve inside the
    import becomes plain text — external URLs stay verbatim."""
    text = await _rewrite_embeds(text, doc, root, paths, index, assets,
                                 asset_host)
    return _rewrite_links(text, doc, paths, index)


async def _rewrite_embeds(
    text: str, doc: _ImportDoc, root: _ZipTree, paths: dict[str, str],
    index: list[_StemEntry], assets: _AssetImporter, asset_host: str,
) -> str:
    """Embed translation: markdown embeds `![alt](path)` (doc target first,
    then asset binary — an in-archive .md is a DOC embed, not a file), then
    Obsidian wiki embeds `![[Note]]` / `![[pic.png]]`."""
    link_dir = doc.dir_path

    async def _asset_record(path: str) -> dict | None:
        data = _node_files(root, path)
        if data is None:
            return None
        return await assets.ref_for(path, data, asset_host)

    async def _embed_repl(m: re.Match) -> str:
        alt, target = m.group(1), m.group(2)
        path = _resolve_rel_path(link_dir, target)
        if path:
            doc_id = paths.get(path)
            if doc_id is not None:
                return f"![{alt}](doc:{doc_id})"
            record = await _asset_record(path)
            if record is not None:
                dims = _asset_dims(record)
                suffix = f"|{dims}" if dims else ""
                return f"![{_strip_dims(alt)}{suffix}](ref:{record['ref_id']})"
            return m.group(0)
        return m.group(0)

    text = await _sub_async(EMBED_RE, _embed_repl, text)
    return await _rewrite_wiki_embeds(text, doc, root, index, assets,
                                      asset_host, _asset_record)


async def _rewrite_wiki_embeds(
    text: str, doc: _ImportDoc, root: _ZipTree, index: list[_StemEntry],
    assets: _AssetImporter, asset_host: str, _asset_record,
) -> str:
    """Obsidian wiki embeds: `![[Note]]` → a doc embed; `![[pic.png]]` → the
    named binary imported as an image ref (vault-wide name resolution)."""
    link_dir = doc.dir_path

    async def _wiki_embed_repl(m: re.Match) -> str:
        target = m.group(1).strip()
        if "." in PurePosixPath(target).name and not target.lower().endswith(
            (".md", ".markdown")
        ):
            path = _find_asset_by_name(root, target.split("#", 1)[0])
            if path is not None:
                record = await _asset_record(path)
                if record is not None:
                    dims = _asset_dims(record)
                    suffix = f"|{dims}" if dims else ""
                    stem = sanitize_name(PurePosixPath(target).stem) or target
                    return f"![{stem}{suffix}](ref:{record['ref_id']})"
            return target
        stem = sanitize_name(target.split("#", 1)[0].strip())
        doc_id = _doc_id_by_stem(index, stem, link_dir)
        return f"![{target}](doc:{doc_id})" if doc_id else target

    return await _sub_async(_WIKI_EMBED_RE, _wiki_embed_repl, text)


def _rewrite_links(
    text: str, doc: _ImportDoc, paths: dict[str, str],
    index: list[_StemEntry],
) -> str:
    """Link translation: wiki links `[[X]]`/`[[X|a]]`/`[[X#h]]`, then relative
    md links — both to bare-id mentions; unresolvable targets become plain
    text, a bare doc id and every external target stay verbatim."""
    link_dir = doc.dir_path

    def _wiki_link_repl(m: re.Match) -> str:
        target, alias = m.group(1), m.group(2)
        display = (alias or target).strip()
        stem = sanitize_name(target.split("#", 1)[0].strip())
        doc_id = _doc_id_by_stem(index, stem, link_dir)
        return f"[{display}]({doc_id})" if doc_id else display

    text = _WIKI_LINK_RE.sub(_wiki_link_repl, text)

    def _md_link_repl(m: re.Match) -> str:
        label, target = m.group(1), m.group(2)
        # A bare doc id is a Lore mention (authored, or just written by the
        # embed pass) — never an in-archive path; leave it verbatim.
        decoded = unquote(target).split("#", 1)[0]
        if SAFE_ID_RE.match(decoded):
            return m.group(0)
        path = _resolve_rel_path(link_dir, target)
        if not path:
            return m.group(0)  # external URL / anchor — verbatim
        doc_id = paths.get(path)
        return f"[{label}]({doc_id})" if doc_id is not None else label

    return _LINK_RE.sub(_md_link_repl, text)


async def import_subtree_zip(
    zip_bytes: bytes, *, project_id: str, parent_id: str | None,
    user: dict, scope_root: str | None = None,
) -> dict:
    """An md-folder zip → a Lore subtree under `parent_id`. Three phases:

    0 — prevalidate every content gate (no row exists yet, so a rejected
    import leaves no partial subtree); A — create every doc row EMPTY (one
    creation factory, so parent validity, the scope wall and unique paths are
    the shared create path's own gates); B — write final content per doc
    (normalize → asset refs → link rewriting → GFM tables) through set_content
    + the mention rebuild, so links and edges exist only once every node does
    (the help-seeder batch pattern).

    Round-trip losses mirror the exporter: ids, manual order, anything outside
    the archive."""
    root = read_zip_tree(zip_bytes)
    await _prevalidate_tree(root, parent_id)
    docs, paths, root_id = await _create_import_docs(
        root, project_id=project_id, parent_id=parent_id, user=user,
        scope_root=scope_root,
    )

    index = [_StemEntry(stem=d.title, dir_path=d.dir_path, doc_id=d.doc_id)
             for d in docs]
    assets = _AssetImporter(project_id=project_id, user=user)
    await _apply_imported_content(
        docs, root, paths, index, assets, parent_id=parent_id,
        project_id=project_id,
    )
    await _import_unlinked_assets(root, paths, assets, parent_id)

    return {
        "status": "applied",
        # The root the import created, as the document it is: `document_id` is
        # what the next tool takes. None when the zip has no single top folder.
        "document_id": root_id,
        "documents": len(docs),
        "references": assets.count,
    }


async def _apply_imported_content(
    docs: list, root: _ZipTree, paths: dict[str, str],
    index: list[_StemEntry], assets: _AssetImporter, *,
    parent_id: str | None, project_id: str,
) -> None:
    """Pass B: write each doc's final content (normalize → asset refs → link
    rewriting → GFM tables LAST) through set_content + the mention rebuild, so
    links and edges exist only once every node does (the help-seeder batch
    pattern).

    The size/remote-image gates repeat the prevalidation belt-fashion on the
    exact bytes that reach the writer."""
    max_md_mb = await settings.get("MAX_MARKDOWN_SIZE_MB")
    for doc in docs:
        if doc.text is None:
            continue
        raw = doc.text.encode("utf-8")
        if len(raw) > max_md_mb * 1024 * 1024:
            raise HTTPException(
                413, detail=f"File too large (max {max_md_mb}MB): {doc.title}.md",
            )
        text = normalize_markdown(doc.text)
        asset_host = _host_for_dir(paths, doc, parent_id)
        text = await _rewrite_content(
            text, doc, root, paths, index, assets, asset_host,
        )
        doc_state.reject_remote_images(text)
        # GFM tables → objects LAST: _rewrite_content emits `![alt|WxH](ref:id)`
        # embeds whose `|` is the sized-image separator, and the remote-image
        # guard reads text — a cell moved into the model is invisible to both.
        text, tables_json = import_gfm_tables(text)
        await _finalize_imported_doc(doc, text, tables_json, project_id)


async def _import_unlinked_assets(
    root: _ZipTree, paths: dict[str, str], assets: _AssetImporter,
    parent_id: str | None,
) -> None:
    """Import every remaining file under an `_assets/` directory as a
    reference on that directory's document (linked ones are already staged by
    pass B; a vault's asset folder must survive the import, linked or not).

    A ROOT-level `_assets/` bucket hosts on the import parent — the same
    host-for-dir rule pass B uses for root-level documents."""

    async def _walk(node: _ZipTree, dir_path: str) -> None:
        for name, sub in node.dirs.items():
            await _walk(sub, f"{dir_path}{name}/")
        trimmed = dir_path.rstrip("/")
        if not trimmed:
            return
        if trimmed == "_assets":
            host = parent_id
        elif trimmed.endswith("/_assets"):
            host = paths.get(trimmed.rsplit("/_assets", 1)[0])
        else:
            return
        if not host:
            return
        for name in sorted(node.files):
            await assets.ref_for(f"{dir_path}{name}", node.files[name], host)

    await _walk(root, "")


def _host_for_dir(paths: dict[str, str], doc: _ImportDoc,
                  parent_id: str | None) -> str:
    """The Lore doc that hosts a doc's directory assets: the DIR doc itself
    when one exists at that level, else the import parent."""
    if doc.dir_path:
        host = paths.get(doc.dir_path.rstrip("/"))
        if host is not None:
            return host
    return parent_id or ""


async def _finalize_imported_doc(doc: _ImportDoc, text: str,
                                 tables_json: str, project_id: str) -> None:
    """Write one imported doc's final content + mention edges — the seeder's
    refresh tail: the ONE canonical content writer, then the mention rebuild
    (on the EXPANDED body — a converted cell's `[t](<id>)` link lives in the
    tables model and is invisible in anchor-form text) and the embed debounce
    signal."""
    await set_content(doc.doc_id, text, persist=True,
                      tables_json=tables_json if tables_json != "{}" else None)
    from ydoc_store import load as load_ydoc

    expanded = expand_tables(await load_ydoc(doc.doc_id))
    db = await get_db()
    await rebuild_doc_mentions(db, "documents", doc.doc_id, expanded)
    if expanded.strip():
        await event_bus.emit("content_flushed", entity_type="doc",
                             entity_id=doc.doc_id, project_id=project_id)
