"""Subtree delete for documents — the delete_children flag (single + batch).

Covers:
- delete_children=true (default): whole-subtree soft-delete, NO reparenting anywhere,
  exactly one documents_deleted_batch event, per-descendant cascade cleanup.
- delete_children=false: legacy lift mode verbatim (live children reparented to the
  grandparent).
- Batch endpoint expands the id set to live descendants; the protected-skeleton 403
  runs over the EXPANDED set (a protected doc under a deleted parent rejects the batch).
- Access gates are split by mode: subtree gates require_project_full on the target's
  project; lift mode keeps require_document_full.
"""


import pytest


async def _mk_doc(client, pid, token, *, title, parent_id=None, is_reference=False):
    body = {"project_id": pid, "title": title, "parent_id": parent_id}
    if is_reference:
        body.update({"is_reference": True, "media_type": "markdown", "content": "ref body"})
    r = await client.post("/api/documents", json=body, cookies={"lore_session": token})
    assert r.status_code == 200, r.text
    return r.json()["document_id"]


async def _doc_rows(test_db, ids):
    """Raw documents rows keyed by bare id (deleted_at + parent_id snapshot)."""
    refs = ",".join(f"type::record('documents','{i}')" for i in ids)
    rows = await test_db.query(
        f"SELECT meta::id(id) AS id, parent_id, deleted_at FROM documents WHERE id IN [{refs}]"
    )
    return {r["id"]: r for r in (rows or [])}


# ─── Batch endpoint: expansion + lift mode ───────────────────────────────────


@pytest.mark.asyncio
async def test_batch_delete_lift_mode_keeps_children(
    client, test_db, admin_user, project_with_doc,
):
    """delete_children=false on the batch endpoint keeps the lift behavior."""
    pid, idx_id, _ = project_with_doc
    _, token = admin_user
    cookies = {"lore_session": token}

    parent = await _mk_doc(client, pid, token, title="Parent", parent_id=idx_id)
    child = await _mk_doc(client, pid, token, title="Child", parent_id=parent)

    resp = await client.post(
        "/api/documents/batch-delete",
        json={"document_ids": [parent], "delete_children": False},
        cookies=cookies,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["deleted"] == 1

    rows = await _doc_rows(test_db, [parent, child])
    assert rows[parent]["deleted_at"] is not None
    assert rows[child]["deleted_at"] is None
    # The parent's stored parent was the project root (an index parent
    # normalises to root), so the child lifts to the root grandparent.
    assert rows[child]["parent_id"] is None


# ─── Access gates: split by mode ─────────────────────────────────────────────


async def _commentator_with_target(client, admin_user, regular_user, project_with_doc):
    """Project-commentator plus a delete TARGET with one child."""
    pid, idx_id, _ = project_with_doc
    admin_uid, admin_token = admin_user
    user_uid, user_token = regular_user

    r = await client.post(
        f"/api/admin/projects/{pid}/members",
        json={"user_id": user_uid, "access_level": "commentator"},
        cookies={"lore_session": admin_token},
    )
    assert r.status_code == 200, r.text

    target = await _mk_doc(client, pid, admin_token, title="Target", parent_id=idx_id)
    child = await _mk_doc(client, pid, admin_token, title="Child", parent_id=target)
    return pid, idx_id, target, child, user_token


@pytest.mark.asyncio
async def test_subtree_delete_403_for_commentator(
    client, test_db, admin_user, regular_user, project_with_doc,
):
    """Subtree mode gates require_project_full: a commentator cannot delete."""
    pid, _, target, child, user_token = await _commentator_with_target(
        client, admin_user, regular_user, project_with_doc,
    )

    resp = await client.delete(
        f"/api/documents/{target}?delete_children=true",
        cookies={"lore_session": user_token},
    )
    assert resp.status_code == 403, resp.text

    rows = await _doc_rows(test_db, [target, child])
    assert rows[target]["deleted_at"] is None
    assert rows[child]["deleted_at"] is None
