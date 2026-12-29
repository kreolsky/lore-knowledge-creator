"""memory candidates — one row per fact of a thread, with an id that survives the branch pick and
that only its owner can save by."""
from content_hash import hash_content
from memory.chat_candidates import gather_candidates
from test_chat_facts import _disable_only, _key, _session

QUESTION, ANSWER, FACT = "берём Postgres", "Хорошо, Postgres.", "Для сервиса выбрали Postgres"


async def _labelled_chat(db, uid: str, pid: str, persona: str, sid: str, day: int, **session) -> None:
    """A chat of one exchange said on December `day`, labelled with FACT; a branch's rows
    (`thread_id` given) point at the source's as their origin."""
    await db.query(
        "CREATE type::record('chat_sessions', $id) CONTENT $f",
        {"id": sid, "f": {"user_id": uid, "project_id": pid, "title": sid, "model": "m",
                          "origin_persona_id": persona, **session}})
    root = session.get("thread_id")
    for n, (role, text) in enumerate((("user", QUESTION), ("assistant", ANSWER))):
        await db.query(
            "CREATE type::record('messages', $id) SET chat_id = $sid, role = $role, content = $text, "
            "origin_id = $origin, created_at = <datetime>$at",
            {"id": f"{sid}-{n}", "sid": sid, "role": role, "text": text,
             "origin": f"{root}-{n}" if root else None, "at": f"2026-12-{day:02}T10:00:0{n}Z"})
    labelled = hash_content("\x1f".join([hash_content(QUESTION), hash_content(ANSWER)]))
    await db.query(
        "CREATE type::record('chat_tocs', $sid) CONTENT $t",
        {"sid": sid, "t": {
            "user_id": uid, "project_id": pid, "chat_id": sid, "model": "m", "version": 3,
            "frozen_ids": [], "labelled_ids": [f"{sid}-0"], "labelled_hashes": [labelled],
            "topics": [{"title": "БД", "synopsis": "s", "kind": "decision", "frozen": False,
                        "message_ids": [f"{sid}-0"], "facts": [{"text": FACT, "message_id": f"{sid}-0"}]}]}})


async def _memory_persona(db, pid: str) -> None:
    """The persona `ccpersona` with conversation memory on."""
    await db.query(
        "CREATE documents:ccfolder SET project_id = $p, path = 'Personas', title = 'Personas', content = '', "
        "is_system = true, system_role = 'system_prompt'; "
        "CREATE documents:ccpersona SET project_id = $p, path = 'P', title = 'P', parent_id = 'ccfolder', "
        "content = '---\nchat_memory_budget: 1000\n---\nx'", {"p": pid})


# TEST-WHY: cross-process-contract — the worker labels a branch's copy under new message ids and the list re-derives the id on every read: a branched thread must stay ONE row whose id (what a stored decision names) survives another branch becoming the newest, and an edit the worker has not pruned yet must drop the fact.
async def test_a_branched_thread_is_one_row_whose_id_survives_the_branch_pick(
    test_db, admin_user, project_with_doc,
):
    pid, _, uid = project_with_doc
    await _memory_persona(test_db, pid)
    await _labelled_chat(test_db, uid, pid, "ccpersona", "cc-root", 1)
    await _labelled_chat(test_db, uid, pid, "ccpersona", "cc-fork", 2,
                         thread_id="cc-root", forked_from_session="cc-root")

    async def rows() -> list[dict]:
        return await gather_candidates(
            test_db, session_id="cc-asking", session={"user_id": uid, "project_id": pid}, user_id=uid, project_id=pid)

    [first] = await rows()
    assert (first["chat_id"], first["text"], first["roots"]) == ("cc-fork", FACT, {"cc-root"})

    # the older branch is continued and becomes the thread's newest
    await test_db.query(
        "CREATE messages:ccnext SET chat_id = 'cc-root', role = 'user', content = 'дальше', "
        "created_at = <datetime>'2026-12-03T10:00:00Z'")
    [second] = await rows()
    assert (second["chat_id"], second["message_id"]) == ("cc-root", "cc-root-0")
    assert second["candidate_id"] == first["candidate_id"]

    await test_db.query("UPDATE type::record('messages', 'cc-root-0') SET content = 'берём MySQL'")
    assert await rows() == []


# TEST-WHY: refused-principal — a candidate id is caller input that names a private chat: a full member sending another member's id must be refused with nothing stored and the owner's candidate still open, and with `chat-recall` off the owner's own id is refused 403 too.
async def test_a_candidate_id_saves_only_for_its_owner(client, test_db, project_with_doc, regular_user):
    pid, _, uid = project_with_doc
    member = regular_user[0]
    await test_db.query(
        "CREATE type::record('project_members', $id) SET project_id = $pid, user_id = $uid, access_level = 'full'",
        {"id": f"pm-cc-{pid}", "pid": pid, "uid": member})
    await _memory_persona(test_db, pid)
    await _labelled_chat(test_db, uid, pid, "ccpersona", "cc-src", 1)
    calls = {}
    for who, sid in ((uid, "cc-own"), (member, "cc-member")):
        await _session(test_db, sid, who, pid)
        calls[who] = {"Authorization": f"Bearer {await _key(who, pid)}", "X-Agent-Session-Id": sid}

    async def listed(who: str) -> list[str]:
        resp = await client.post("/api/tool/list_memory_candidates", json={}, headers=calls[who])
        assert resp.status_code == 200, resp.text
        return [c["candidate_id"] for c in resp.json()["candidates"]]

    async def save(who: str, cid: str):
        return await client.post("/api/tool/save_chat_facts", headers=calls[who], json={"apply": "auto", "verdicts": [
            {"action": "new", "title": "Сервис: база", "text": FACT, "candidate_ids": [cid]}]})

    [cid] = await listed(uid)
    assert await listed(member) == []
    stolen = await save(member, cid)
    assert stolen.status_code == 400 and cid in stolen.json()["detail"], stolen.text
    assert await test_db.query("SELECT * FROM documents WHERE project_id = $p AND is_memory = true", {"p": pid}) == []
    assert await listed(uid) == [cid]
    try:
        await _disable_only(test_db, "chat-recall")
        assert (await save(uid, cid)).status_code == 403
    finally:
        await test_db.query("DELETE instance_skills")

    own = await save(uid, cid)
    assert own.status_code == 200 and "decisions_error" not in own.json(), own.text
    [mem] = await test_db.query("SELECT VALUE mem FROM documents WHERE project_id = $p AND is_memory = true", {"p": pid})
    assert mem["provenance"]["sources"] == [{"kind": "chat", "id": "cc-src"}]
    assert await listed(uid) == []
