"""The EXPORT direction — a Lore subtree → a Markdown-folder zip: tree walk + naming plan, content translation, zip build."""
from __future__ import annotations

import asyncio
import io
import mimetypes
import posixpath
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import settings
from artifacts import is_artifact_row
from collab.registry import get_active_session
from fastapi import HTTPException
from files_util import resolve_stored_file
from markdown_grammar import EMBED_RE
from markdown_normalize import normalize_list_spacing

from db import SAFE_ID_RE, fetch_one, get_db, get_descendant_ids, record_refs
from scope import subtree_doc_ids
from table_serialize import expand_tables
from transclusion_grammar import link_target_id, parse_target

from .common import _LINK_RE, _strip_dims, _sub_async, sanitize_name

# ─── filesystem naming ────────────────────────────────────────────────────────


#: Entry names an import must never mistake for parent content (INDEX/README)
#: or for the assets bucket. Compared on the sanitized stem, case-insensitive.
#: `.obsidian` is deliberately absent: sanitize_name strips the leading dot, so
#: no sanitized stem can carry it, and the importer skips `.obsidian/` dirs at
#: READ time (`_SKIP_DIRS`) — the two guards cannot meet.
RESERVED_STEMS = frozenset({"index", "readme", "_assets"})


def _stem_for(title: str) -> str:
    """Sanitized stem, with reserved entry names escaped (`INDEX` → `INDEX (doc)`).

    # WHY: an exported name that collides with a reserved entry would be
    # silently re-interpreted on import — a doc titled INDEX would land as its
    # PARENT's content, a doc titled _assets as the assets bucket. The suffix
    # keeps the title readable and the round-trip honest (the doc re-imports
    # as `INDEX (doc).md`)."""
    stem = sanitize_name(title)
    if stem.lower() in RESERVED_STEMS:
        stem = f"{stem} (doc)"
    return stem


def _posix_relpath(target: str, start_dir: str) -> str:
    return posixpath.relpath(target, start_dir or ".")


def _rel_link(from_file: str, to_file: str) -> str:
    """URL-encoded relative markdown path from the file `from_file` to
    `to_file` (renders on GitHub AND Obsidian).

    # WHY: the base is the linking FILE's directory, never ExportNode.dir_path —
    # a parent's README.md lives one level BELOW its dir_path, and the importer
    # resolves a dir document's links from its own dir.
    """
    rel = _posix_relpath(to_file, posixpath.dirname(from_file))
    if not rel.startswith("."):
        rel = f"./{rel}"
    return quote(rel, safe="/")


class _Dedup:
    """Per-directory case-insensitive filename dedup (`Title` → `Title (2)`)."""

    def __init__(self) -> None:
        self._used: dict[str, set[str]] = {}

    def unique(self, dir_path: str, stem: str) -> str:
        used = self._used.setdefault(dir_path, set())
        if stem.lower() not in used:
            used.add(stem.lower())
            return stem
        n = 2
        while f"{stem} ({n})".lower() in used:
            n += 1
        candidate = f"{stem} ({n})"
        used.add(candidate.lower())
        return candidate


# ─── export: tree walk + naming plan ──────────────────────────────────────────


@dataclass
class ExportNode:
    doc_id: str
    title: str
    is_dir: bool
    #: zip-relative DIRECTORY this doc's file lives in ("" for the zip root).
    dir_path: str
    #: zip-relative FILE path (`Title.md` leaf / `Title/README.md` parent;
    #: `Title.html` for an html artifact leaf).
    file_path: str
    #: zip-relative assets dir for this doc's inline images (a LEAF shares its
    #: parent dir's bucket — a file cannot own a directory).
    assets_dir: str
    content: str = ""
    #: html artifact leaf: content is served VERBATIM (no link translation,
    #: no spacing normalize — the body is page source, not markdown).
    is_html: bool = False


async def _read_doc_content(doc_id: str, row: dict) -> str:
    """Live-session snapshot first (tables expanded from the session's ydoc),
    else the DB row — the single-doc export pattern, never only the row."""
    session = get_active_session("doc", doc_id)
    if session is not None and session.clients:
        return expand_tables(session.ydoc)
    return row.get("content") or ""


def _group_children(
    ids: list[str], by_id: dict[str, dict], root_id: str, *, is_index_root: bool,
) -> dict[str, list[dict]]:
    """Live child-doc rows grouped by parent over the walked id list.

    References are skipped (an export covers documents only). For an index
    root every doc whose parent_id is NONE is grouped as a CHILD of the index
    (the zip layout: the project under one `<Project name>/` dir) — the ids
    themselves came from the scope helper, which is what excludes the
    top-level system and help roots."""
    children: dict[str, list[dict]] = {}
    for doc_id in ids:
        if doc_id == root_id:
            continue
        row = by_id.get(doc_id)
        if row is None or row.get("is_reference"):
            continue
        parent = row.get("parent_id")
        if not (isinstance(parent, str) and parent) and is_index_root:
            parent = root_id  # top-level doc → child of the index (zip layout)
        if isinstance(parent, str) and parent:
            children.setdefault(parent, []).append(row)
    for kids in children.values():
        kids.sort(key=lambda r: (sanitize_name(r.get("title") or "").lower(),
                                 str(r.get("id"))))
    return children


async def _subtree_children(
    root_id: str, project_id: str,
) -> tuple[dict, dict[str, list[dict]]]:
    """Root row (validated in-project) + live child-doc rows grouped by parent.

    # ARCH (plan "project-index-as-project-face"): an INDEX root exports the
    # whole project. The id list comes from scope.subtree_doc_ids (the index
    # scope: every live doc minus the system and help subtrees) and the
    # archive's face carries the PROJECT's name (not the row's
    # 'project_context.md' title). The id list NEVER comes from a
    # `parent_id IS NONE` query: the system and help roots are themselves
    # top-level, and the scope helper is what excludes them.
    """
    project = await fetch_one("projects", project_id)
    is_index_root = bool(project) and project.get("index_doc_id") == root_id
    if is_index_root:
        ids = await subtree_doc_ids(root_id, project_id)
    else:
        ids = [root_id] + await get_descendant_ids(root_id, project_id)
    db = await get_db()
    refs, params = record_refs("documents", ids)
    rows = await db.query(
        "SELECT meta::id(id) AS id, parent_id, project_id, title, content, "
        f"is_reference, media_type FROM documents WHERE id IN [{refs}] AND deleted_at IS NONE",
        params,
    )
    by_id = {r["id"]: r for r in (rows or [])}
    root_row = by_id.get(root_id)
    if root_row is None or root_row.get("project_id") != project_id:
        raise HTTPException(status_code=404, detail="Document not found")
    if is_index_root:
        root_row = dict(root_row, title=(project or {}).get("name")
                        or root_row.get("title"))
    children = _group_children(ids, by_id, root_id, is_index_root=is_index_root)
    return root_row, children


async def _visit_export_node(row: dict, dir_path: str, *, children: dict,
                             plan: dict, dedup: _Dedup) -> None:
    """Name one doc and recurse: a parent becomes `Title/` + `README.md`, a
    leaf `Title.md` (an html artifact leaf `Title.html`); an empty leaf is
    skipped entirely."""
    doc_id = str(row["id"])
    kids = children.get(doc_id, [])
    content = await _read_doc_content(doc_id, row)
    if not kids and not content.strip():
        return  # empty leaf: skipped entirely
    stem = dedup.unique(dir_path, _stem_for(row.get("title") or ""))
    is_artifact = is_artifact_row(row)
    ext = "html" if is_artifact else "md"
    if kids:
        node_dir = f"{dir_path}{stem}/"
        plan[doc_id] = ExportNode(
            doc_id=doc_id, title=row.get("title") or "Untitled",
            is_dir=True, dir_path=dir_path, file_path=f"{node_dir}README.md",
            assets_dir=f"{node_dir}_assets", content=content,
        )
        for kid in kids:
            await _visit_export_node(kid, node_dir, children=children,
                                     plan=plan, dedup=dedup)
    else:
        plan[doc_id] = ExportNode(
            doc_id=doc_id, title=row.get("title") or "Untitled",
            is_dir=False, dir_path=dir_path,
            file_path=f"{dir_path}{stem}.{ext}",
            assets_dir=f"{dir_path}_assets" if dir_path else "_assets",
            content=content, is_html=is_artifact,
        )


async def plan_export(root_id: str, project_id: str) -> dict[str, ExportNode]:
    """Walk the subtree and produce the naming plan (doc_id → node), in tree
    order. Empty leaves are skipped entirely; a parent with empty content
    keeps its dir but its README.md is omitted at zip time. Siblings are
    alphabetical — manual order is an accepted round-trip loss."""
    root_row, children = await _subtree_children(root_id, project_id)
    plan: dict[str, ExportNode] = {}
    await _visit_export_node(root_row, "", children=children, plan=plan,
                             dedup=_Dedup())
    if not plan:
        raise HTTPException(
            status_code=400,
            detail="Subtree holds nothing to export — the root is an empty leaf",
        )
    return plan


# ─── export: content translation ──────────────────────────────────────────────


_MEDIA_DROP = frozenset({"audio", "video", "file"})


async def _cached_row(cache: dict, doc_id: str) -> dict | None:
    if doc_id not in cache:
        cache[doc_id] = await fetch_one("documents", doc_id)
    return cache[doc_id]


def _read_stored_bytes(row: dict) -> bytes | None:
    """An in-project reference's file bytes, containment-checked against the
    storage root (mirror of the single-doc export's base64 pass)."""
    rel_path = row.get("file_path", "")
    if not rel_path:
        return None
    abs_path = resolve_stored_file(rel_path)
    if abs_path is None:
        return None
    return abs_path.read_bytes()


class _AssetSink:
    """Collects inline-image binaries per node dir and mints unique asset
    filenames (`pic.png`, `pic (2).png`)."""

    def __init__(self) -> None:
        #: zip-relative asset path → bytes
        self.files: dict[str, bytes] = {}
        #: (assets dir, ref id) → link-relative name — the SAME binary linked
        #: from several docs of one directory is staged ONCE and every link
        #: points at the same file.
        self._by_ref: dict[tuple[str, str], str] = {}

    async def add(self, node: ExportNode, ref_id: str, ref_row: dict) -> str | None:
        """Stage one image ref's binary under the node's assets dir; returns
        the link-relative name (`_assets/pic.png`), or None when the binary is
        unreadable (the embed then stays verbatim)."""
        base = f"{node.assets_dir}/" if node.assets_dir else ""
        if not base:
            return None
        seen = self._by_ref.get((base, ref_id))
        if seen is not None:
            return seen
        # WHY to_thread: the disk read of an image binary blocks the event
        # loop for its whole duration, and export runs in the web process.
        data = await asyncio.to_thread(_read_stored_bytes, ref_row)
        if data is None:
            return None
        meta = ref_row.get("file_meta") or {}
        original = str(meta.get("original_name") or "")
        stem = sanitize_name(Path(original).stem) or ref_id[:8]
        ext = Path(original).suffix or (
            mimetypes.guess_extension(str(meta.get("mime_type") or "")) or ".png"
        )
        existing = {PurePosixPath(p).name.lower() for p in self.files
                    if p.startswith(base)}
        candidate = f"{stem}{ext}"
        if candidate.lower() in existing:
            n = 2
            while f"{stem} ({n}){ext}".lower() in existing:
                n += 1
            candidate = f"{stem} ({n}){ext}"
        self.files[f"{base}{candidate}"] = data
        rel = f"_assets/{candidate}"
        self._by_ref[(base, ref_id)] = rel
        return rel


async def _embed_replacement(alt: str, target: str, node: ExportNode,
                             plan: dict[str, ExportNode], project_id: str,
                             row_cache: dict, assets: _AssetSink) -> str | None:
    """The replacement text for one embed, or None = leave verbatim.

    Split rule (plan decision): a target INSIDE the exported subtree becomes a
    relative `![alt](./X.md)` (an Obsidian live embed); a target outside is
    resolved and INLINED as its text one level deep, with the same project
    wall and media rules as the single-doc export (images → assets binary,
    non-image media → dropped, text-bearing → text)."""
    parsed = parse_target(target)
    if parsed is None or parsed["scheme"] == "table":
        # Non-transclusion targets stay as authored; `table:` anchors were
        # already GFM-expanded at read time — a stray one stays verbatim.
        return None
    tid = parsed["id"]
    if parsed["scheme"] in ("doc", "bare-doc") and tid in plan:
        target_node = plan[tid]
        link = _rel_link(node.file_path, target_node.file_path)
        if target_node.is_html:
            # An html artifact is not embeddable md — degrade the embed to a
            # relative LINK to the exported .html file.
            return f"[{alt}]({link})"
        return f"![{alt}]({link})"

    row = await _cached_row(row_cache, tid)
    if row is None or row.get("deleted_at") or row.get("project_id") != project_id:
        return None
    if row.get("is_reference"):
        media = row.get("media_type")
        if media == "image":
            rel = await assets.add(node, tid, row)
            if rel is None:
                return None
            return f"![{_strip_dims(alt)}]({rel})"
        if media in _MEDIA_DROP:
            return ""
        body = row.get("content")
        return body if (body and body.strip()) else None
    if is_artifact_row(row):
        # An html row OUTSIDE the exported subtree never inlines its markup —
        # the alt text stands in (a dangling relative link is worse).
        return alt or (row.get("title") or "")
    body = row.get("content") or ""
    return body if body.strip() else None


def _link_replacement(text: str, target: str, node: ExportNode,
                      plan: dict[str, ExportNode]) -> str | None:
    """The replacement for one `[text](target)` mention, or None = verbatim.

    A doc target inside the subtree becomes a relative link; a doc/ref target
    outside it (or a dead id) becomes PLAIN TEXT — references are never
    exported, and a dangling relative link is worse than no link."""
    parsed = parse_target(target)
    if parsed is None or parsed["scheme"] == "table":
        return None
    tid = link_target_id(parsed["id"])
    if parsed["scheme"] in ("doc", "bare-doc"):
        if tid in plan:
            return f"[{text}]({_rel_link(node.file_path, plan[tid].file_path)})"
        if SAFE_ID_RE.match(tid):
            return text
        return None
    if parsed["scheme"] == "ref" and SAFE_ID_RE.match(tid):
        return text
    return None


async def _translate_content(content: str, node: ExportNode,
                             plan: dict[str, ExportNode], project_id: str,
                             row_cache: dict, assets: _AssetSink) -> str:
    """One document's stored content → the exported file body: spacing
    normalized (the single-doc export entry rule), embeds and mentions mapped
    onto the folder layout."""
    content = normalize_list_spacing(content)

    async def _embed_sub(m: re.Match) -> str:
        repl = await _embed_replacement(
            m.group(1), m.group(2), node, plan, project_id, row_cache, assets,
        )
        return m.group(0) if repl is None else repl

    content = await _sub_async(EMBED_RE, _embed_sub, content)

    def _link_sub(m: re.Match) -> str:
        repl = _link_replacement(m.group(1), m.group(2), node, plan)
        return m.group(0) if repl is None else repl

    return _LINK_RE.sub(_link_sub, content)


# ─── export: zip build + entry point ──────────────────────────────────────────


def _build_zip_bytes(entries: dict[str, bytes]) -> bytes:
    """Deflate the export entries into zip bytes — a SYNC helper by design.

    # WHY: ZIP_DEFLATED over a whole subtree is seconds of CPU; the caller
    # runs it via asyncio.to_thread so the web process's event loop stays
    # free (the image reads in _AssetSink.add are offloaded for the same
    # reason). Entry order is deterministic (sorted) so two exports of the
    # same rows yield identical entry names and bytes — only the zip's
    # timestamps differ, which is why drives compare entries, not hashes."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(entries):
            zf.writestr(name, entries[name])
    return buf.getvalue()


async def export_subtree(*, root_id: str, project_id: str) -> dict:
    """Subtree → zip bytes + counts. Caller owns auth, scope and staging."""
    plan = await plan_export(root_id, project_id)
    row_cache: dict = {}
    assets = _AssetSink()
    for node in plan.values():
        if node.is_html:
            # html artifact leaf: VERBATIM page source — no link translation,
            # no spacing normalize.
            continue
        node.content = await _translate_content(
            node.content, node, plan, project_id, row_cache, assets,
        )

    entries: dict[str, bytes] = {}
    for node in plan.values():
        # README.md is omitted for an empty parent — the dir stays for children.
        if node.content.strip():
            entries[node.file_path] = node.content.encode("utf-8")
    entries.update(assets.files)

    max_mb = await settings.get("MAX_ARCHIVE_SIZE_MB")
    total = sum(len(v) for v in entries.values())
    if total > max_mb * 1024 * 1024:
        raise HTTPException(
            status_code=413, detail=f"Export too large (max {max_mb}MB)",
        )

    zip_bytes = await asyncio.to_thread(_build_zip_bytes, entries)
    return {
        "root_id": root_id,
        "zip_bytes": zip_bytes,
        "filename": f"{sanitize_name(plan[root_id].title)}.zip",
        "documents": len(plan),
        "files": len(entries),
    }
