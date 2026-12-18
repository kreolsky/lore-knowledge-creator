"""Every documents.content REST write carries ydoc_state (audit A4, plan step 4).

The CRDT is the editor's only write door; the REST arms that remain (the
no-session document PATCH, the reference content PATCH, the MCP markdown
upload backfill) must persist through ydoc_store.set_content(persist=True).
A raw `SET content` leaves the persisted Y.Doc at the OLD text while
documents.content says otherwise — the next collab open loads ydoc_state and
the browser shows the pre-PATCH body (silent split brain between the two
stores). With a registered zero-client session the PATCH must also CONVERGE
it: set_content publishes its snapshot to the backplane, which the session's
subscription applies (the no-session guard is LOCAL and checks clients, not
sessions).
"""

import asyncio

import pytest

OLD = "The old body held by the persisted Y.Doc."
NEW = "The new body written through the REST arm."


async def _row(test_db, entity_id: str) -> dict:
    rows = await test_db.query(
        "SELECT content, ydoc_state FROM type::record('documents', $id)",
        {"id": entity_id},
    )
    return rows[0]


async def _ydoc_updates_count(test_db, entity_id: str) -> int:
    rows = await test_db.query(
        "SELECT count() AS total FROM ydoc_updates WHERE document_id = $id GROUP ALL",
        {"id": entity_id},
    )
    return rows[0].get("total", 0) if rows else 0


async def _wait_for(predicate, timeout_s: float = 3.0) -> bool:
    deadline = asyncio.get_event_loop().time() + timeout_s
    while asyncio.get_event_loop().time() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.02)
    return predicate()


async def _make_doc(client, cookies, pid: str) -> str:
    resp = await client.post(
        "/api/documents", json={"project_id": pid, "title": "Parity"}, cookies=cookies,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["document_id"]


# ─── document PATCH (no session) ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_document_patch_carries_ydoc_state(client, admin_user, project_with_doc, test_db):
    pid, _, _ = project_with_doc
    _, token = admin_user
    cookies = {"lore_session": token}
    doc_id = await _make_doc(client, cookies, pid)
    from ydoc_store import set_content

    await set_content(doc_id, OLD, persist=True)

    resp = await client.patch(
        f"/api/documents/{doc_id}", json={"content": NEW}, cookies=cookies,
    )
    assert resp.status_code == 200, resp.text

    row = await _row(test_db, doc_id)
    assert row["content"] == NEW
    from helpers import derive_content

    assert await derive_content(doc_id) == NEW, "ydoc_state still holds the OLD text"
    assert row["ydoc_state"]
    assert await _ydoc_updates_count(test_db, doc_id) == 0


# ─── a registered zero-client session converges ───────────────────────────────


@pytest.mark.asyncio
async def test_document_patch_converges_zero_client_session(
    client, admin_user, project_with_doc, test_db, _clear_sessions,
):
    """The no-session guard is LOCAL and checks clients: a registered session
    with ZERO clients still takes the PATCH, and the write must REACH it —
    set_content's backplane publish is applied by the session's subscription,
    so a client joining that session later sees the NEW text, not the OLD."""
    pid, _, _ = project_with_doc
    _, token = admin_user
    cookies = {"lore_session": token}
    doc_id = await _make_doc(client, cookies, pid)
    from helpers import derive_content

    from ydoc_store import set_content

    await set_content(doc_id, OLD, persist=True)
    from collab.registry import _get_or_create_session, get_active_session

    session = await _get_or_create_session("doc", doc_id, OLD)
    assert not session.clients
    assert session.content == OLD

    resp = await client.patch(
        f"/api/documents/{doc_id}", json={"content": NEW}, cookies=cookies,
    )
    assert resp.status_code == 200, resp.text

    assert await _wait_for(
        lambda: get_active_session("doc", doc_id).content == NEW,
    ), "PATCH never converged the registered zero-client session"
    assert await derive_content(doc_id) == NEW
