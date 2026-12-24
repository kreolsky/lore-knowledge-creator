"""Tests for flush performance optimizations — batch queries, diff mentions, cached baseline.

CRDT: edits ride the pycrdt Y.Doc (no OT push). Tests seed session content via
set_session_text and exercise flush_to_db directly, asserting the same flush
optimizations: batched mention queries, diffed mentions, cached auto-backup
baseline, batched backlink events, and trailing-whitespace no-op.
"""

import pytest
from collab.registry import _get_or_create_session
from helpers import set_session_text

from db import get_db
from table_serialize import create_table_entry


async def _session(doc_id: str, content: str = "Hello world"):
    return await _get_or_create_session("doc", doc_id, content)


# ─── Fix 5: Skip flush when only trailing whitespace differs ─────────────


class TestSkipFlushTrailingWhitespace:
    """Flush must be a no-op when session vs DB differ only by trailing whitespace.

    Why: references are sorted by `updated_at DESC`; a spurious bump on mere
    open re-floats them and inverts the list when opened top-to-bottom.
    """

    @pytest.mark.asyncio
    async def test_flush_skips_when_only_trailing_newline_differs(self, collab_project, _clear_sessions):
        _, doc_id, admin_token, *_ = collab_project
        base = "Reference body"

        session = await _session(doc_id)
        set_session_text(session, base)
        session._dirty = True
        await session.flush_to_db()
        assert session._last_flushed_content == base

        set_session_text(session, base + "\n")
        session._dirty = True
        update_calls = await _count_content_updates(session, doc_id)
        assert update_calls == 0, (
            f"Trailing-newline-only diff should not write to DB, got {update_calls} UPDATEs"
        )
        assert session._dirty is False


class TestEditDuringSave:
    """An edit that lands while a save is in flight is written by the next save."""

    # TEST-WHY: data-loss — a table edit made during a save stayed out of the saved text until a further edit
    @pytest.mark.asyncio
    async def test_table_edit_during_save_reaches_the_row(self, collab_project, _clear_sessions):
        _, doc_id, *_ = collab_project
        session = await _session(doc_id)
        session.stop_periodic_flush()
        set_session_text(session, "Intro ![T](table:t1) end")
        create_table_entry(session.ydoc, "t1", [["head"], ["oldcell"]])
        session._dirty = True

        db = await get_db()
        original_query = db.query
        edited = False

        async def editing_query(q, *args, **kwargs):
            nonlocal edited
            if not edited and "UPDATE" in q and "content = $v" in q:
                edited = True
                create_table_entry(session.ydoc, "t1", [["head"], ["newcell"]])
                session._dirty = True
            return await original_query(q, *args, **kwargs)

        db.query = editing_query
        try:
            await session._flush_if_needed()
            assert edited
            await session._flush_if_needed()
        finally:
            db.query = original_query

        rows = await original_query(
            "SELECT VALUE content FROM type::record('documents', $id)", {"id": doc_id}
        )
        assert "newcell" in str(rows)


async def _count_content_updates(session, doc_id: str) -> int:
    """Run flush_to_db with db.query patched; count UPDATE ... SET content queries for doc_id."""
    db = await get_db()
    original_query = db.query
    count = 0

    async def counting_query(q, *args, **kwargs):
        nonlocal count
        params = args[0] if args else kwargs.get("vars") or {}
        if isinstance(q, str) and "UPDATE" in q and "content = $v" in q:
            if isinstance(params, dict) and params.get("id") == doc_id:
                count += 1
        return await original_query(q, *args, **kwargs)

    db.query = counting_query
    try:
        await session.flush_to_db()
    finally:
        db.query = original_query
    return count
