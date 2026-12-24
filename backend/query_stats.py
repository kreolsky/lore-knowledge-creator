"""Per-site query timing aggregation for the shared DB connection.

# SYSTEM: query-stats — in-process aggregation of SurrealDB query latency by call site
# ARCH: Monotonic counters keyed by a `site` label, never reset. Exposed on
#       /api/health next to backplane_publish_failures. No external metrics stack
#       (Prometheus and its peers) at this scale — /api/health + the prod-debug skill is enough.
# ARCH: For the SurrealDB WS protocol the SDK returns the whole result, so there is no
#       observable "first byte" from Python. We record total_ms (wall time from call to
#       return) only. A site whose max_ms spikes while its own work is cheap was waiting
#       on something else — a busy Python process or a stalled server.
"""
from __future__ import annotations

import asyncio
import gc
import logging
import sys
import threading
import time
from collections import Counter
from contextvars import ContextVar, Token
from pathlib import Path
from types import FrameType

logger = logging.getLogger(__name__)

# The default `site` label of a query whose caller named none (db/pool.py _TimedDB).
# Set per unit of work: the route TEMPLATE by main.request_id_middleware, `job:<name>`
# by the worker's job wrapper, `ws:<name>` at each WebSocket entry.
# WHY: asyncio.create_task copies the context, so a background task spawned by a
# request/job keeps its spawner's label — acceptable, it names who started the work.
current_site: ContextVar[str] = ContextVar("query_site", default="unspecified")

# 500 ms is a first guess — revisit the threshold after a week of data.
QUERY_WARN_MS = 500.0

# site -> [count, total_ms, max_ms]. Monotonic; never reset.
_stats: dict[str, list[float]] = {}


def record_query(site: str, elapsed_ms: float) -> None:
    """Record one query's wall-clock time under a call-site label."""
    bucket = _stats.setdefault(site, [0.0, 0.0, 0.0])
    bucket[0] += 1
    bucket[1] += elapsed_ms
    if elapsed_ms > bucket[2]:
        bucket[2] = elapsed_ms
    if elapsed_ms > QUERY_WARN_MS:
        logger.warning("Slow DB query: site=%s %.0fms", site, elapsed_ms)


def set_site(label: str) -> Token[str]:
    """Label every unlabelled query of the current context with `label`."""
    return current_site.set(label)


# Event-loop lag probe. A blocked loop stretches every in-flight query's wall time, so
# a `Slow DB query` line alone cannot tell a DB stall from a Python stall; this probe
# can. One per process (web lifespan, worker on_startup).
LOOP_LAG_INTERVAL_S = 0.1
LOOP_LAG_WARN_MS = 250.0
# [count, total_ms, max_ms] of drifts over LOOP_LAG_WARN_MS. Monotonic; never reset.
_loop_lag: list[float] = [0.0, 0.0, 0.0]


# The sampler thread's tick, and the lag from which it starts reading the loop's stack:
# below LOOP_LAG_WARN_MS, so a stall that just crosses it already has samples.
_SAMPLE_TICK_S = 0.05
_SAMPLE_FROM_S = 0.1
_APP_ROOT = f"{Path(__file__).resolve().parent}/"


def record_loop_lag(lag_ms: float, where: str) -> None:
    """Count one loop stall and log it with what held the loop."""
    _loop_lag[0] += 1
    _loop_lag[1] += lag_ms
    _loop_lag[2] = max(_loop_lag[2], lag_ms)
    logger.warning("Event loop blocked: %.0fms %s", lag_ms, where)


def _describe_stack(frame: FrameType | None) -> str:
    """`file:line function` of the innermost frame and the four nearest of our own."""
    frames: list[tuple[bool, str]] = []
    while frame is not None:
        path = frame.f_code.co_filename
        ours = path.startswith(_APP_ROOT) and "site-packages" not in path
        short = path.removeprefix(_APP_ROOT) if ours else "/".join(path.split("/")[-2:])
        frames.append((ours, f"{short}:{frame.f_lineno} {frame.f_code.co_name}"))
        frame = frame.f_back
    own = [text for ours, text in frames[1:] if ours][:4]
    return " < ".join([text for _, text in frames[:1]] + own)


def _describe_stall(samples: Counter[str], gc_ms: float) -> str:
    """The stack seen most often during one stall, and the garbage collector's share."""
    gc_part = f" gc={gc_ms:.0f}ms" if gc_ms >= 1 else ""
    if not samples:
        # One C call (or the collector) kept the interpreter lock, so the sampler
        # never ran; or the whole process was paused.
        return f"at unknown (no sample){gc_part}"
    stack, hits = samples.most_common(1)[0]
    return f"at {stack} ({hits} of {samples.total()} samples){gc_part}"


async def loop_lag_probe() -> None:
    """Sleep LOOP_LAG_INTERVAL_S forever; a late wake-up is time the loop was blocked.

    # WHY a thread beside the coroutine: once the coroutine wakes, the code that held
    # the loop is gone. Only another thread can read the loop's stack during the stall.
    """
    loop_thread = threading.get_ident()
    stop = threading.Event()
    samples: Counter[str] = Counter()
    started = time.perf_counter()
    gc_started = gc_ms = 0.0

    def sample_stalls() -> None:
        while not stop.wait(_SAMPLE_TICK_S):
            if time.perf_counter() - started - LOOP_LAG_INTERVAL_S > _SAMPLE_FROM_S:
                frame = sys._current_frames().get(loop_thread)
                # During a collection the innermost frame is our own callback; its
                # caller is the code the collector interrupted.
                if frame is not None and frame.f_code is time_gc.__code__:
                    frame = frame.f_back
                samples[_describe_stack(frame)] += 1

    def time_gc(phase: str, _info: dict[str, int]) -> None:
        nonlocal gc_started, gc_ms
        if phase == "start":
            gc_started = time.perf_counter()
        else:
            gc_ms += (time.perf_counter() - gc_started) * 1000.0

    threading.Thread(target=sample_stalls, name="loop-lag-sampler", daemon=True).start()
    gc.callbacks.append(time_gc)
    try:
        while True:
            samples.clear()
            gc_ms = 0.0
            started = time.perf_counter()
            await asyncio.sleep(LOOP_LAG_INTERVAL_S)
            drift_ms = (time.perf_counter() - started - LOOP_LAG_INTERVAL_S) * 1000.0
            if drift_ms > LOOP_LAG_WARN_MS:
                record_loop_lag(drift_ms, _describe_stall(samples.copy(), gc_ms))
    finally:
        stop.set()
        gc.callbacks.remove(time_gc)


def loop_lag_snapshot() -> dict[str, float]:
    """Return {count, total_ms, max_ms} of this process's loop stalls for /api/health."""
    return {
        "count": int(_loop_lag[0]),
        "total_ms": round(_loop_lag[1], 2),
        "max_ms": round(_loop_lag[2], 2),
    }


def snapshot() -> dict[str, dict[str, float]]:
    """Return a {site: {count, total_ms, max_ms}} copy for /api/health."""
    return {
        site: {
            "count": int(b[0]),
            "total_ms": round(b[1], 2),
            "max_ms": round(b[2], 2),
        }
        for site, b in _stats.items()
    }


def reset_for_test() -> None:
    """Clear all recorded stats (tests only)."""
    _stats.clear()
    _loop_lag[:] = [0.0, 0.0, 0.0]
