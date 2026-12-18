"""Document-level `chats_unindexed`: the subtree hide of chats from chat recall.

A document F flagged `chats_unindexed` hides the chats of F and its whole
subtree from every recall door whose VIEWER document sits outside F's subtree
(the viewer is the calling conversation's root document, or the UI search
route's anchor). Inside sees inside AND outside — one-way, the room is not an
isolation chamber. The flag is read-time and viewer-relative, never copied
onto chats. Digest opts out and keeps reading.
"""
import hashlib
import secrets

import pytest
from helpers import fake_embedding_provider

from jobs.tasks.chat_index import index_chat_messages

# Keyword axes of the fake embedding space (chat-recall queries and the digest
# query share it); the last axis is a constant so no vector is all-zero.
_AXES = ("ember", "glacier", "harbor", "knee", "sleep", "guitar", "tax")


def _vec(text: str) -> list[float]:
    low = text.lower()
    return [1.0 if a in low else 0.0 for a in _AXES] + [0.01]


@pytest.fixture
def embed(monkeypatch):
    return fake_embedding_provider(monkeypatch, _vec)


# ─── fixtures ────────────────────────────────────────────────────────────────


async def _doc(pid, did, parent=None, **fields):
    from db import create_record

    await create_record("documents", did, {
        "project_id": pid, "parent_id": parent, "title": did, "content": "",
        "path": f"{did}.md", "is_index": False, **fields,
    })


async def _session(db, sid, uid, pid, **fields):
    await db.query(
        "CREATE type::record('chat_sessions', $id) CONTENT $f",
        {"id": sid, "f": {"user_id": uid, "project_id": pid,
                          "title": f"title {sid}", "model": "m", **fields}},
    )


async def _msg(db, mid, chat_id, content, *, role="user", **fields):
    await db.query(
        "CREATE type::record('messages', $id) CONTENT $f",
        {"id": mid, "f": {"chat_id": chat_id, "role": role, "content": content,
                          **fields}},
    )


async def _key(user_id: str, project_id: str) -> str:
    from db import create_record

    token = "lore_" + secrets.token_hex(32)
    await create_record("api_keys", f"agent-key-{secrets.token_hex(4)}", {
        "user_id": user_id, "project_id": project_id, "document_id": "",
        "token_hash": hashlib.sha256(token.encode()).hexdigest(),
        "label": "agent", "capabilities": ["agent"], "internal": True,
    })
    return token


async def _flag(db, *doc_ids, value=True):
    for did in doc_ids:
        await db.query(
            "UPDATE type::record('documents', $id) SET chats_unindexed = $v",
            {"id": did, "v": value},
        )


@pytest.fixture
async def world(client, test_db, admin_user, project_with_doc, embed):
    """Docs F (flagged) > C, and O (F's sibling outside the room); one chat on
    each of F, C, O on a shared topic; one anchor session per document; an
    internal agent key for the owner."""
    pid, _, a = project_with_doc
    await _doc(pid, "F")
    await _doc(pid, "C", "F")
    await _doc(pid, "O")
    await _flag(test_db, "F")
    for sid, did in (("sF", "F"), ("sC", "C"), ("sO", "O"),
                     ("anchorF", "F"), ("anchorC", "C"), ("anchorO", "O")):
        await _session(test_db, sid, a, pid, document_id=did)
    for sid in ("sF", "sC", "sO"):
        await _msg(test_db, f"{sid}m", sid, "ember glacier room log")
    await index_chat_messages({}, a, pid)
    return {"pid": pid, "a": a, "token": admin_user[1], "ka": await _key(a, pid)}


# ─── the five doors ──────────────────────────────────────────────────────────


async def test_a_room_deeper_than_any_walk_cap_hides_its_bottom(test_db, world):
    """The subtree walk has no depth cap: a cap would fail OPEN and leak the
    chats under it."""
    from chat_sessions.recall_search import hidden_doc_ids

    parent = "C"
    for i in range(60):
        await _doc(world["pid"], f"deep{i}", parent)
        parent = f"deep{i}"
    hidden = await hidden_doc_ids(test_db, world["pid"], "O")
    assert {"F", "C", "deep0", "deep59"} <= hidden
    assert "O" not in hidden


async def test_a_cyclic_parent_chain_still_ends_the_walk(test_db, world):
    from chat_sessions.recall_search import hidden_doc_ids

    await _doc(world["pid"], "X", "Y")
    await _doc(world["pid"], "Y", "X")
    await _flag(test_db, "X")
    hidden = await hidden_doc_ids(test_db, world["pid"], None)
    assert {"X", "Y", "F", "C"} <= hidden
    assert "O" not in hidden


# ─── write path + tree payload ───────────────────────────────────────────────


async def _grant(pid, uid, level):
    from db import create_record

    await create_record("project_members", f"test-pm-{uid}", {
        "project_id": pid, "user_id": uid, "access_level": level,
    })


async def _set_level(test_db, uid, level):
    await test_db.query(
        "UPDATE type::record('project_members', $id) SET access_level = $lv",
        {"id": f"test-pm-{uid}", "lv": level},
    )


async def test_patch_gate_and_tree_row(
    client, test_db, admin_user, regular_user, project_with_doc,
):
    """Editor rights (require_document_full) gate the flag; the PATCH response
    and the GET /api/projects/{id} tree row both carry it."""
    pid, doc_id, _ = project_with_doc
    uid, token = regular_user
    await _grant(pid, uid, "readonly")
    resp = await client.patch(
        f"/api/documents/{doc_id}", json={"chats_unindexed": True},
        cookies={"lore_session": token},
    )
    assert resp.status_code == 403, resp.text
    await _set_level(test_db, uid, "commentator")
    resp = await client.patch(
        f"/api/documents/{doc_id}", json={"chats_unindexed": True},
        cookies={"lore_session": token},
    )
    assert resp.status_code == 403, resp.text
    await _set_level(test_db, uid, "full")
    resp = await client.patch(
        f"/api/documents/{doc_id}", json={"chats_unindexed": True},
        cookies={"lore_session": token},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["chats_unindexed"] is True
    tree = await client.get(f"/api/projects/{pid}",
                            cookies={"lore_session": admin_user[1]})
    assert tree.status_code == 200, tree.text
    row = next(d for d in tree.json()["documents"]
               if d["document_id"] == doc_id)
    assert row["chats_unindexed"] is True
