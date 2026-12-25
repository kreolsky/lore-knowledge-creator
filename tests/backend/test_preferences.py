"""Tests for user preferences endpoints (per-project and global)."""

from __future__ import annotations

import routes.preferences  # noqa: F401 — the module whose INVARIANT(data-loss) the PATCH tests hold


async def test_prefs_401_without_auth(client):
    """Both global and project endpoints reject unauthenticated requests."""
    resp = await client.get("/api/preferences/_global")
    assert resp.status_code == 401

    resp = await client.put(
        "/api/preferences/_global",
        json={"preferences": {"theme": "dark"}},
    )
    assert resp.status_code == 401

    resp = await client.get("/api/preferences/some-project-id")
    assert resp.status_code == 401


# TEST-WHY: data-loss — two tabs save one row, and a key only the server writes must survive.
async def test_patch_merges_without_dropping_what_others_saved(client, admin_user):
    cookies = {"lore_session": admin_user[1]}
    url = "/api/preferences/prefs-merge"
    await client.put(url, cookies=cookies, json={"preferences": {
        "doc_notify": {"d1": {"notes": False}}, "lastActiveChatSessionId": "s1", "collapsedDocIds": ["a", "b"],
        "documents": {"d1": {"rightPanelTab": "refs", "splitView": True}, "d2": {"rightPanelTab": "chat"}, "gone": {}},
    }})
    first = await client.patch(url, cookies=cookies, json={"collapse": ["c"], "values": {"lastActiveChatSessionId": None}})
    second = await client.patch(url, cookies=cookies, json={
        "expand": ["a"], "documents": {"d1": {"rightPanelTab": "notes"}}, "removed_documents": ["gone"]})
    assert (first.status_code, second.status_code) == (200, 200)

    saved = (await client.get(url, cookies=cookies)).json()
    assert saved["doc_notify"] == {"d1": {"notes": False}}
    assert saved.get("lastActiveChatSessionId") is None
    assert sorted(saved["collapsedDocIds"]) == ["b", "c"]
    assert saved["documents"] == {"d1": {"rightPanelTab": "notes"}, "d2": {"rightPanelTab": "chat"}}


# TEST-WHY: data-loss — the first save of a person with no stored row must create it whole.
async def test_patch_creates_the_row(client, admin_user):
    cookies = {"lore_session": admin_user[1]}
    await client.patch("/api/preferences/prefs-new", cookies=cookies, json={"collapse": ["a"], "values": {"searchQuery": "q"}})
    saved = (await client.get("/api/preferences/prefs-new", cookies=cookies)).json()
    assert saved == {"collapsedDocIds": ["a"], "documents": {}, "searchQuery": "q"}
