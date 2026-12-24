"""A subagent child's run — the route + the driver relay (plan
subagent-conversation-view step 1).

GET /api/chat/sessions/{id}/children/{child}/entries answers the driver's
replay of one subagent child's OWN log, read-only. The ACL is two layers:
the route proves the caller may read the PARENT chat and that it is an AI
chat; the driver proves the child is cataloged in that parent's log. These
tests pin the route's layer and the relay's status mapping over the fake
transport (http_pool); the driver's layer is pinned by the plugin's
build-time tests (harness-driver/plugin/test/driver.test.ts, /child-entries)
and driven on gray with two users.
"""

import httpx
import pytest

from db import create_record

_URL = "/api/chat/sessions/{sid}/children/{child}/entries"

#: One cataloged child's reply, as the plugin projects it (ReplayedSession).
_REPLY = {
    "turns": [{
        "frames": [
            {"type": "dsh_event", "kind": "turn/start", "seq": 0, "data": {"turn": 1}},
            {"type": "dsh_event", "kind": "assistant/message", "seq": 2, "data": {
                "message": {"content": [{"type": "text", "text": "done"}]}}},
            {"type": "turn_closed", "seq": 3.9},
        ],
        "end_seq": 3,
    }],
    "tail_seq": 3,
}


class _Resp:
    def __init__(self, status: int, body):
        self.status_code = status
        self._body = body
        self.text = body if isinstance(body, str) else str(body)

    def json(self, **_kw):
        if isinstance(self._body, str):
            raise ValueError("not json")
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=httpx.Request("POST", "http://harness/child-entries"),
                response=httpx.Response(self.status_code),
            )


class _Driver:
    """The driver line behind the shared "driver" pool client: answers keyed
    by child id as (status, body); records every request."""

    def __init__(self, answers: dict[str, tuple[int, object]]):
        self.answers = answers
        self.calls: list[dict] = []

    async def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append(
            {"url": url, "json": json, "headers": headers, "timeout": timeout})
        status, body = self.answers[json["child_id"]]
        return _Resp(status, body)


async def _chat(client, token, pid, **body):
    resp = await client.post(
        "/api/chat/sessions",
        json={"project_id": pid, "model": "test", **body},
        cookies={"lore_session": token},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["session_id"]


async def _get(client, token, sid, child):
    return await client.get(
        _URL.format(sid=sid, child=child), cookies={"lore_session": token})


# TEST-WHY: refused-principal — another user's chat (a FULL project member, not a stranger) gets the uniform 404 before any relay, a note chat 404s for its owner and for the member who may read it, and no cookie is a 401; the owner himself, with the driver line unconfigured, gets an explicit 503 — never an empty run
@pytest.mark.asyncio
async def test_child_entries_refuse_foreign_note_and_anonymous(
    client, test_db, admin_user, regular_user, project_with_doc,
):
    pid, doc_id, _ = project_with_doc
    _, token_a = admin_user
    b_uid, token_b = regular_user
    # B is a FULL member of A's project — membership is not ownership, and
    # for a note chat it IS enough to read (the shared comment thread).
    await create_record("project_members", "test-pm-002", {
        "project_id": pid, "user_id": b_uid, "access_level": "full",
    })
    chat = await _chat(client, token_a, pid, document_id=doc_id)
    note = await _chat(client, token_a, pid, document_id=doc_id, is_note=True)

    foreign = await _get(client, token_b, chat, "child-1")
    assert foreign.status_code == 404
    assert foreign.json()["detail"] == "Chat session not found"
    assert (await client.get(_URL.format(sid=chat, child="child-1"))).status_code == 401

    for token in (token_a, token_b):
        refused = await _get(client, token, note, "child-1")
        assert refused.status_code == 404, "a note chat runs no agent — nothing to open"
        assert refused.json()["detail"] == "Chat session not found"

    # The owner on his own AI chat, with the line UNCONFIGURED (the conftest
    # default): the read is an explicit failure, never "a run with no turns".
    owner = await _get(client, token_a, chat, "child-1")
    assert owner.status_code == 503
    assert owner.json()["detail"] == "The agent timeline could not be read"


# TEST-WHY: pure-logic-edge — the relay's status map over the fake transport: 200 answers the driver's reply raw, 404 and 410 pass through as DISTINCT statuses with the driver's detail, a driver 5xx is one explicit 503; the wire names the chat's LOG lineage (a compaction continuation → its source, an unseeded branch → its seed source) and the child id, under the line's secret
@pytest.mark.asyncio
async def test_child_entries_relay_statuses_wire_and_lineage(
    client, test_db, admin_user, project_with_doc, driver_line_pinned, http_pool,
):
    pid, _, _ = project_with_doc
    _, token = admin_user
    chat = await _chat(client, token, pid)
    continuation = await _chat(client, token, pid)
    await test_db.query(
        "UPDATE type::record('chat_sessions', $id) SET compacted_from = $src",
        {"id": continuation, "src": chat},
    )
    branch = await _chat(client, token, pid)
    await test_db.query(
        "UPDATE type::record('chat_sessions', $id) "
        "SET seed_source_session = $src, seed_source_seq = 5",
        {"id": branch, "src": chat},
    )

    driver = _Driver({
        "child-ok": (200, _REPLY),
        "child-other": (404, {"detail": "child not cataloged in session"}),
        "child-gone": (410, {"detail": "child session log is gone"}),
        "child-broken": (502, "Error: read EIO"),
    })
    http_pool("driver", driver)

    for sid in (chat, continuation, branch):
        ok = await _get(client, token, sid, "child-ok")
        assert ok.status_code == 200, ok.text
        assert ok.json() == _REPLY, "the driver's reply rides raw"
    assert [c["json"]["session_id"] for c in driver.calls[:3]] == [chat, chat, chat], (
        "a continuation and an unseeded branch name the log their turns live under")
    assert all(c["json"]["child_id"] == "child-ok" for c in driver.calls[:3])

    other = await _get(client, token, chat, "child-other")
    assert other.status_code == 404
    assert other.json()["detail"] == "child not cataloged in session"
    gone = await _get(client, token, chat, "child-gone")
    assert gone.status_code == 410, "a deleted run is not 'no such run'"
    assert gone.json()["detail"] == "child session log is gone"
    broken = await _get(client, token, chat, "child-broken")
    assert broken.status_code == 503
    assert broken.json()["detail"] == "The agent timeline could not be read"

    assert driver.calls[0]["url"] == "http://harness:8090/child-entries"
    assert driver.calls[0]["headers"] == {
        "Content-Type": "application/json", "X-Driver-Secret": "s3cr3t",
    }
    assert driver.calls[0]["timeout"] == httpx.Timeout(30.0, connect=10.0), (
        "the shared pool client never lends one site's budget to another")
