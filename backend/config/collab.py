"""Backplane and flush pacing constants (no admin section)."""
# ─── CRDT / Backplane / Job Queue ────────────────────────────────────────────
# Backplane pub/sub publish deadline (seconds). Why: pub/sub fan-out is
# fire-and-forget — every caller (publish_doc_update, event_bus._publish_to_backplane)
# already wraps bp.publish in try/except and treats a failure as a tolerated
# best-effort miss. An UNBOUNDED await here hangs forever on the DinD CI runner
# when the per-loop Redis connection wedges, and pytest-timeout then kills the
# whole suite (120s, no traceback) at whatever test boundary it lands on. Bounding
# it turns a hang into the already-handled TimeoutError → logged warning path.
# A bare constant, not a setting.
BACKPLANE_PUBLISH_TIMEOUT_S = 5.0
# WHY: Redis mandatory; Redis down = service down. No in-process fallback.  Why: the collab backplane + arq job queue both depend on Redis; an in-process fallback would silently drop cross-replica broadcasts/jobs, so a Redis outage is a hard failure, not a degraded one.
# ARCH: Single Redis instance serves both backplane pub/sub and arq job queue —
# disjoint keyspaces (ydoc:/evt: channels vs arq: keys), no collision.

# ─── Collab limits ───────────────────────────────────────────────────────────

BATCH_INTERVAL = 0.05  # Broadcast batching window (seconds)
FLUSH_INTERVAL_SEC = 1  # Periodic flush-loop tick (s); also zombie-client reap cadence
# WHY: minimum spacing between SNAPSHOT DB writes on the periodic path. Why:
# each flush rewrites the FULL documents row (content + ydoc_state binary) — for a
# large doc (0.6MB+) a 1s cadence is ~0.5–1MB/s of KV writes → 20x store
# amplification over days → surreal OOM kill loop (2026-08-12 and 2026-08-15,
# RestartCount 393/9, store 4.2–4.4GB vs ~200MB logical). Durability is NOT
# affected: the append-only ydoc_updates log is the floor (see flush_pipeline.py
# INVARIANT(data-loss)); this only paces the derived snapshot. The gate advances
# on SUCCESSFUL flushes only (FlushPipeline._snapshot_pace_ok) — failed flushes
# keep the 1s retry tick so save_degraded signalling stays fast. The FIRST edit
# of a session flushes immediately (leading edge). Force paths
# (close/leave/handoff/shutdown) bypass pacing entirely.
# A bare constant, not a setting.
FLUSH_SNAPSHOT_MIN_INTERVAL_SEC = 15.0
