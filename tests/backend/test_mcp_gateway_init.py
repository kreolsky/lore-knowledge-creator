"""Integration tests for the MCP gateway — init bootstrap (Slice 3).

`init` returns a tiered bootstrap package assembled from the project's agent
config subtree (.lore/system) + an immutable code constant (GATEWAY_BOOTSTRAP).
The external harness calls it once on connect to receive rules, a tool protocol,
and read-on-demand indexes — replacing per-harness file scaffolding.
"""

import hashlib
import json
import secrets

import pytest

# ─── helpers ──────────────────────────────────────────────────────────────────


def _mcp_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "application/json"}


async def _init(client, token: str) -> dict:
    resp = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "init", "arguments": {}}},
        headers=_mcp_headers(token),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _payload(resp_json: dict) -> dict:
    return json.loads(resp_json["result"]["content"][0]["text"])


# ─── scope-aware init (subtree-scoped keys) ───────────────────────────────────


async def _make_scoped_key(test_db, user_id: str, project_id: str, doc_id: str) -> str:
    from db import create_record

    token = "lore_" + secrets.token_hex(32)
    await create_record("api_keys", f"mcp-init-scoped-{secrets.token_hex(4)}", {
        "user_id": user_id, "project_id": project_id,
        "document_id": doc_id, "token_hash": hashlib.sha256(token.encode()).hexdigest(),
        "label": "scoped", "capabilities": ["agent"],
    })
    return token


@pytest.mark.asyncio
async def test_init_scoped_key_advertises_scope(
    client, mcp_running, test_db, admin_user, project_with_doc,
):
    """A subtree-scoped key's init package must carry capabilities.scope and
    include a SCOPE section naming the subtree root."""
    pid, doc_id, admin_uid = project_with_doc
    token = await _make_scoped_key(test_db, admin_uid, pid, doc_id)

    pkg = _payload(await _init(client, token))
    assert pkg["capabilities"]["scope"] == {
        "root_id": doc_id,
        "root_title": pkg["capabilities"]["scope"]["root_title"],
    }
    assert pkg["capabilities"]["scope"]["root_title"]
    instructions = pkg["instructions"]
    assert "SCOPE" in instructions
    assert doc_id in instructions


async def test_scope_section_renders_the_single_out_of_scope_detail():
    """The SCOPE section's out-of-scope 403 sentence is rendered from the SAME
    single producer the wall raises (scope.out_of_scope_detail), not a hand-copied
    second string — so the instructions cannot drift from what the agent actually
    sees on a 403. Asserted on the embedded substring (the root is unknown at
    module-definition time, so the section is filled per-call via a sentinel)."""
    from mcp_gateway.bootstrap import _build_instructions

    from scope import out_of_scope_detail

    root = "scope-root-1234"
    instructions = await _build_instructions(scope_root=root, root_title="Sandbox")
    assert out_of_scope_detail(root) in instructions


# ─── project skills behind the per-key switch ─────────────────────────────────


async def _rpc(client, token: str, method: str, params: dict) -> dict:
    resp = await client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers=_mcp_headers(token),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _five_readers(client, token: str, name: str, file: str = "SKILL.md") -> dict[str, dict]:
    """What each reader answers about one skill file."""
    uri = f"skill://{name}"
    return {
        "skills/list": await _rpc(client, token, "skills/list", {}),
        "skills/get": await _rpc(client, token, "skills/get", {"uri": f"{uri}/SKILL.md"}),
        "resources/read": await _rpc(client, token, "resources/read", {"uri": f"{uri}/{file}"}),
        "init": await _init(client, token),
        "get_skill": await _rpc(client, token, "tools/call", {
            "name": "get_skill", "arguments": {"name": name, "file": file},
        }),
    }


# TEST-WHY: refused-principal — a subtree key gets no project skill while its switch is off.
async def test_project_skills_reach_a_subtree_key_only_through_its_switch(
    client, mcp_running, test_db, admin_user, project_with_doc,
):
    from agent_config import ensure_agent_system_docs

    pid, _idx, admin_uid = project_with_doc
    cookies = {"lore_session": admin_user[1]}
    folder = (await ensure_agent_system_docs(pid))["skills_folder"]

    async def _doc(title: str, content: str, parent: str | None) -> str:
        resp = await client.post("/api/documents", cookies=cookies, json={
            "project_id": pid, "title": title, "content": content, "parent_id": parent,
        })
        assert resp.status_code == 200, resp.text
        return resp.json()["document_id"]

    def _skill(name: str) -> str:
        return f"---\nname: {name}\ndescription: Quokka {name}\n---\n\nQUOKKA body of {name}\n"

    root = await _doc("Key root", "x", None)
    head = await _doc("Team method", _skill("team-method"), folder)
    material = await _doc("Checklist", "QUOKKA material", head)
    locked_material = await _doc("LOCKEDTITLE", "LOCKEDTEXT", head)
    locked_head = await _doc("Diary", _skill("diary"), folder)
    # Shaped as a skill: it must stay material when its locked head is left out.
    await _doc("Under the diary", _skill("under-diary"), locked_head)
    await _doc("Own tasks", _skill("tasks"), folder)
    await test_db.query(
        "UPDATE type::record('users', $id) SET locked_doc_ids = $ids",
        {"id": admin_uid, "ids": [locked_material, locked_head]},
    )

    # The switch means nothing on a widget-only key.
    resp = await client.post("/api/api-keys", cookies=cookies, json={
        "document_id": root, "capabilities": ["widget"], "project_skills": True,
    })
    assert resp.status_code == 422, resp.text

    resp = await client.post("/api/api-keys", cookies=cookies, json={
        "document_id": root, "capabilities": ["agent"],
    })
    assert resp.status_code == 200, resp.text
    key_id, token = resp.json()["key_id"], resp.json()["token"]
    assert resp.json()["project_skills"] is False

    file = f"materials/{material}.md"
    off = await _five_readers(client, token, "team-method", file)
    for reader, answer in off.items():
        assert "quokka" not in json.dumps(answer).lower(), reader
    assert off["skills/get"]["error"]["code"] == off["resources/read"]["error"]["code"] == -32602
    # The project's own `tasks` does not take the built-in one away.
    builtin = _payload(await _rpc(client, token, "tools/call", {
        "name": "get_skill", "arguments": {"name": "tasks"},
    }))
    assert "## The loop" in builtin["content"]

    resp = await client.patch(f"/api/api-keys/{key_id}", cookies=cookies, json={"project_skills": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["project_skills"] is True and "token_hash" not in resp.json()

    on = await _five_readers(client, token, "team-method", file)
    skill = on["skills/get"]["result"]["skill"]
    assert skill in on["skills/list"]["result"]["skills"]
    assert "team-method" in {s["name"] for s in _payload(on["init"])["skills"]}
    text = on["resources/read"]["result"]["contents"][0]["text"]
    assert text == _payload(on["get_skill"])["content"] == "QUOKKA material"
    entry = next(r for r in skill["resources"] if r["uri"].endswith(file))
    assert entry["digest"] == f"sha256:{hashlib.sha256(text.encode()).hexdigest()}"

    # A page locked with a PIN is on no surface, by title or by text.
    head_text = _payload(await _rpc(client, token, "tools/call", {
        "name": "get_skill", "arguments": {"name": "team-method"},
    }))["content"]
    assert f"- Checklist ({material}): {file}" in head_text
    served = json.dumps(on) + head_text
    for hidden in ("LOCKED", locked_material, "diary"):
        assert hidden not in served, hidden

    # The switch opens the skills resolver, not the documents.
    for doc_id in (head, material):
        refused = _payload(await _rpc(client, token, "tools/call", {
            "name": "read_document", "arguments": {"document_id": doc_id},
        }))
        assert refused["status_code"] == 403, refused

    # Moved to another project with its document, the key starts there switched off.
    resp = await client.post("/api/projects", json={"name": "Elsewhere"}, cookies=cookies)
    resp = await client.post(f"/api/documents/{root}/move", cookies=cookies, json={
        "target_project_id": resp.json()["project_id"], "parent_id": None,
    })
    assert resp.status_code == 200, resp.text
    listed = (await client.get(f"/api/api-keys?document_id={root}", cookies=cookies)).json()
    assert [k["project_skills"] for k in listed] == [False]
