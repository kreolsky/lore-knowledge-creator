"""Paced removal of rows that carry an HNSW-indexed vector."""
# SYSTEM: vector-purge — paced mass deletion of doc_chunks / chat_chunks vectors
# ARCH: whoever deletes, empties or re-embeds a document only marks its chunks as surplus (SURPLUS_SQL);
#       purge_document_chunks_task (jobs/tasks/vector_purge.py) removes them in the
#       default worker. The post is a hint, the hourly cron is the guarantee.
from __future__ import annotations

import asyncio
import logging
import time

from jobs import pool as jobs_pool

logger = logging.getLogger(__name__)

PURGE_BATCH = 50
DRAIN_POLL_S = 0.5
DRAIN_TIMEOUT_S = 120

# WHY a process lock: every purge runs in the single default worker, and two
# purges of one table would fill the same index queue. It is held per batch, so a
# small purge does not wait minutes behind a large one.
_table_locks = {"doc_chunks": asyncio.Lock(), "chat_chunks": asyncio.Lock()}

# A doc_chunks row nobody reads any more: its parent is deleted, or is_superseded.
# Evaluated per row against the parent as it is at that moment; a chunk whose parent
# row does not exist is not surplus.
SURPLUS_SQL = (
    "(type::record('documents', document_id).deleted_at != NONE OR content_version "
    "< (type::record('documents', document_id).content_version ?? 0) - 1)"
)


def is_superseded(chunk_version: int, parent_version: int) -> bool:
    """The chunk belongs to an earlier embed of its document.

    WHY the gap of 2: a re-embed that read parent version V stamps every chunk it
    keeps or creates with V + 1 and sets the parent to V + 2. Older data has the
    parent 1 ahead of its chunks or level with them, and neither is superseded.
    """
    return chunk_version < parent_version - 1


async def purge_chunks(db, table: str, ids: list[str], guard: str, params: dict) -> None:
    """Delete `ids` of `table` in paced batches; `guard` is each DELETE's WHERE.

    Raises TimeoutError when the index does not drain; the rows left stay for the
    caller's next run.
    """
    # INVARIANT(perf): a mass deletion of vectors goes through this helper — a batch
    # is deleted only once the index has absorbed the previous one.
    # Why: a compaction batch that removes a vector blocks every search on the table,
    # so one big DELETE stalls everybody's search for tens of seconds. Exceptions, a
    # few rows each: a re-embed's in-transaction DELETE (embeddings.py) and retiring
    # one memory fact (memory/_apply_resolution.py).
    for start in range(0, len(ids), PURGE_BATCH):
        async with _table_locks[table]:
            await _wait_drained(db, table, rows_left=len(ids) - start)
            await db.query(
                f"DELETE $ids.map(|$x| type::record('{table}', $x)) "
                f"WHERE {guard} RETURN NONE",
                {**params, "ids": ids[start:start + PURGE_BATCH]},
            )


async def _wait_drained(db, table: str, rows_left: int) -> None:
    """Return once the table's HNSW index has absorbed the queued changes."""
    deadline = time.monotonic() + DRAIN_TIMEOUT_S
    while True:
        info = await db.query(f"INFO FOR INDEX {table}_embedding_hnsw ON {table}")
        # WHY armed_shards and not `pending`: `pending` counts index-build updates,
        # not queued deletions. WHY 1 and not 0: ordinary writes keep arming a shard.
        if info["building"]["armed_shards"] <= 1:
            return
        if time.monotonic() >= deadline:
            logger.error("vector purge stopped: %s index not drained in %ds, %d rows left, state=%s",
                         table, DRAIN_TIMEOUT_S, rows_left, info["building"])
            raise TimeoutError(f"{table} vector index did not drain")
        await asyncio.sleep(DRAIN_POLL_S)


async def schedule_document_purge(document_ids: list[str]) -> None:
    """Post the removal of these documents' surplus chunks; never raises.

    Call it only after the write that made them surplus has landed: the task
    selects by that state.
    """
    # WHY no job_id: an overlapping run is harmless, while a post collapsed onto a
    # running purge would wait for the hourly run.
    try:
        await jobs_pool.enqueue("purge_document_chunks_task", document_ids)
    except Exception:
        logger.exception("vector purge post failed for %d documents; the hourly run covers them",
                         len(document_ids))
