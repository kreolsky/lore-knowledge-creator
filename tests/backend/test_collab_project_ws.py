"""Tests for the persistent project-level collab WebSocket (join/leave multiplexing).

Covers the multiplexed control plane: connect/auth, per-entity join/leave,
multi-entity routing, document switching, user_joined/user_left broadcast, and
flush-on-leave persistence.

CRDT note: document content travels as binary Yjs sync frames (covered by the
pycrdt + backplane convergence tests and by handle_binary_message in
test_collab_persistence). These tests exercise the JSON control plane and drive
flush content through the session object — they do not reconstruct binary frames.
"""

import json

import pytest
from collab.sync import MSG_SYNC, MSG_SYNC_STEP2, wrap_binary
from helpers import project_collab_url

from deps import MAX_WS_MESSAGE_SIZE

# ─── 1. Connection & Auth ─────────────────────────────────────────────────────


class TestProjectWsConnection:

    def test_heartbeat_echoes_t_for_rtt(self, sync_app, collab_project):
        # WHY: the multiplexed channel must echo heartbeat_ack with the client `t`
        # so the editor can measure per-beat RTT (perf telemetry). A bare `pass`
        # left the `rtt` telemetry kind permanently empty.
        pid, _, admin_token, *_ = collab_project
        with sync_app.websocket_connect(
            project_collab_url(pid, admin_token), cookies={"lore_session": admin_token}
        ) as ws:
            ws.send_text(json.dumps({"type": "heartbeat", "t": 123456, "seq": 7}))
            reply = json.loads(ws.receive_text())
        assert reply["type"] == "heartbeat_ack"
        assert reply["t"] == 123456
        assert reply["seq"] == 7  # the browser's proof that its earlier edits arrived


# ─── 2. Join / Leave Protocol ─────────────────────────────────────────────────


class TestJoinLeave:


    def test_rejoin_after_leave(self, sync_app, collab_project):
        pid, doc_id, admin_token, *_ = collab_project
        with sync_app.websocket_connect(
            project_collab_url(pid, admin_token), cookies={"lore_session": admin_token}
        ) as ws:
            ws.send_text(json.dumps({"type": "join", "entity_type": "doc", "entity_id": doc_id}))
            assert json.loads(ws.receive_text())["type"] == "init"
            ws.send_text(json.dumps({"type": "leave", "entity_id": doc_id}))
            ws.send_text(json.dumps({"type": "join", "entity_type": "doc", "entity_id": doc_id}))
            init2 = json.loads(ws.receive_text())
            assert init2["type"] == "init"
            assert init2["entity_id"] == doc_id


# ─── 7. Auth Per Join ─────────────────────────────────────────────────────────


class TestAuthPerJoin:
    @pytest.mark.asyncio
    async def test_join_entity_from_wrong_project(self, sync_app, client, collab_project, collab_ref_project):
        """Cannot join an entity that belongs to a different project."""
        pid1, _, admin_token, *_ = collab_project
        _, _, ref_id, *_ = collab_ref_project

        with sync_app.websocket_connect(
            project_collab_url(pid1, admin_token), cookies={"lore_session": admin_token}
        ) as ws:
            ws.send_text(json.dumps({"type": "join", "entity_type": "doc", "entity_id": ref_id}))
            msg = json.loads(ws.receive_text())
            assert msg["type"] == "error"


# ─── Protocol gate ────────────────────────────────────────────────────────────


# TEST-WHY: cross-process-contract — a tab running pre-deploy code must be shut out before sync, with the code the new client turns into a reload notice.
@pytest.mark.parametrize("query", ["", "?proto=1", "?proto=", "?proto=5"])
def test_outdated_client_closed_4010_before_sync(sync_app, collab_project, query):
    from routes.collab_project_ws import CLIENT_OUTDATED_CLOSE_CODE
    from starlette.websockets import WebSocketDisconnect

    pid, doc_id, admin_token, *_ = collab_project
    with pytest.raises(WebSocketDisconnect) as exc:
        with sync_app.websocket_connect(
            f"/ws/collab/project/{pid}{query}", cookies={"lore_session": admin_token}
        ) as ws:
            ws.send_text(json.dumps({"type": "join", "entity_type": "doc", "entity_id": doc_id}))
            ws.receive_text()
    assert exc.value.code == CLIENT_OUTDATED_CLOSE_CODE == 4010


# ─── Frame size limit ─────────────────────────────────────────────────────────


# TEST-WHY: data-loss — the browser deletes its only copy of an edit once the flush behind it is answered.
def test_oversized_edit_is_refused_before_the_flush_is_answered(sync_app, collab_project):
    pid, doc_id, admin_token, *_ = collab_project
    edit = bytes([MSG_SYNC, MSG_SYNC_STEP2]) + bytes(MAX_WS_MESSAGE_SIZE)
    with sync_app.websocket_connect(
        project_collab_url(pid, admin_token), cookies={"lore_session": admin_token}
    ) as ws:
        ws.send_text(json.dumps({"type": "join", "entity_type": "doc", "entity_id": doc_id}))
        assert json.loads(ws.receive_text())["type"] == "init"
        ws.send_bytes(wrap_binary(doc_id, MSG_SYNC, edit))
        ws.send_text(json.dumps({"type": "flush", "entity_id": doc_id, "seq": 1}))
        replies = [json.loads(ws.receive_text()) for _ in range(2)]
    assert [(r["type"], r["entity_id"]) for r in replies] == [("edit_refused", doc_id), ("flush_ack", doc_id)]
