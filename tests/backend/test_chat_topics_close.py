"""Closing a «Left open» topic — the labeller's save keeps a close that landed under it,
and `close_topic` reaches only the topics the calling chat received.

Every refusal drives the REFUSED principal: the topic row is present and open, so
only the calling chat's own record (or the visible-set wall) stands between the
call and the write.
"""
import hashlib
import secrets
from datetime import datetime

from jobs.tasks.chat_topics_answer import merge_window
from jobs.tasks.chat_topics_seed import close_stored_topic, save_toc

CHAT = {"sid": "c-close"}
EX = [{"id": m, "hash": f"h-{m}"} for m in ("u1", "u2", "u3")]


def _topic(title: str, ids: list[str], outcome: str = "open", **fields) -> dict:
    return {"title": title, "synopsis": "s", "kind": "question", "outcome": outcome,
            "marks": [], "frozen": False, "message_ids": ids, **fields}


def _toc(topics: list[dict], labelled: list[str], frozen: list[str] | None = None) -> dict:
    return {"frozen_ids": frozen or [], "labelled_ids": labelled, "topics": topics, "version": 3}


async def _stored(db, chat_id: str) -> list[dict]:
    rows = await db.query("SELECT topics FROM type::record('chat_tocs', $cid)", {"cid": chat_id})
    return rows[0]["topics"]


# TEST-WHY: data-loss — a close that lands on the stored toc while the labeller is building its replacement survives save_toc when the re-created topic covers nothing new, and is not re-applied onto a topic that continued or was re-addressed (the labeller's fresh verdict) — and a continued topic's close leaves with the earlier outcome it closed.
async def test_save_toc_keeps_a_close_that_landed_under_the_labeller(test_db):
    await save_toc(test_db, CHAT, "u", "p", "m",
                   _toc([_topic("X", ["u1"]), _topic("W", ["u1"])], ["u1"]), EX)
    # the user closes X from another chat while this chat's re-labelling runs
    assert await close_stored_topic(test_db, CHAT["sid"], "u1", "X", "done", "chat-b",
                                    "2026-12-05T00:00:00+00:00")
    assert not await close_stored_topic(test_db, CHAT["sid"], "u1", "X", "rejected", "chat-c",
                                        "2026-12-06T00:00:00+00:00"), "a closed topic is never re-closed"

    # the labeller re-creates both topics from the same exchanges, unaware of the close
    await save_toc(test_db, CHAT, "u", "p", "m",
                   _toc([_topic("X", ["u1"]), _topic("W", ["u1"])], ["u1"]), EX)
    x, w = await _stored(test_db, CHAT["sid"])
    assert (x["outcome"], x["closed_at"], x["closed_in"]) == ("done", "2026-12-05T00:00:00+00:00", "chat-b")
    assert (w["outcome"], w.get("closed_at")) == ("open", None), "the topic sharing the exchange stays open"

    # the topic continued and the labeller's fresh verdict is `open`: it gained an
    # exchange, so the stored close is not re-applied onto it
    await save_toc(test_db, CHAT, "u", "p", "m",
                   _toc([_topic("X", ["u1", "u2"], "open"), _topic("W", ["u1"])], ["u1", "u2"]), EX)
    x, _ = await _stored(test_db, CHAT["sid"])
    assert (x["outcome"], x.get("closed_at")) == ("open", None)

    # a close the labeller re-addressed (its topic now starts at another exchange)
    # has no successor to move onto
    assert await close_stored_topic(test_db, CHAT["sid"], "u1", "X", "done", "chat-b",
                                    "2026-12-07T00:00:00+00:00")
    await save_toc(test_db, CHAT, "u", "p", "m", _toc([_topic("X", ["u3"])], ["u3"]), EX)
    assert (await _stored(test_db, CHAT["sid"]))[0].get("closed_at") is None

    # the stitch itself: a frozen closed topic joined by its unfrozen continuation
    # takes the continuation's outcome and loses the close; a later `none` keeps it
    chat = [{"id": m, "said": "", "user": "", "asst": ""} for m in ("u1", "u2")]
    closed = _topic("X", ["u1", "u2"], "done", closed_at="2026-12-05T00:00:00+00:00", closed_in="chat-b")
    toc = _toc([closed], ["u1", "u2"], frozen=["u1"])
    reopened = merge_window(toc, chat, ["u2"], [_topic("X", ["u2"], "open")], freeze=False)
    assert (reopened["topics"][0]["outcome"], reopened["topics"][0].get("closed_at")) == ("open", None)
    undecided = merge_window(toc, chat, ["u2"], [_topic("X", ["u2"], "none")], freeze=False)
    assert (undecided["topics"][0]["outcome"], undecided["topics"][0]["closed_in"]) == ("done", "chat-b")


# ─── the tool: only a topic the calling chat received ────────────────────────


async def _key(user_id: str, project_id: str, *, internal: bool = True) -> str:
    from db import create_record

    token = "lore_" + secrets.token_hex(32)
    await create_record("api_keys", f"agent-key-{secrets.token_hex(4)}", {
        "user_id": user_id, "project_id": project_id, "document_id": "",
        "token_hash": hashlib.sha256(token.encode()).hexdigest(),
        "label": "agent", "capabilities": ["agent"], "internal": internal,
    })
    return token


async def _chat(db, sid: str, uid: str, pid: str, **fields) -> None:
    await db.query(
        "CREATE type::record('chat_sessions', $id) CONTENT $f",
        {"id": sid, "f": {"user_id": uid, "project_id": pid, "title": f"title {sid}",
                          "model": "m", **fields}},
    )


async def _toc_row(db, chat_id: str, uid: str, pid: str, topics: list[dict]) -> None:
    await db.query(
        "CREATE type::record('chat_tocs', $id) CONTENT $t",
        {"id": chat_id, "t": {"user_id": uid, "project_id": pid, "chat_id": chat_id, "model": "m",
                              "frozen_ids": [], "labelled_ids": [], "labelled_hashes": [],
                              "topics": topics}},
    )


def _memory(threads: list[dict]) -> dict:
    return {"message_id": "u0", "persona_id": "P", "error": None, "regimes": 0,
            "chats": [{"sid": "a1", "date": "2026-12-01"}], "threads": threads}


async def _close(client, token: str, chat_id: str, message_id: str, outcome: str = "done",
                 session_id: str | None = None):
    headers = {"Authorization": f"Bearer {token}"}
    if session_id:
        headers["X-Agent-Session-Id"] = session_id
    return await client.post("/api/tool/close_topic",
                             json={"chat_id": chat_id, "message_id": message_id, "outcome": outcome},
                             headers=headers)


# TEST-WHY: refused-principal — close_topic writes only a topic the CALLING chat received under «Left open»: an external key, a call without a chat, a chat that received nothing or another topic, and a shared address the titles do not settle are all refused 403 with the topic left open; the chat that received it closes it once, a repeat or a topic no longer open changes nothing, and a chat hidden since is refused.
async def test_close_topic_reaches_only_a_topic_the_calling_chat_received(
        client, test_db, admin_user, project_with_doc):
    pid, _, uid = project_with_doc
    await _chat(test_db, "a1", uid, pid)
    await _toc_row(test_db, "a1", uid, pid, [
        _topic("X", ["m1"]), _topic("W", ["m1"]), _topic("Y", ["m3"]),
        _topic("Z", ["m4"], "none"),
    ])
    received = {"X": {"sid": "a1", "message_id": "m1", "title": "X"},
                "Y": {"sid": "a1", "message_id": "m3", "title": "Y"},
                "W": {"sid": "a1", "message_id": "m1", "title": "W"},
                "Z": {"sid": "a1", "message_id": "m4", "title": "Z"}}
    await _chat(test_db, "b", uid, pid, memory=_memory([received["X"], received["Y"]]))
    await _chat(test_db, "c", uid, pid, memory=_memory([received["Z"]]))
    await _chat(test_db, "d", uid, pid, memory=_memory([received["X"], received["W"]]))
    key = await _key(uid, pid)

    def refused(resp, reason: str) -> None:
        assert resp.status_code == 403, resp.text
        assert reason in resp.json()["detail"]

    refused(await _close(client, await _key(uid, pid, internal=False), "a1", "m1", session_id="b"),
            "only to the in-app assistant")
    refused(await _close(client, key, "a1", "m1"), "not received")
    refused(await _close(client, key, "a1", "m1", session_id="c"), "not received")
    refused(await _close(client, key, "a1", "m3", session_id="c"), "not received")
    refused(await _close(client, key, "no-such-chat", "m1", session_id="b"), "not received")
    # X and W share their first exchange and d received both: the address does not say which
    refused(await _close(client, key, "a1", "m1", session_id="d"), "do not say which one")
    # Z was received, but the labeller has since given it no open outcome: already off the list
    resp = await _close(client, key, "a1", "m4", session_id="c")
    assert resp.status_code == 200 and resp.json() == {"closed": True, "title": "Z"}
    assert [(t["title"], t["outcome"]) for t in await _stored(test_db, "a1")] == [
        ("X", "open"), ("W", "open"), ("Y", "open"), ("Z", "none")], "a refusal or a no-op writes nothing"

    resp = await _close(client, key, "a1", "m1", session_id="b")  # b received X alone at m1
    assert resp.status_code == 200 and resp.json() == {"closed": True, "title": "X"}
    x, w, y, _ = await _stored(test_db, "a1")
    assert (x["outcome"], x["closed_in"]) == ("done", "b")
    assert datetime.fromisoformat(x["closed_at"]).utcoffset() is not None, "when, in UTC"
    assert w["outcome"] == "open" and w.get("closed_at") is None, "the sibling topic is untouched"
    assert (y["outcome"], y.get("closed_at")) == ("open", None)

    again = await _close(client, key, "a1", "m1", outcome="rejected", session_id="b")
    assert again.status_code == 200 and again.json() == {"closed": True, "title": "X"}
    assert (await _stored(test_db, "a1"))[0] == x, "a repeat close is a no-op"
    resp = await _close(client, key, "a1", "m3", outcome="rejected", session_id="b")
    assert resp.status_code == 200 and resp.json() == {"closed": True, "title": "Y"}
    assert (await _stored(test_db, "a1"))[2]["outcome"] == "rejected"

    await test_db.query("UPDATE type::record('chat_sessions', 'a1') SET unindexed = true")
    refused(await _close(client, key, "a1", "m3", session_id="b"), "no longer visible")
    # chat_tocs is not in the suite's per-test cleanup — the row goes with the test
    await test_db.query("DELETE type::record('chat_tocs', 'a1')")
