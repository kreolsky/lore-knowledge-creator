"""MCP html-page loop — get_artifact_source (pull) and upload_artifact (push)
over the signed-URL channel.

An external coding agent takes a page's exact whole source as a file, reworks it
locally and puts it back into the SAME page, or puts a new page in as a file.
"""

import hashlib
import json
import secrets

import pytest
from helpers import pin_artifact_origin

# ─── helpers (copied from test_mcp_upload_url.py) ─────────────────────────────


async def _make_agent_key(test_db, user_id, project_id, *, scope_root="", auto_apply=True):
    from db import create_record

    token = "lore_" + secrets.token_hex(32)
    await create_record("api_keys", f"art-key-{secrets.token_hex(4)}", {
        "user_id": user_id, "project_id": project_id, "document_id": scope_root,
        "token_hash": hashlib.sha256(token.encode()).hexdigest(),
        "label": "", "capabilities": ["agent"], "auto_apply": auto_apply,
    })
    return token


async def _call(client, token, name, arguments=None):
    resp = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": name, "arguments": arguments or {}}},
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _result_text(resp_json):
    return json.loads(resp_json["result"]["content"][0]["text"])


def _is_error(resp_json):
    return resp_json.get("result", {}).get("isError", False)


async def _make_doc(client, token, project_id, title, content=""):
    resp = await client.post(
        "/api/documents",
        json={"project_id": project_id, "title": title, "content": content},
        cookies={"lore_session": token},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["document_id"]


_PAGE = "<!doctype html><html><body><h1>Old</h1><script>console.log(1)</script></body></html>"


# TEST-WHY: refused-principal — get_artifact_source is neither advertised nor routed without page hosting, and a URL minted with hosting on answers 404 once it is off; it refuses a markdown target (422), a cross-project id (404), an out-of-scope id (403); the served bytes equal the live source as text/plain attachment, a tampered token is 403, a page edited after the mint is 409, never stale-as-current.
@pytest.mark.asyncio
async def test_get_artifact_source_pull_and_refusals(
    client, mcp_running, test_db, admin_user, project_with_doc, monkeypatch,
):
    from agent.doc_state import resolve_live_doc_state, route_document_content

    from db import create_record

    pin_artifact_origin(monkeypatch)
    pid, _idx, admin_uid = project_with_doc
    _, admin_token = admin_user
    parent = await _make_doc(client, admin_token, pid, "Pages", "x")
    key = await _make_agent_key(test_db, admin_uid, pid)
    created = await _call(client, key, "create_document", {
        "title": "Dash", "content": _PAGE, "parent_id": parent, "node_type": "html",
    })
    assert not _is_error(created), created
    page = _result_text(created)["document_id"]

    # Pull: the URL serves exactly the live source, hashed by `sha256`, as a
    # text/plain attachment — never rendered on the app origin.
    pulled = _result_text(await _call(client, key, "get_artifact_source", {"document_id": page}))
    assert pulled["document_id"] == page
    assert pulled["filename"] == f"{page}.html"
    resp = await client.get(pulled["path"])
    assert resp.status_code == 200, resp.text
    assert resp.text == _PAGE
    assert hashlib.sha256(resp.content).hexdigest() == pulled["sha256"]
    assert resp.headers["content-type"].startswith("text/plain")
    assert resp.headers["content-disposition"].startswith("attachment")
    assert resp.headers["x-content-type-options"] == "nosniff"

    assert (await client.get("/api/mcp/artifact-source/not-a-token")).status_code == 403

    # Refusals at the mint.
    md = await _call(client, key, "get_artifact_source", {"document_id": parent})
    assert _is_error(md) and _result_text(md)["status_code"] == 422, md
    other_pid = f"art-other-{secrets.token_hex(4)}"
    await test_db.query(
        "CREATE type::record('projects', $id) SET name='Other', status='active', "
        "project_context='', owner_id=$uid",
        {"id": other_pid, "uid": admin_uid},
    )
    foreign = f"art-foreign-{secrets.token_hex(4)}"
    await create_record("documents", foreign, {
        "project_id": other_pid, "parent_id": None, "title": "Foreign",
        "content": "", "path": "foreign.md", "is_index": False, "is_reference": False,
    })
    cross = await _call(client, key, "get_artifact_source", {"document_id": foreign})
    assert _is_error(cross) and _result_text(cross)["status_code"] == 404, cross
    scoped_root = await _make_doc(client, admin_token, pid, "ScopeRoot", "x")
    scoped_key = await _make_agent_key(test_db, admin_uid, pid, scope_root=scoped_root)
    out = await _call(client, scoped_key, "get_artifact_source", {"document_id": page})
    assert _is_error(out) and _result_text(out)["status_code"] == 403, out

    # A page changed after the mint: the old URL is a named 409, never the new body.
    await route_document_content(doc_id=page, new_content=_PAGE.replace("Old", "New"), project_id=pid)
    assert (await resolve_live_doc_state(page))[0] != _PAGE
    resp = await client.get(pulled["path"])
    assert resp.status_code == 409, resp.text
    assert "changed_since_mint" in resp.text

    # Hosting off: a URL minted before answers 404, and the tool is neither
    # advertised nor routed.
    fresh = _result_text(await _call(client, key, "get_artifact_source", {"document_id": page}))
    pin_artifact_origin(monkeypatch, "")
    assert (await client.get(fresh["path"])).status_code == 404
    from mcp_gateway.schemas import build_tool_list

    assert "get_artifact_source" not in {t.name for t in build_tool_list()}
    off = await _call(client, key, "get_artifact_source", {"document_id": page})
    assert _is_error(off), off


async def _post_file(client, path, body: bytes):
    return await client.post(path, files={"file": ("index.html", body, "text/html")})


async def _checkpoints(test_db, doc_id):
    return await test_db.query(
        "SELECT * FROM checkpoints WHERE document_id = $id AND deleted_at IS NONE "
        "ORDER BY created_at",
        {"id": doc_id},
    )


async def _page_fixture(client, test_db, admin_user, project_with_doc):
    pid, _idx, admin_uid = project_with_doc
    _, admin_token = admin_user
    parent = await _make_doc(client, admin_token, pid, "Pages", "x")
    key = await _make_agent_key(test_db, admin_uid, pid)
    created = _result_text(await _call(client, key, "create_document", {
        "title": "Dash", "content": _PAGE, "parent_id": parent, "node_type": "html",
    }))
    return pid, admin_uid, admin_token, parent, key, created["document_id"]


# TEST-WHY: refused-principal — upload_artifact replace refuses a read-only key (403), a markdown target (422), an out-of-scope id (403), a malformed or stale base (422 / 409) at the mint; the redeem refuses an over-cap body (422 naming the cap) and a changed target (409); a valid POST writes the SAME document with ONE checkpoint holding the old body; a replay answers deduplicated:true and writes nothing — after a History restore to the base too.
@pytest.mark.asyncio
async def test_upload_artifact_replace(
    client, mcp_running, test_db, admin_user, project_with_doc, monkeypatch,
):
    from agent.doc_state import resolve_live_doc_state, route_document_content
    from cp_store import resolve_checkpoint_content
    from helpers import pin_artifact_cap

    pin_artifact_origin(monkeypatch)
    pid, admin_uid, admin_token, parent, key, page = await _page_fixture(
        client, test_db, admin_user, project_with_doc,
    )
    base = hashlib.sha256(_PAGE.encode()).hexdigest()

    async def mint(k, args):
        return await _call(client, k, "upload_artifact", args)

    def status(resp):
        assert _is_error(resp), resp
        return _result_text(resp)["status_code"]

    ro = await _make_agent_key(test_db, admin_uid, pid, auto_apply=False)
    assert status(await mint(ro, {"document_id": page, "base_sha256": base})) == 403
    assert status(await mint(key, {"document_id": parent, "base_sha256": base})) == 422
    scoped = await _make_agent_key(
        test_db, admin_uid, pid, scope_root=await _make_doc(client, admin_token, pid, "S", "x"),
    )
    assert status(await mint(scoped, {"document_id": page, "base_sha256": base})) == 403
    assert status(await mint(key, {"document_id": page, "base_sha256": "nothex"})) == 422
    assert status(await mint(key, {"document_id": page, "base_sha256": "0" * 64})) == 409
    assert status(await mint(key, {"document_id": page, "base_sha256": base,
                                   "parent_id": parent, "title": "x"})) == 400
    assert status(await mint(key, {})) == 400

    minted = _result_text(await mint(key, {"document_id": page, "base_sha256": base}))
    assert minted["method"] == "POST" and minted["field_name"] == "file"
    new_page = _PAGE.replace("Old", "New")

    # Over the live cap: refused at the redeem by name, nothing written.
    pin_artifact_cap(monkeypatch, 1)
    over = await _post_file(client, minted["path"], b"x" * (1024 * 1024 + 1))
    assert over.status_code == 422 and "1 MiB" in over.text, over.text
    assert (await resolve_live_doc_state(page))[0] == _PAGE

    # The valid POST: same document, one checkpoint holding the old body.
    resp = await _post_file(client, minted["path"], new_page.encode())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body == {"status": "applied", "document_id": page, "changed": True,
                    "deduplicated": False}
    assert (await resolve_live_doc_state(page))[0] == new_page
    rows = await _checkpoints(test_db, page)
    assert len(rows) == 1 and await resolve_checkpoint_content(dict(rows[0])) == _PAGE

    # Replay: deduplicated, nothing written — also after a History restore to the base.
    again = await _post_file(client, minted["path"], new_page.encode())
    assert again.json() == {"status": "applied", "document_id": page, "deduplicated": True}
    restore = await client.post(
        f"/api/checkpoints/{rows[0]['id'].id}/restore", cookies={"lore_session": admin_token},
    )
    assert restore.status_code == 200, restore.text
    assert (await resolve_live_doc_state(page))[0] == _PAGE
    n_cp = len(await _checkpoints(test_db, page))
    again = await _post_file(client, minted["path"], new_page.encode())
    assert again.json()["deduplicated"] is True
    assert (await resolve_live_doc_state(page))[0] == _PAGE
    assert len(await _checkpoints(test_db, page)) == n_cp

    # A page edited between mint and POST: 409 stale_base, never overwritten.
    late = _result_text(await mint(key, {"document_id": page, "base_sha256": base}))
    await route_document_content(doc_id=page, new_content=_PAGE + "<!-- human -->", project_id=pid)
    resp = await _post_file(client, late["path"], new_page.encode())
    assert resp.status_code == 409 and "stale_base" in resp.text, resp.text

    # The target deleted after the mint: 409 target_changed.
    cur = (await resolve_live_doc_state(page))[0]
    gone = _result_text(await mint(key, {
        "document_id": page, "base_sha256": hashlib.sha256(cur.encode()).hexdigest(),
    }))
    await test_db.query("UPDATE type::record('documents', $id) SET deleted_at = time::now()", {"id": page})
    resp = await _post_file(client, gone["path"], new_page.encode())
    assert resp.status_code == 409 and "target_changed" in resp.text, resp.text


# TEST-WHY: refused-principal — upload_artifact create refuses a null parent, a reference/Memory/system/out-of-scope parent at the mint; a POST over 1 MiB and under the page cap creates ONE html page under the parent, a replay creates no second page; an /mcp body over 1 MiB answers a 413 naming upload_artifact.
@pytest.mark.asyncio
async def test_upload_artifact_create(
    client, mcp_running, test_db, admin_user, project_with_doc, monkeypatch,
):
    from agent.doc_state import resolve_live_doc_state

    pin_artifact_origin(monkeypatch)
    pid, admin_uid, admin_token, parent, key, page = await _page_fixture(
        client, test_db, admin_user, project_with_doc,
    )

    def status(resp):
        assert _is_error(resp), resp
        return _result_text(resp)["status_code"]

    assert status(await _call(client, key, "upload_artifact", {"parent_id": None, "title": "P"})) == 422
    assert status(await _call(client, key, "upload_artifact", {"parent_id": parent, "title": " "})) == 400
    # A page is a leaf: it cannot be a parent (assert_parent_valid).
    assert status(await _call(client, key, "upload_artifact", {"parent_id": page, "title": "P"})) in (400, 422)
    scoped = await _make_agent_key(
        test_db, admin_uid, pid, scope_root=await _make_doc(client, admin_token, pid, "S", "x"),
    )
    assert status(await _call(client, scoped, "upload_artifact", {"parent_id": parent, "title": "P"})) == 403

    big = ("<!doctype html><html><body>" + "<p>" + "y" * 2_000_000 + "</p></body></html>")
    # Inline over /mcp: a 413 that names the byte channel.
    resp = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "create_document", "arguments": {
                "title": "Big", "content": big, "parent_id": parent, "node_type": "html"}}},
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
    )
    assert resp.status_code == 413 and "upload_artifact" in resp.text, resp.text

    minted = _result_text(await _call(client, key, "upload_artifact", {"parent_id": parent, "title": "Big"}))
    resp = await _post_file(client, minted["path"], big.encode())
    assert resp.status_code == 200, resp.text
    new_id = resp.json()["document_id"]
    assert resp.json()["deduplicated"] is False
    assert (await resolve_live_doc_state(new_id))[0] == big
    again = await _post_file(client, minted["path"], big.encode())
    assert again.json() == {"status": "applied", "document_id": new_id, "deduplicated": True}
    kids = await test_db.query(
        "SELECT id FROM documents WHERE parent_id = $p AND title = 'Big' AND deleted_at IS NONE",
        {"p": parent},
    )
    assert len(kids) == 1, kids
