"""An html page's live data: who gets it, and every way it must be refused.

# See SYSTEM: page-live-data. The source is the real local HTTPS echo server of
# test_user_secrets_tools.py, so the key really leaves, comes back echoed, and
# must not reach the viewer or Redis.
"""
import base64
import json
import secrets

import pytest
from helpers import make_token, pin_artifact_origin, pin_tool_gates
from test_html_artifacts import _create_html, _make_agent_key, _make_doc
from test_user_secrets_tools import (  # noqa: F401
    SECRET_VALUE,
    _hdr,
    _make_key,
    _store_secret,
    echo,
)

DRIVER = "drv-s3cret"


def _page(queries: dict) -> str:
    return (
        "<!doctype html><title>Live</title>"
        f'<script type="application/lore-queries">{json.dumps(queries)}</script>'
    )


async def _set_source(test_db, doc_id: str, queries: dict) -> None:
    await test_db.query(
        "UPDATE type::record('documents', $id) SET content = $c",
        {"id": doc_id, "c": _page(queries)},
    )


async def _setup(client, test_db, admin_user, project_with_doc, port, monkeypatch):
    """(page id, console key, secret name, base url): a page with one query."""
    pin_artifact_origin(monkeypatch)
    pin_tool_gates(monkeypatch, outbound_cidrs="127.0.0.0/8", driver_secret=DRIVER)
    pid, _, uid = project_with_doc
    parent = await _make_doc(client, admin_user[1], pid, "Host")
    base = f"https://127.0.0.1:{port}/stat"
    created = await _create_html(
        client, await _make_agent_key(test_db, uid, pid), pid, parent, "Live",
        _page({"visits": {"url": base + "/data?ids=1&from={from}"}}),
    )
    assert created.status_code == 200, created.text
    name = f"k-{secrets.token_hex(3)}"
    await _store_secret(test_db, uid, name, [f"127.0.0.1:{port}"])
    return created.json()["document_id"], await _make_key(uid, pid, internal=True), name, base


async def _connect(client, key, doc_id, name, *addresses, approved=True):
    headers = {**_hdr(key), "X-Driver-Secret": DRIVER}
    if approved:
        headers["X-Agent-Verdict"] = "allowed-once"
    return await client.post("/api/tool/connect_page_data", headers=headers, json={
        "document_id": doc_id, "apply": "auto",
        "sources": [{"secret": name, "address": a} for a in addresses],
    })


async def _member(test_db, pid, access):
    from db import create_record

    uid = f"pld-{secrets.token_hex(4)}"
    await create_record("users", uid, {
        "name": uid, "email": f"{uid}@test.com", "password_hash": "x", "role": "user",
    })
    await create_record("project_members", f"m-{uid}", {
        "project_id": pid, "user_id": uid, "access_level": access,
    })
    return uid, {"lore_session": make_token(uid, uid, "user", f"{uid}@test.com")}


async def _guest(client, doc_id, name="visits", variables=None):
    client.cookies.clear()
    return await client.post(f"/api/public/documents/{doc_id}/data", json={
        "name": name, "vars": {"from": "2026-01-01"} if variables is None else variables,
    })


# TEST-WHY: cross-process-contract — over the real HTTP, SurrealDB, Redis and source path a guest spends another person's key through a published page: only the declared query, only inside the connected address, and never sees the key.
@pytest.mark.asyncio
async def test_guest_query_walls(client, test_db, admin_user, project_with_doc, echo, monkeypatch):  # noqa: F811
    import redis_pool

    doc, key, name, base = await _setup(
        client, test_db, admin_user, project_with_doc, echo.port, monkeypatch)
    pid, _, _ = project_with_doc
    connected = await _connect(client, key, doc, name, base + "/data?ids=1")
    assert connected.json()["status"] == "connected", connected.text

    assert (await _guest(client, doc)).status_code == 404, "an unpublished page answered"
    shared = await client.post(
        f"/api/projects/{pid}/documents/{doc}/shares", json={"scope": "doc"},
        cookies={"lore_session": admin_user[1]},
    )
    assert shared.status_code == 200, shared.text

    # The echo hands the key back in several encodings: none is served or cached.
    first = await _guest(client, doc)
    assert first.status_code == 200, first.text
    assert echo.log[-1]["headers"]["authorization"] == f"Bearer {SECRET_VALUE}"
    assert first.json()["data"]["headers"]["authorization"] == "Bearer [secret]"
    redis = await redis_pool.get_redis()
    cached = [await redis.get(k) async for k in redis.scan_iter("page_data:*")]
    assert first.text in cached
    assert not any(SECRET_VALUE in text for text in [first.text, *cached])
    # A second viewer is served from the cache.
    assert (await _guest(client, doc)).text == first.text
    assert len(echo.log) == 1

    # A value cannot leave its parameter: the source sees one encoded string.
    await _guest(client, doc, variables={"from": "1&ids=2;ids=3#/../x"})
    assert echo.log[-1]["target"] == "/stat/data?ids=1&from=1%26ids%3D2%3Bids%3D3%23%2F..%2Fx"
    dials = len(echo.log)

    for query, variables in (
        ("nope", {}), ("visits", {}), ("visits", {"from": "1", "ids": "2"}),
        ("visits", {"from": "x" * 201}), ("visits", {"from": 1}),
    ):
        resp = await _guest(client, doc, query, variables)
        assert (resp.status_code, resp.json()["detail"]["code"]) == (422, "bad_query"), resp.text

    # An editor of the page cannot leave the connected address.
    for url, code in (
        (base + "/data?ids=2", "not_connected"),
        (base + "/data", "not_connected"),
        (base + "/data?ids=1&ids=2", "not_connected"),
        (base + "/data?ids=1&a=b;ids=2", "not_connected"),
        (base + "/database?ids=1", "not_connected"),
        (f"https://127.0.0.1:{echo.port + 1}/stat/data?ids=1", "not_connected"),
        (base + "/data/../admin?ids=1", "bad_query"),
        (base + "/data/%2e%2e/admin?ids=1", "bad_query"),
        (base + "/{from}?ids=1", "bad_query"),
    ):
        await _set_source(test_db, doc, {"visits": {"url": url}})
        resp = await _guest(client, doc, variables={"from": "1"} if "{" in url else {})
        assert resp.json()["detail"]["code"] == code, (url, resp.text)
    assert len(echo.log) == dials, "a refused query reached the source"

    # A source's error names its status and never its body.
    await _set_source(test_db, doc, {"visits": {"url": base + "/data/error?ids=1"}})
    failed = (await _guest(client, doc, variables={}))
    assert failed.status_code == 424
    assert failed.json()["detail"]["status"] == 500 and "no route" not in failed.text

    # A disconnected page stops at once, though its answer is still cached.
    await _set_source(test_db, doc, {"visits": {"url": base + "/data?ids=1&from={from}"}})
    assert (await _guest(client, doc)).text == first.text
    admin = {"lore_session": admin_user[1]}
    mine = (await client.get("/api/cabinet/page-connections", cookies=admin)).json()["connections"]
    row = next(c for c in mine if c["secret_name"] == name)
    assert row["title"] == "Live"
    _, stranger = await _member(test_db, pid, "full")
    client.cookies.clear()
    foreign = await client.delete(f"/api/cabinet/page-connections/{row['id']}", cookies=stranger)
    assert foreign.status_code == 404, "someone else disconnected the owner's key"
    client.cookies.clear()
    gone = await client.delete(f"/api/cabinet/page-connections/{row['id']}", cookies=admin)
    assert gone.status_code == 200, gone.text
    resp = await _guest(client, doc)
    assert (resp.status_code, resp.json()["detail"]["code"]) == (409, "not_connected")


# TEST-WHY: refused-principal — opening a key to everyone who sees a page needs its owner's own click, by an editor of the page, and no one can move a connected source onto another key.
@pytest.mark.asyncio
async def test_connect_walls(client, test_db, admin_user, project_with_doc, echo, monkeypatch):  # noqa: F811
    import page_connections

    doc, key, name, base = await _setup(
        client, test_db, admin_user, project_with_doc, echo.port, monkeypatch)
    pid, idx, uid = project_with_doc
    address = base + "/data?ids=1"

    # Auto mode does not skip the card, and the ask offers no chat grant.
    asked = await _connect(client, key, doc, name, address, approved=False)
    assert asked.status_code == 409, asked.text
    assert asked.json()["detail"]["code"] == "confirmation_required"
    assert "grant_scope" not in asked.json()["detail"]
    for bad, status in (
        ((idx, name, address), 422),  # not an html page
        ((doc, "no-such-key", address), 404),
        ((doc, name, "https://unbound.example.com/x"), 403),
        ((doc, name, base + "/../x"), 422),
        ((doc, name, base + "/data?ids=1&ids=2"), 422),
        ((doc, name, base + "/data?ids={from}"), 422),
    ):
        resp = await _connect(client, key, *bad)
        assert resp.status_code == status, (bad, resp.text)
    reader, _ = await _member(test_db, pid, "readonly")
    await _store_secret(test_db, reader, name, [f"127.0.0.1:{echo.port}"])
    resp = await _connect(
        client, await _make_key(reader, pid, internal=True), doc, name, address)
    assert resp.status_code == 403, "a reader connected a key to the page"
    external = await _connect(client, await _make_key(uid, pid, internal=False), doc, name, address)
    assert external.status_code == 403
    assert await page_connections.list_for_document(test_db, doc) == []

    # An editor connects their own key; asking again needs no card.
    editor, cookies = await _member(test_db, pid, "full")
    await _store_secret(
        test_db, editor, name, [f"127.0.0.1:{echo.port}"], value="editors-own-key-1")
    editor_key = await _make_key(editor, pid, internal=True)
    assert (await _connect(client, editor_key, doc, name, address)).json()["status"] == "connected"
    again = await _connect(client, editor_key, doc, name, address, approved=False)
    assert again.json() == {"status": "already_connected"}

    # A second person cannot take the source over: not with the same address,
    # a narrower one, nor a wider one that also covers it.
    for other in (address, base + "/data/daily?ids=1"):
        resp = await _connect(client, key, doc, name, other)
        assert resp.json() == {"status": "already_connected"}
    wider = await _connect(client, key, doc, name, base + "/data")
    assert wider.json()["status"] == "connected"
    url = f"/api/documents/{doc}/data"
    body = {"name": "visits", "vars": {"from": "1"}}
    admin = {"lore_session": admin_user[1]}
    client.cookies.clear()
    resp = await client.post(url, json=body, cookies=admin)
    assert resp.status_code == 200, resp.text
    assert echo.log[-1]["headers"]["authorization"] == "Bearer editors-own-key-1"
    # Nor when the first key is unavailable: refused, not passed on.
    await test_db.query("UPDATE user_secrets SET enabled = false WHERE user_id = $u", {"u": editor})
    dials = len(echo.log)
    resp = await client.post(url, json={**body, "vars": {"from": "2"}}, cookies=admin)
    assert (resp.status_code, resp.json()["detail"]["code"]) == (424, "key_unavailable")
    assert len(echo.log) == dials

    # The key's owner left the project: no page title, but still theirs to stop.
    await test_db.query("DELETE project_members WHERE user_id = $u", {"u": editor})
    client.cookies.clear()
    assert (await client.post(url, json=body, cookies=cookies)).status_code == 404
    [row] = (await client.get("/api/cabinet/page-connections", cookies=cookies)).json()["connections"]
    assert (row["title"], row["document_id"], row["address"]) == (None, None, address)
    resp = await client.delete(f"/api/cabinet/page-connections/{row['id']}", cookies=cookies)
    assert resp.status_code == 200

    # Deleting a key takes its connections with it.
    client.cookies.clear()
    assert (await client.delete(f"/api/cabinet/secrets/{name}", cookies=admin)).status_code == 200
    assert await page_connections.list_for_document(test_db, doc) == []


# TEST-WHY: pure-logic-edge — a source that echoes the key as JSON \u escapes must not get it past the scrub and back together in the parse.
def test_escaped_echo_is_scrubbed():
    from routes.artifact_data import _answer
    from routes.tool_api.secrets import _scrub_forms, scrubbed_text

    value = 'k&y-"7f\\3d'
    escaped = "".join(f"\\u{ord(c):04X}" for c in value)
    body = f'{{"a": "{escaped}", "b": {json.dumps(value)}, "c": "x\\\\u0026\\u0022", "n": 1e999}}'
    for text in (body, body.replace("1e999", "1")):
        answer = json.loads(_answer(scrubbed_text(text.encode(), _scrub_forms(value, ""))))
        assert value not in json.dumps(answer, ensure_ascii=False)
        assert json.dumps(value)[1:-1] not in str(answer["data"])
    assert answer["data"] == {"a": "[secret]", "b": "[secret]", "c": 'x\\u0026"', "n": 1}

    # `\\/` for a slash: in the Basic form of a key, and next to an escaped quote.
    for value in ("user:pass???", 'a/b"c'):
        basic = base64.b64encode(value.encode()).decode()
        body = json.dumps({"basic": f"Basic {basic}", "raw": value}).replace("/", "\\/")
        answer = json.loads(_answer(scrubbed_text(body.encode(), _scrub_forms(value, ""))))
        assert answer["data"] == {"basic": "Basic [secret]", "raw": "[secret]"}
