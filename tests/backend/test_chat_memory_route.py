"""GET /chat/sessions/{id}/memory — the memory and the recall a chat received:
written once per persona, read back through the visibility wall."""

from routes.chat.completions_harness import _record_chat_block


async def _mk_chat(client, token, pid, doc_id):
    resp = await client.post(
        "/api/chat/sessions",
        json={"project_id": pid, "document_id": doc_id, "model": "test"},
        cookies={"lore_session": token},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["session_id"]


# TEST-WHY: refused-principal — a recorded chat the visibility wall no longer returns is left out of the read, a non-member is denied the record, and each record is written once per persona.
async def test_records_are_written_once_and_read_through_the_wall(
    client, admin_user, regular_user, project_with_doc, test_db,
):
    pid, doc_id, _ = project_with_doc
    _, token = admin_user
    _, other_token = regular_user
    sid = await _mk_chat(client, token, pid, doc_id)
    kept = await _mk_chat(client, token, pid, doc_id)
    gone = await _mk_chat(client, token, pid, doc_id)
    await test_db.query(
        "UPDATE type::record('chat_sessions', $id) SET unindexed = true", {"id": gone})
    fresh = await client.get(f"/api/chat/sessions/{sid}/memory", cookies={"lore_session": token})
    assert fresh.status_code == 200 and fresh.json() == {"memory": None, "recall": None}

    recall = {"message_id": "u1", "persona_id": "P",
              "chats": [{"sid": kept, "date": "2026-11-20"}, {"sid": gone, "date": "2026-11-20"}]}
    stored = await _record_chat_block(sid, "recall", recall, None)
    again = await _record_chat_block(sid, "recall", recall | {"message_id": "u2"}, stored)
    assert again["message_id"] == "u1", "a second send of the same persona keeps the first record"
    switched = await _record_chat_block(sid, "recall", recall | {"persona_id": "Q"}, again)
    assert switched["persona_id"] == "Q", "a persona switch records its own recall"

    off = await _record_chat_block(
        sid, "memory", {"message_id": "u0", "chats": [], "error": "why", "persona_id": "Q"}, None)
    assert off["error"] == "why"
    on = await _record_chat_block(
        sid, "memory", {"message_id": "u1", "chats": [{"sid": kept, "date": "2026-11-19"}],
                        "error": None, "persona_id": "Q"}, off)
    assert on["message_id"] == "u1", "memory's errored record still rebuilds"

    resp = await client.get(f"/api/chat/sessions/{sid}/memory", cookies={"lore_session": token})
    assert resp.status_code == 200, resp.text
    memory, recall_read = resp.json()["memory"], resp.json()["recall"]
    assert [c["sid"] for c in recall_read["chats"]] == [kept], "an unindexed chat is left out"
    assert (recall_read["message_id"], recall_read["hidden"]) == ("u1", 1)
    assert recall_read["chats"][0]["title"] == (await _title(test_db, kept))
    assert [c["sid"] for c in memory["chats"]] == [kept] and (memory["hidden"], memory["error"]) == (0, None)

    resp = await client.get(
        f"/api/chat/sessions/{sid}/memory", cookies={"lore_session": other_token})
    assert resp.status_code == 404, "a non-member must be denied without learning the chat exists"


async def _title(test_db, sid):
    rows = await test_db.query(
        "SELECT title FROM type::record('chat_sessions', $id)", {"id": sid})
    return rows[0]["title"] or ""


async def _chat_row(test_db, sid, uid, pid, **fields):
    await test_db.query(
        "CREATE type::record('chat_sessions', $id) CONTENT $f",
        {"id": sid, "f": {"user_id": uid, "project_id": pid, "title": f"title {sid}",
                          "model": "m", **fields}},
    )


# TEST-WHY: refused-principal — the «Left open» rows a chat's memory read returns come through the visibility wall (a hidden chat's topic is left out and counted) and the session guard (a non-member is denied); a row carries its topic's title and outcome as its table of contents holds them NOW, the recorded title when the topic is gone, and closed_in_this_chat only for this conversation's own close.
async def test_memory_read_carries_the_left_open_threads_as_they_stand_now(
        client, admin_user, regular_user, project_with_doc, test_db,
):
    pid, doc_id, uid = project_with_doc
    _, token = admin_user
    _, other_token = regular_user
    reader = await _mk_chat(client, token, pid, doc_id)
    later = await _mk_chat(client, token, pid, doc_id)  # a continuation of `reader`
    await test_db.query(
        "UPDATE type::record('chat_sessions', $id) SET compacted_from = $from",
        {"id": later, "from": reader})
    for sid in ("m-a1", "m-hid"):
        await _chat_row(test_db, sid, uid, pid)
    await test_db.query("UPDATE type::record('chat_sessions', 'm-hid') SET unindexed = true")
    topics = [
        {"title": "X", "synopsis": "", "message_ids": ["m1"], "frozen": False, "outcome": "done",
         "closed_at": "2026-12-05T00:00:00+00:00", "closed_in": reader},
        {"title": "Y (new title)", "synopsis": "", "message_ids": ["m3"], "frozen": False,
         "outcome": "open"},
    ]
    await test_db.query(
        "CREATE type::record('chat_tocs', 'm-a1') CONTENT $t",
        {"t": {"user_id": uid, "project_id": pid, "chat_id": "m-a1", "model": "m",
               "frozen_ids": [], "labelled_ids": [], "labelled_hashes": [], "topics": topics}},
    )
    memory = {
        "message_id": "u0", "persona_id": "P", "error": None, "regimes": 0,
        "chats": [{"sid": "m-a1", "date": "2026-12-01"}, {"sid": "m-hid", "date": "2026-12-01"}],
        "threads": [{"sid": "m-a1", "message_id": "m1", "title": "X"},
                    {"sid": "m-a1", "message_id": "m3", "title": "Y (old title)"},
                    {"sid": "m-a1", "message_id": "m7", "title": "Gone"},
                    {"sid": "m-hid", "message_id": "m9", "title": "H"}],
    }
    for sid in (reader, later):
        await test_db.query(
            "UPDATE type::record('chat_sessions', $id) SET memory = $m", {"id": sid, "m": memory})

    resp = await client.get(f"/api/chat/sessions/{reader}/memory", cookies={"lore_session": token})
    assert resp.status_code == 200, resp.text
    read = resp.json()["memory"]
    assert read["threads"] == [
        {"sid": "m-a1", "message_id": "m1", "title": "X", "date": "2026-12-01",
         "outcome": "done", "closed_in_this_chat": True},
        {"sid": "m-a1", "message_id": "m3", "title": "Y (new title)", "date": "2026-12-01",
         "outcome": "open", "closed_in_this_chat": False},
        {"sid": "m-a1", "message_id": "m7", "title": "Gone", "date": "2026-12-01",
         "outcome": None, "closed_in_this_chat": False},
    ]
    assert (read["hidden"], [c["sid"] for c in read["chats"]]) == (1, ["m-a1"])

    # a continuation of the closing chat is the same conversation: the close shows there too
    resp = await client.get(f"/api/chat/sessions/{later}/memory", cookies={"lore_session": token})
    assert resp.status_code == 200, resp.text
    assert [t["closed_in_this_chat"] for t in resp.json()["memory"]["threads"]] == [True, False, False]

    resp = await client.get(
        f"/api/chat/sessions/{reader}/memory", cookies={"lore_session": other_token})
    assert resp.status_code == 404, "a non-member must be denied without learning the chat exists"
    # chat_tocs is not in the suite's per-test cleanup — the row goes with the test
    await test_db.query("DELETE type::record('chat_tocs', 'm-a1')")
