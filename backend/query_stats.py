"""Per-site query timing aggregation for the shared DB connection.

# SYSTEM: query-stats — in-process aggregation of SurrealDB query latency by call site
# ARCH: Monotonic counters keyed by a `site` label, never reset. Exposed on
#       /api/health next to backplane_publish_failures. No external metrics stack
#       (Prometheus and its peers) at this scale — /api/health + the prod-debug skill is enough.
# ARCH: For the SurrealDB WS protocol the SDK returns the whole result, so there is no
#       observable "first byte" from Python. We record total_ms (wall time from call to
#       return) only. Contention on the shared connection is read indirectly: a site
#       whose max_ms spikes while its own work is cheap is being blocked behind another.
"""
from __future__ import annotations

import asyncio
import logging
import time
from contextvars import ContextVar, Token

logger = logging.getLogger(__name__)

# The default `site` label of a query whose caller named none (db/pool.py _TimedDB).
# Set per unit of work: the route TEMPLATE by main.request_id_middleware, `job:<name>`
# by the worker's job wrapper, `ws:<name>` at each WebSocket entry.
# WHY: asyncio.create_task copies the context, so a background task spawned by a
# request/job keeps its spawner's label — acceptable, it names who started the work.
current_site: ContextVar[str] = ContextVar("query_site", default="unspecified")

# A single slow query on the shared connection blocks the rest, so latency spikes
# correlate. 500 ms is a first guess — revisit the threshold after a week of data.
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


def record_loop_lag(lag_ms: float) -> None:
    """Count one loop stall over the threshold and log it."""
    if lag_ms <= LOOP_LAG_WARN_MS:
        return
    _loop_lag[0] += 1
    _loop_lag[1] += lag_ms
    _loop_lag[2] = max(_loop_lag[2], lag_ms)
    logger.warning("Event loop blocked: %.0fms", lag_ms)


async def loop_lag_probe() -> None:
    """Sleep LOOP_LAG_INTERVAL_S forever; a late wake-up is time the loop was blocked."""
    while True:
        start = time.perf_counter()
        await asyncio.sleep(LOOP_LAG_INTERVAL_S)
        drift_ms = (time.perf_counter() - start - LOOP_LAG_INTERVAL_S) * 1000.0
        record_loop_lag(drift_ms)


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
