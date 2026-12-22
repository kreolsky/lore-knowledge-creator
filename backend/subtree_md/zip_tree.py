"""The archive gate — import phase 0: everything knowable without a host document is decided here, before a row exists."""
from __future__ import annotations

import io
import re
import stat as stat_mod
import zipfile
from pathlib import PurePosixPath

import settings
from agent import doc_state
from artifacts import HTML_SUFFIXES, assert_artifact_creatable, assert_artifact_size
from fastapi import HTTPException
from files_util import mime_for_filename, validate_magic

_SKIP_DIRS = frozenset({".obsidian", "__MACOSX"})

#: Total-uncompressed headroom over the archive cap for read_zip_tree's bomb
#: fence. WHY: honest md vaults compress a few-fold (text) or barely at all
#: (images are already compressed), so a declared total past this multiple
#: cannot be real input — it is a decompression bomb, and every accepted
#: entry is read fully into memory.
_DECOMP_HEADROOM = 10


class _ZipTree:
    """The imported archive as a directory tree: `files` maps a filename to
    bytes, `dirs` maps a dirname to a nested _ZipTree. Every accepted path is
    RELATIVE, separator-normalized and free of `..`/symlinks (zip-slip is
    rejected at read time, not papered over at walk time)."""

    def __init__(self) -> None:
        self.dirs: dict[str, "_ZipTree"] = {}
        self.files: dict[str, bytes] = {}


def _reject_zip_path(name: str) -> None:
    """Raise 400 on a zip entry that could escape the staging semantics.

    # INVARIANT(security): zip-slip — `..`/absolute/backslash paths and
    # symlink entries are rejected, never normalized. Why: an archive name is
    attacker-controlled; a normalized '..' still names a parent on write, and
    a symlink entry's bytes are a target path, not content."""
    if (
        not name
        or name.startswith("/")
        or "\\" in name
        or re.match(r"^[A-Za-z]:", name)
        or ".." in PurePosixPath(name).parts
    ):
        raise HTTPException(
            status_code=400,
            detail=f"Archive entry has an invalid path: {name!r}",
        )


def read_zip_tree(zip_bytes: bytes) -> _ZipTree:
    """Validate + read the archive into a _ZipTree (Obsidian-shaped vault).

    `.obsidian/` (and `__MACOSX/`) entries are skipped: settings files are a
    documented non-goal of the import. Entries whose DECLARED uncompressed
    size busts the archive cap — per entry, or ×``_DECOMP_HEADROOM`` in
    total — are refused BEFORE any read (a decompression-bomb fence: every
    accepted entry is read fully into memory).
    """
    root = _ZipTree()
    # WHY bootstrap_value (the sync env⊕default leg, the sweep_staging
    # precedent): read_zip_tree is sync, and the compressed side was already
    # live-capped at redeem — this is a fence, not a user-facing quota.
    cap_mb = settings.bootstrap_value("MAX_ARCHIVE_SIZE_MB")
    cap = cap_mb * 1024 * 1024
    declared_total = 0
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for info in zf.infolist():
            mode = info.external_attr >> 16
            if stat_mod.S_ISLNK(mode):
                raise HTTPException(
                    status_code=400,
                    detail=f"Archive entry is a symlink: {info.filename!r}",
                )
            name = info.filename
            if name.endswith("/"):
                continue
            _reject_zip_path(name)
            parts = PurePosixPath(name).parts
            if any(p in _SKIP_DIRS for p in parts[:-1]):
                continue
            if info.file_size > cap:
                raise HTTPException(
                    status_code=413,
                    detail=f"Archive entry too large decompressed "
                           f"(max {cap_mb}MB): {name!r}",
                )
            declared_total += info.file_size
            if declared_total > cap * _DECOMP_HEADROOM:
                raise HTTPException(
                    status_code=413,
                    detail=f"Archive decompresses beyond the allowed total "
                           f"(max {cap_mb * _DECOMP_HEADROOM}MB)",
                )
            data = zf.read(info)
            node = root
            for part in parts[:-1]:
                node = node.dirs.setdefault(part, _ZipTree())
            node.files[parts[-1]] = data
    return root


def _decode_md(data: bytes, name: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(
            status_code=400, detail=f"{name} is not valid UTF-8 text",
        )


def _check_md_file(name: str, path: str, data: bytes, max_md_mb: int) -> None:
    """The pass-B md text gates, on the same bytes: stem, size, remote images."""
    if not name.rsplit(".", 1)[0]:
        raise HTTPException(
            status_code=400,
            detail=f"Markdown file has an empty name: {path!r}",
        )
    if len(data) > max_md_mb * 1024 * 1024:
        raise HTTPException(
            status_code=413,
            detail=f"File too large (max {max_md_mb}MB): {path}",
        )
    doc_state.reject_remote_images(_decode_md(data, path))


def _html_page_entry(path: str, data: bytes, dir_path: str,
                     parent_id: str | None) -> tuple[int, str | None]:
    """An html page outside `_assets/`: sync gates (UTF-8, non-empty) →
    (byte size, parent) for the async artifact size + create gates.

    The parent is the import's `parent_id` at the archive root, else the
    folder's own document (any truthy marker — it exists once pass A runs)."""
    if not _decode_md(data, path).strip():
        raise HTTPException(status_code=400, detail=f"content is empty: {path}")
    return len(data), dir_path or parent_id


async def _prevalidate_tree(root: _ZipTree, parent_id: str | None) -> None:
    """Reject every CONTENT the apply passes would refuse — BEFORE a row exists.

    Pass A creates rows as it walks; a content gate firing mid-apply leaves
    half a subtree with no rollback. Everything knowable without a host
    document is decided here: md size / UTF-8 / remote images / empty md stem
    (the pass-B text gates, on the same bytes), html pages (_html_page_entry
    + the artifact create/size gates), and the `_assets` binaries'
    image/archive caps + magic (the _AssetImporter gates). Residual, accepted:
    a binary OUTSIDE `_assets/` that a document links relatively is still
    imported — and gated — mid-apply."""
    max_md_mb = await settings.get("MAX_MARKDOWN_SIZE_MB")
    max_img_mb = await settings.get("MAX_IMAGE_SIZE_MB")
    max_arc_mb = await settings.get("MAX_ARCHIVE_SIZE_MB")

    # (byte size, parent) per html page: the size cap is async, the walk sync.
    html_pages: list[tuple[int, str | None]] = []
    def _walk(node: _ZipTree, dir_path: str, in_assets: bool) -> None:
        for name, sub in node.dirs.items():
            _walk(sub, f"{dir_path}{name}/", name == "_assets")
        for name, data in node.files.items():
            path = f"{dir_path}{name}"
            if name.lower().endswith((".md", ".markdown")):
                _check_md_file(name, path, data, max_md_mb)
            elif not in_assets and name.lower().endswith(HTML_SUFFIXES):
                html_pages.append(_html_page_entry(path, data, dir_path, parent_id))
            elif in_assets:
                mime = mime_for_filename(name)
                cap_mb = max_img_mb if mime.startswith("image/") else max_arc_mb
                if len(data) > cap_mb * 1024 * 1024:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File too large (max {cap_mb}MB): {path}",
                    )
                if mime.startswith("image/") and not validate_magic(data, mime):
                    raise HTTPException(
                        status_code=400,
                        detail="File content does not match declared type: "
                               f"{name}",
                    )

    _walk(root, "", False)
    for size, parent in html_pages:
        assert_artifact_creatable(parent, False)
        await assert_artifact_size(size)
