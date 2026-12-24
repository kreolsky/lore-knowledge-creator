"""Shared insert path for telemetry_event rows.

# SYSTEM: telemetry — append-only diagnostics channel (collab reconnects, perf/lag).
# ARCH: rows are buffered in process and written by one batched INSERT per
#       FLUSH_INTERVAL_S (sooner at FLUSH_ROWS), so diagnostics do not cost a commit per
#       event. Every producer (the REST route, the collab reap, the agent-tool decorator)
#       writes through here so the wire shape never drifts. Each process flushes its own
#       buffer on a normal stop; a hard crash loses at most the buffered rows.

INVARIANT: append-only — this module only ever INSERTs diagnostics rows; it never
mutates application state. Why: telemetry must be safe to drop/clamp and must never
be able to corrupt or 500 a real request path.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone

from db import get_db

logger = logging.getLogger(__name__)

FLUSH_INTERVAL_S = 30.0
# Both the early-flush trigger and the most rows one INSERT carries.
FLUSH_ROWS = 500
# Reached only while an INSERT hangs; rows past it are dropped and logged.
MAX_BUFFERED_ROWS = 5000

_buffer: list[dict] = []
_flush_timer: asyncio.TimerHandle | None = None
_flush_task: asyncio.Task[None] | None = None

# Per-event detail cap shared by EVERY producer (REST ingest, collab reap, the
# @track_agent_tool decorator). Lives here — the leaf imported by all of them — so the
# cap + the truncate sentinel never drift between producers writing the same column.
MAX_DETAIL_BYTES = 4096

# The largest a single scalar value may be and still be PRESERVED when the blob is
# truncated. Short ids (a 36-char run_id, a reference id, a slug) sit well under this;
# a free-form string (content, old_string, a verdict's text) does not — so the
# diagnosis field survives while the noise is dropped. Sized so a couple of dozen short
# scalars still fit the MAX_DETAIL_BYTES cap when kept together.
_MAX_KEEP_SCALAR_BYTES = 256


def _truncate_keep_scalars(detail: dict) -> dict:
    """The truncation outcome for an over-cap dict: keep SHORT SCALAR fields, drop the
    rest, mark the row truncated.

    A verdict batch (or a large edit body) always exceeds the cap, but the SHORT ids
    alongside it (run_id, reference_id, target_doc_id) are the fields a later diagnosis
    reads — so they survive while only the large / non-scalar values are dropped. The
    result is bounded by MAX_DETAIL_BYTES and always carries `_truncated: True` so a
    consumer never mistakes it for the full blob (clamp_detail previously returned
    `{"_truncated": True}` for every oversized batch, dropping the one field — a 36-char
    run_id — that held the answer and making the next occurrence undiagnosable).
    """
    kept: dict = {"_truncated": True}
    # Running byte budget over the serialized form, starting from the marker's footprint.
    budget = MAX_DETAIL_BYTES - len(json.dumps({"_truncated": True}))
    for key, value in detail.items():
        if not isinstance(key, str):
            continue
        # Keep scalars only (str / int / float / bool / None); lists + dicts are the
        # structured noise that blew the cap (a verdicts batch, an edits list).
        if isinstance(value, str):
            ser = json.dumps(value, default=str)
        elif isinstance(value, (int, float, bool)) or value is None:
            ser = json.dumps(value, default=str)
        else:
            continue
        if len(ser) > _MAX_KEEP_SCALAR_BYTES:
            continue  # a scalar but not SHORT (a long string) → drop
        # Marginal serialized cost of `"key":value,` inside the kept object.
        cost = len(key) + len(ser) + 4
        if cost > budget:
            continue
        kept[key] = value
        budget -= cost
    return kept


def clamp_detail(detail: dict) -> dict:
    """Clamp the detail blob to the cap, preserving SHORT SCALAR fields under truncation.

    Shared by all telemetry producers so the clamp is identical everywhere. Has a
    cheap early-exit: a single string value already larger than the cap guarantees the
    serialized form exceeds it, so we skip the full serialize WITHOUT truncating the
    whole blob to the bare marker — the short scalars beside it still survive. When the
    blob IS over cap, only the large / non-scalar values are dropped (`_truncate_keep_
    scalars`), so a 36-char run_id that holds a later diagnosis survives even when a
    sibling verdict batch blows the cap.
    """
    if isinstance(detail, dict):
        if not any(
            isinstance(v, str) and len(v) > MAX_DETAIL_BYTES for v in detail.values()
        ):
            try:
                if len(json.dumps(detail, default=str)) <= MAX_DETAIL_BYTES:
                    return detail
            except (TypeError, ValueError):
                pass  # WHY: non-serializable → fall through to scalar-preserving truncate.
        return _truncate_keep_scalars(detail)
    try:
        if len(json.dumps(detail, default=str)) <= MAX_DETAIL_BYTES:
            return detail
    except (TypeError, ValueError):
        pass  # WHY: detail too large or non-serializable → drop the payload, keep the row.
    return {"_truncated": True}


async def record_telemetry_events(rows: list[dict]) -> int:
    """Buffer telemetry rows for the next batched INSERT. Returns the count buffered.

    Each row is a dict with: category, kind, user_id, optional project_id/entity_id/
    client_ts, and a `detail` object. A returned count is not a write: an INSERT that
    fails later is logged by the flush, never raised to the producer.
    """
    accepted = rows[:max(0, MAX_BUFFERED_ROWS - len(_buffer))]
    if len(accepted) < len(rows):
        logger.warning("telemetry buffer full: dropped %d rows", len(rows) - len(accepted))
    # WHY stamped here: the schema DEFAULT would give every buffered row the flush time
    # and break incident timelines.
    now = datetime.now(timezone.utc)
    _buffer.extend({**row, "created_at": now} for row in accepted)
    _schedule_flush()
    return len(accepted)


async def flush_telemetry() -> None:
    """Write every buffered row, awaiting a flush already in flight. Never raises on a DB error."""
    while _buffer or _flush_running():
        if not _flush_running():
            _start_flush()
        await _flush_task


def _flush_running() -> bool:
    return _flush_task is not None and not _flush_task.done()


def _schedule_flush() -> None:
    """Arm the next flush: now at FLUSH_ROWS, else one timer. A running flush re-arms when done."""
    global _flush_timer
    if not _buffer or _flush_running():
        return
    if len(_buffer) >= FLUSH_ROWS:
        _start_flush()
    elif _flush_timer is None:
        _flush_timer = asyncio.get_running_loop().call_later(FLUSH_INTERVAL_S, _start_flush)


def _start_flush() -> None:
    global _flush_task
    _cancel_timer()
    _flush_task = asyncio.create_task(_write_batch())
    _flush_task.add_done_callback(lambda _: _schedule_flush())


def _cancel_timer() -> None:
    global _flush_timer
    if _flush_timer is not None:
        _flush_timer.cancel()
        _flush_timer = None


async def _write_batch() -> None:
    """INSERT the oldest FLUSH_ROWS rows; what cannot be written is dropped and logged."""
    rows = _buffer[:FLUSH_ROWS]
    del _buffer[:FLUSH_ROWS]
    await _insert_rows(rows)


async def _insert_rows(rows: list[dict]) -> None:
    try:
        db = await get_db()
        await db.query("INSERT INTO telemetry_event $rows", {"rows": rows}, site="telemetry_insert")
    except Exception as e:
        # WHY split: a client can send a value the SDK cannot encode (a lone surrogate, an
        # int past 64 bits, deep nesting), and it must not take other people's rows with it.
        # Encoding fails before anything is sent, so re-inserting cannot double a row; any
        # other error may have been delivered and is never re-issued.
        if isinstance(e, (ValueError, RecursionError)) and len(rows) > 1:
            middle = len(rows) // 2
            await _insert_rows(rows[:middle])
            await _insert_rows(rows[middle:])
            return
        logger.warning("telemetry insert failed (dropped %d rows)", len(rows), exc_info=True)


def reset_for_test() -> None:
    """Drop buffered rows and the armed flush (tests only)."""
    global _flush_task
    _buffer.clear()
    _cancel_timer()
    _flush_task = None
