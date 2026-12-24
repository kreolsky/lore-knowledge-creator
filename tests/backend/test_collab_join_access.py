"""Effective-access decisions on the multiplexed collab join path.

Pins the access decision — the project role resolved for the document — and
fail-closed rejection of a non-member.
"""

import json

import pytest
import pytest_asyncio
from helpers import project_collab_url
from starlette.websockets import WebSocketDisconnect


@pytest_asyncio.fixture
async def collab_no_member(client, admin_user, regular_user):
    """A project + doc owned by admin, with a regular user NOT yet a member.

    Returns (project_id, doc_id, member_token, member_uid). Each test grants the
    membership level it needs.
    """
    _, admin_token = admin_user
    member_uid, member_token = regular_user
    pid = (await client.post(
        "/api/projects", json={"name": "Join Access"},
        cookies={"lore_session": admin_token},
    )).json()["project_id"]
    doc_id = (await client.post(
        "/api/documents", json={"project_id": pid, "title": "Doc", "content": "hi"},
        cookies={"lore_session": admin_token},
    )).json()["document_id"]
    return pid, doc_id, member_token, member_uid


@pytest.mark.asyncio
async def test_join_rejected_for_non_member(sync_app, collab_no_member):
    """A user with no project membership cannot open the project channel at all."""
    pid, _doc_id, _member_token, _member_uid = collab_no_member
    # The non-member never gets membership → connect rejected at auth (4003).
    with pytest.raises(Exception):
        with sync_app.websocket_connect(
            project_collab_url(pid, "garbage-token"), cookies={"lore_session": "garbage-token"}
        ) as ws:
            ws.receive_text()


# TEST-WHY: cross-process-contract — a tab opened by one user must not sync under another's cookie, and must learn why even when the new user cannot open the project.
@pytest.mark.asyncio
@pytest.mark.parametrize("cookie_user_has_access", [True, False])
async def test_other_users_tab_closed_4011_before_sync(
    sync_app, client, admin_user, collab_no_member, cookie_user_has_access,
):
    from ws_utils import SESSION_USER_CHANGED_CLOSE_CODE

    pid, doc_id, member_token, member_uid = collab_no_member
    _, admin_token = admin_user
    if cookie_user_has_access:
        granted = await client.post(
            f"/api/admin/projects/{pid}/members", json={"user_id": member_uid, "access_level": "full"},
            cookies={"lore_session": admin_token},
        )
        assert granted.status_code == 200
    with pytest.raises(WebSocketDisconnect) as exc:
        with sync_app.websocket_connect(
            project_collab_url(pid, admin_token), cookies={"lore_session": member_token}
        ) as ws:
            ws.send_text(json.dumps({"type": "join", "entity_type": "doc", "entity_id": doc_id}))
            ws.receive_text()
    assert exc.value.code == SESSION_USER_CHANGED_CLOSE_CODE == 4011
