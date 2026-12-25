"""Removal of surplus document chunks — the worker half of SYSTEM: vector-purge."""
from __future__ import annotations

import asyncio
import logging

from agent_config_seed import is_help_doc_id
from embedding_coverage import _chunk_limits
from markdown_chunker import chunk_markdown
from vector_purge import SURPLUS_SQL, is_superseded, purge_chunks

from db import get_db
from embeddings import _fetch_reembed_parent
from jobs.tasks.embed import _enqueue_capped

logger = logging.getLogger(__name__)


async def purge_document_chunks_task(ctx, document_ids: list[str] | None = None) -> None:
    """Remove the surplus chunks of these documents, or of every document (the
    hourly cron: it recovers a lost post or a killed worker)."""
    db = await get_db()
    surplus = await _documents_with_surplus(db, document_ids)
    if not surplus:
        return
    ids = await db.query(
        "SELECT VALUE meta::id(id) FROM doc_chunks "
        f"WHERE document_id IN $dids AND {SURPLUS_SQL}",
        {"dids": surplus},
    ) or []
    # INVARIANT(data-loss): SURPLUS_SQL is re-checked by every DELETE.
    # Why: a wrong or outdated id list must never strip a live document of its
    # current chunks.
    await purge_chunks(db, "doc_chunks", ids, SURPLUS_SQL, {})
    logger.info("vector purge: removed %d surplus chunks of %d documents", len(ids), len(surplus))


async def _documents_with_surplus(db, document_ids: list[str] | None) -> list[str]:
    """Ids of the documents (among `document_ids`, or all) whose surplus chunks may go.

    WHY folded in Python: a correlated subquery over the corpus takes minutes, see
    the WHY(perf) on embedding_coverage.EMBEDDED_IDS_SQL.
    """
    owners = await db.query(
        "SELECT document_id, math::min(content_version) AS low, "
        "math::max(content_version) AS high FROM doc_chunks "
        + ("WHERE document_id IN $dids " if document_ids is not None else "")
        + "GROUP BY document_id",
        {"dids": document_ids} if document_ids is not None else {},
    ) or []
    if not owners:
        return []
    parents = {p["id"]: p for p in await db.query(
        "SELECT meta::id(id) AS id, project_id, content_version ?? 0 AS version, "
        "deleted_at != NONE AS deleted FROM $ids.map(|$x| type::record('documents', $x))",
        {"ids": [o["document_id"] for o in owners]},
    ) or []}
    surplus, stuck = [], []
    for o in owners:
        parent = parents.get(o["document_id"])
        if parent is None:
            continue
        if not parent["deleted"]:
            if not is_superseded(o["low"], parent["version"]):
                continue
            if is_superseded(o["high"], parent["version"]) and await _still_embeddable(db, parent["id"]):
                stuck.append(parent)
                continue
        surplus.append(parent["id"])
    await _embed_before_purge(stuck)
    return surplus


async def _still_embeddable(db, document_id: str) -> bool:
    """The embedder would produce chunks from the document's current text."""
    if is_help_doc_id(document_id):
        return False
    parent = await _fetch_reembed_parent(db, document_id)
    if parent is None:
        return False
    # WHY a thread: chunking a large document is pure CPU, see embedding_coverage._chunkable_ids.
    return bool(await asyncio.to_thread(
        chunk_markdown, parent.get("content") or "", **await _chunk_limits()))


async def _embed_before_purge(parents: list[dict]) -> None:
    # INVARIANT(data-loss): a live document with text never loses its last chunks
    # before new ones exist. Why: after a version mismatch nobody foresaw, a purge
    # would leave the document out of semantic search with nothing to bring it back.
    # The hourly run repeats the post until the embed lands, then removes the old rows.
    for p in parents:
        logger.warning("vector purge: every chunk of live document %s is surplus; "
                       "it needs a re-embed before the purge", p["id"])
    # Capped like the embed sweep: a mass mismatch drains over several hourly runs.
    await _enqueue_capped(parents)
