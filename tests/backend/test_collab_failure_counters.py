"""Tests for the collab catch-all failure counters (plan 1.1).

Every best-effort `except Exception` site in the collab cluster (flush_pipeline,
session, registry) plus event_bus must increment a monotonic counter exposed on
/api/health — a persistent failure that only logs is invisible to monitoring.
Mirrors the backplane_publish_failures model. The flush_to_db failure site
additionally emits a `flush_failure` telemetry row (see
test_collab_flush_degraded.py::TestFlushFailureTelemetry).
"""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from collab.registry import _sessions
from collab.session import CollabSession
from emit_recorder import EmitRecorder
from pycrdt import Doc, Text


def _mk_session(entity_id="d1") -> CollabSession:
    doc = Doc()
    text = doc.get("content", type=Text)
    text += "hello"
    doc._lore_text = text
    return CollabSession(entity_type="doc", entity_id=entity_id, ydoc=doc)


@pytest.fixture(autouse=True)
def _clear_sessions():
    _sessions.clear()
    yield
    _sessions.clear()


class TestFlushPipelineCounters:
    """Every best-effort flush-pipeline guard increments flush_pipeline_failures()."""

    async def test_backup_enqueue_failure_increments_counter(self):
        from collab import flush_pipeline as fp

        session = _mk_session()
        db_mock = AsyncMock()
        db_mock.query = AsyncMock()
        with patch("jobs.pool.enqueue", side_effect=RuntimeError("arq down")):
            before = fp.flush_pipeline_failures()
            # No tables on this doc → the GFM read-model form equals the anchor text.
            await session._flush_pipeline._flush_content_to_db(db_mock, "hello", "{}", "hello")
        assert fp.flush_pipeline_failures() == before + 1

    async def test_compact_failure_increments_counter(self):
        from collab import flush_pipeline as fp

        from ydoc_store import COMPACT_MIN_UPDATES

        session = _mk_session()
        session._updates_since_compact = COMPACT_MIN_UPDATES
        with patch("ydoc_store.maybe_compact", side_effect=RuntimeError("compact boom")):
            with EmitRecorder.active():
                before = fp.flush_pipeline_failures()
                await session._flush_pipeline._handle_flush_success("hello", "{}")
        assert fp.flush_pipeline_failures() == before + 1

    async def test_content_flushed_listener_failure_increments_counter(self):
        from collab import flush_pipeline as fp

        session = _mk_session()

        # The AsyncMock side_effect (an exception instance) is raised INSIDE the awaited
        # coroutine via _with_timeout → wait_for, so the SAME "content_flushed listener
        # failed" except-Exception branch fires and no coroutine is left unawaited.
        with patch(
            "event_bus.emit",
            new_callable=AsyncMock,
            side_effect=RuntimeError("listener exploded"),
        ):
            before = fp.flush_pipeline_failures()
            await session._flush_pipeline._handle_flush_success("hello", "{}")
        assert fp.flush_pipeline_failures() == before + 1

    async def test_degraded_marker_write_failure_increments_counter(self):
        from collab import flush_pipeline as fp

        session = _mk_session()
        session._flush_pipeline._consecutive_flush_failures = fp.FLUSH_DEGRADED_THRESHOLD - 1
        recorded = []

        async def _record(events):
            recorded.extend(events)

        db_mock = AsyncMock()
        db_mock.query = AsyncMock(side_effect=RuntimeError("db down again"))
        with patch("telemetry_store.record_telemetry_events", new=_record):
            before = fp.flush_pipeline_failures()
            await session._flush_pipeline._handle_flush_failure(db_mock)
        assert fp.flush_pipeline_failures() == before + 1
        assert any(e.get("kind") == "flush_failure" for e in recorded)

    async def test_enqueue_failures_increment_counter(self):
        from collab import flush_pipeline as fp

        session = _mk_session()
        with patch("jobs.pool.enqueue", side_effect=RuntimeError("arq down")):
            before = fp.flush_pipeline_failures()
            await session._flush_pipeline._enqueue_handoff_backup("pre", "u1", "U1", "{}")
            assert fp.flush_pipeline_failures() == before + 1

            before = fp.flush_pipeline_failures()
            await session._flush_pipeline._enqueue_last_session_backup("u1", "U1")
            assert fp.flush_pipeline_failures() == before + 1


class TestCollabRegistryCounters:
    """Every best-effort registry guard increments collab_registry_failures()."""

    async def test_load_fallback_increments_counter(self):
        from collab import registry as reg

        with patch("ydoc_store.load", new=AsyncMock(side_effect=RuntimeError("db down"))):
            before = reg.collab_registry_failures()
            doc = await reg._load_ydoc("d1", "fallback content")
        assert reg.collab_registry_failures() == before + 1
        assert doc is not None


class TestEventBusCounters:
    """event_bus best-effort guards increment their own counters."""

    async def _drain(self):
        await asyncio.sleep(0)
        await asyncio.sleep(0)


    async def test_failed_subscription_is_reported_then_retried(self, monkeypatch):
        """One failed SUBSCRIBE costs only its own event type, shows as degraded on
        /api/health, and is retried until its channel has exactly one handler."""
        import backplane
        from routes.health import _health_body

        import event_bus

        class _FlakySub:
            """Refuses one channel once, then takes everything."""

            def __init__(self):
                self.channels = []
                self.refused = False

            async def subscribe(self, channel):
                if channel == "evt:sub_a" and not self.refused:
                    self.refused = True
                    raise ConnectionError("redis blip")
                self.channels.append(channel)

            async def listen(self):
                await asyncio.Event().wait()
                yield

        flaky = backplane.RedisBackplane()
        conn = flaky._conn()
        conn.pub, conn.sub = object(), _FlakySub()
        monkeypatch.setattr(backplane, "get_backplane", lambda: flaky)

        def handler(**kw):
            pass

        for event_type in ("sub_a", "sub_b"):
            event_bus.on(event_type, handler)
        try:
            before = event_bus.backplane_subscription_failures()
            await event_bus.subscribe_backplane_events(retry_s=0.01)
            assert event_bus.backplane_subscription_failures() == before + 1
            assert "evt:sub_b" in conn.sub.channels
            body = _health_body(True, None, True)
            assert body["status"] == "degraded"
            assert body["event_bus_missing_subscriptions"] == ["sub_a"]

            for _ in range(100):
                if not event_bus.missing_backplane_subscriptions():
                    break
                await asyncio.sleep(0.01)
            assert conn.sub.channels.count("evt:sub_a") == 1
            assert len(conn.handlers["evt:sub_a"]) == 1
        finally:
            for event_type in ("sub_a", "sub_b"):
                event_bus.off(event_type, handler)
            conn.listener_task.cancel()
