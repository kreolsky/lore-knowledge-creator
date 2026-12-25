"""Watchdog against whole-database pauses caused by the full-text index on document text."""
from __future__ import annotations

import logging
import time

from db import get_db

logger = logging.getLogger(__name__)

# WHY: SurrealDB 4.1.5 checks this index for unfolded changes every ~15 s and walks over
# every marker a deleted record left there; with many markers the whole server stops for
# about a second each time. INFO FOR INDEX runs the same walk, so its time is the
# measure. Compacting the table drops the markers; a database restart does not.
_CHECK_SQL = "INFO FOR INDEX idx_documents_fts_content ON documents"
_COMPACT_SQL = "ALTER TABLE documents COMPACT"
_SLOW_MS = 100.0

# The largest timeout the default queue allows (see chat_topics_pair_task in jobs/worker.py).
FTS_COMPACT_TIMEOUT_S = 900
_HOLD_KEY = "fts_compact:hold"
_HOLD_S = 1800


async def fts_compact_task(ctx) -> None:
    """Compact `documents` when the engine's own index check has become slow."""
    redis = ctx["redis"]
    held_s = await redis.ttl(_HOLD_KEY)
    if held_s > 0:
        logger.info("fts compact: a clean-up is running or did not help; next check in %d s", held_s)
        return
    db = await get_db()
    before = await _check_ms(db)
    if before <= _SLOW_MS:
        return
    # INVARIANT: the hold is taken before the clean-up, outlives the job timeout, and is
    # released only by a clean-up that helped.
    # Why: arq's cron lock covers one minute slot, so the next minute's run would start a
    # second clean-up beside a long one; and after a failure, a timeout or a killed worker
    # the engine may still be compacting, so the pause must follow those too.
    if not await redis.set(_HOLD_KEY, "1", nx=True, ex=_HOLD_S):
        logger.info("fts compact: another run has just started the clean-up")
        return
    logger.warning("fts compact: index check took %.0f ms, compacting documents", before)
    start = time.perf_counter()
    await db.query(_COMPACT_SQL)
    took_s = time.perf_counter() - start
    after = await _check_ms(db)
    if after > _SLOW_MS:
        logger.error("fts compact: did not help, index check %.0f ms -> %.0f ms, compaction took "
                     "%.1f s; next attempt in %d min", before, after, took_s, _HOLD_S // 60)
        return
    await redis.delete(_HOLD_KEY)
    logger.warning("fts compact: index check %.0f ms -> %.0f ms, compaction took %.1f s",
                   before, after, took_s)


async def _check_ms(db) -> float:
    """How long the engine's index check takes; a slow answer is measured again.

    WHY the faster of two: the worker shares one connection, and a large answer to another
    job (the hourly embed sweep) delays this one by up to 0.4 s. Markers slow every check.
    """
    first = await _time_check(db)
    return first if first <= _SLOW_MS else min(first, await _time_check(db))


async def _time_check(db) -> float:
    start = time.perf_counter()
    await db.query(_CHECK_SQL)
    return (time.perf_counter() - start) * 1000
