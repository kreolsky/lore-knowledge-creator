"""Tests for chat session creation — inheritance of model / system_prompt_id
along the Reference → parent Document → defaults hierarchy.

Resolver runs at POST /api/chat/sessions when a field is omitted from the body.
Each field resolves independently.

# Plan "unify-agent-config": the `system_prompts_doc_id` field was removed (the
# prompt-folder subsystem is gone — personas live under `.lore/system`).
# Inheritance now covers model + system_prompt_id only."""


def _post_session(client, token, body):
    return client.post("/api/chat/sessions", json=body, cookies={"lore_session": token})


# ─── Case 8: parent_session_id overrides "latest" inheritance ─────────────────


async def test_parent_session_id_other_user_ignored(client, admin_user, regular_user, project_with_doc):
    """parent_session_id pointing at another user's chat must be ignored —
    fall back to latest-chat inheritance."""
    pid, doc_id, _ = project_with_doc
    admin_uid, admin_token = admin_user
    user_uid, user_token = regular_user
    await client.post(
        f"/api/admin/projects/{pid}/members",
        json={"user_id": user_uid, "access_level": "full"},
        cookies={"lore_session": admin_token},
    )
    foreign = await _post_session(client, admin_token, {
        "project_id": pid, "document_id": doc_id,
        "model": "foreign-model", "system_prompt_id": "foreign-spid",
    })
    foreign_sid = foreign.json()["session_id"]
    # User has their own latest chat.
    await _post_session(client, user_token, {
        "project_id": pid, "document_id": doc_id,
        "model": "user-model",
    })
    resp = await _post_session(client, user_token, {
        "project_id": pid, "document_id": doc_id,
        "parent_session_id": foreign_sid,
    })
    assert resp.status_code == 201
    data = resp.json()
    assert data["model"] == "user-model"
    assert data.get("system_prompt_id") in (None, "")
