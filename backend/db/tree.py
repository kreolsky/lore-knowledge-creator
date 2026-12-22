"""Document tree traversal (ancestor / descendant walks).

Split out of the former backend/db.py (behavior-preserving).
"""

from __future__ import annotations

from db.pool import get_db
from db.records import extract_id


async def get_ancestor_ids(
    doc_id: str,
    project_id: str | None = None,
    *,
    include_deleted_stop: bool = False,
    through_deleted: bool = False,
    max_depth: int | None = 50,
) -> list[str]:
    """Walk up the document parent chain, returning all IDs including doc_id.

    Stops at soft-deleted ancestors (they break the chain) — or, with
    ``include_deleted_stop=True``, appends the FIRST soft-deleted node and then stops
    (the move/cycle guards' membership semantics); ``through_deleted=True`` walks past
    them (the system-root guards). A dangling parent_id (missing row) is not appended —
    every caller probes only live-row ids. ``seen`` guards a cyclic parent_id by dedupe
    only (a repeat ends the walk; routes/references.py keeps-first on repeats).
    ``max_depth=None`` is the corruption-guard shape: a cap could let a >50-deep move
    escape the INVARIANT(corruption) cycle check.

    # ARCH: walks parent_id by primary key — O(tree depth), NOT O(project size).
    # A full-project scan was ~10x slower on a 144-doc project:
    # real trees are shallow (depth 2-4) while projects hold hundreds of docs, so
    # a few indexed PK lookups beat materializing every row. project_id is accepted
    # for API compatibility but no longer changes the strategy.
    """
    db = await get_db()

    # WHY: depth limit caps the sequential DB round-trips on pathologically
    # deep trees. Why: each level is one PK lookup; 50 bounds the worst case while
    # real trees (depth ≤ ~5) cost only a few ms.
    ids: list[str] = []
    seen: set[str] = set()
    current: str | None = doc_id
    while current and current not in seen and (max_depth is None or len(ids) < max_depth):
        rows = await db.query(
            "SELECT parent_id, deleted_at FROM type::record('documents', $id)",
            {"id": current},
        )
        row = rows[0] if rows else None
        if not isinstance(row, dict):
            break
        if row.get("deleted_at") is not None and not through_deleted:
            if include_deleted_stop:
                ids.append(current)
            break
        seen.add(current)
        ids.append(current)
        parent_raw = row.get("parent_id")
        current = extract_id(parent_raw) if parent_raw else None
    return ids


async def get_descendant_ids(doc_id: str, project_id: str) -> list[str]:
    """Walk down the document tree, returning all descendant IDs (not including doc_id).

    Fetches all project docs in one query, builds children map in memory, BFS.
    Excludes soft-deleted documents.
    """
    return _walk_down(await _project_children_map(project_id), doc_id)


async def get_subtrees_ids(root_ids: list[str], project_id: str) -> set[str]:
    """Every root of `root_ids` plus all its live descendants — ONE project tree
    read for any number of roots (get_descendant_ids reads the tree per call)."""
    if not root_ids:
        return set()
    children_map = await _project_children_map(project_id)
    hidden: set[str] = set(root_ids)
    for root in root_ids:
        hidden.update(_walk_down(children_map, root))
    return hidden


async def _project_children_map(project_id: str) -> dict[str, list[str]]:
    """parent id → live child ids over the whole project (one query)."""
    db = await get_db()
    rows = await db.query(
        "SELECT id, parent_id, deleted_at FROM documents WHERE project_id = $pid",
        {"pid": project_id},
    )
    children_map: dict[str, list[str]] = {}
    for row in (rows or []):
        rid = extract_id(row.get("id"))
        if not rid or row.get("deleted_at") is not None:
            continue
        parent = row.get("parent_id")
        if parent:
            pid = extract_id(parent) if not isinstance(parent, str) or ":" in parent else parent
            if pid:
                children_map.setdefault(pid, []).append(rid)
    return children_map


def _walk_down(children_map: dict[str, list[str]], doc_id: str) -> list[str]:
    """BFS below doc_id over a children map (doc_id itself excluded)."""
    # WHY: depth limit prevents unbounded traversal on deep trees.  Why: a cyclic parent_id (or a pathologically deep chain) would make the recursive walk loop; the hard cap bounds it.
    _MAX_DEPTH = 50
    result: list[str] = []
    queue = children_map.get(doc_id, [])[:]
    seen: set[str] = {doc_id}
    depth = 0
    while queue and depth < _MAX_DEPTH:
        next_queue: list[str] = []
        for cid in queue:
            if cid in seen:
                continue
            seen.add(cid)
            result.append(cid)
            next_queue.extend(children_map.get(cid, []))
        queue = next_queue
        depth += 1
    return result
