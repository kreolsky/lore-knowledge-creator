"""Tool-API — chat recall: the caller's own other chats of the project.

The search half and its live-row predicate live in chat_sessions.recall_search,
shared with the person's own chat-search route; this handler adds the key auth,
the off-switch, the calling conversation's exclusion and anchor, the window read,
and the skill pack's list (whole-chat find), read (whole-chat paging),
export_chat (the whole chat as a JSON file in the sandbox) and
view_chat_image (one attached image) tools over the SAME predicate.

open_topic and close_topic are the pack's WRITES: open_topic marks a topic of the
calling conversation open on the user's quoted words; close_topic closes any open
topic of the visible chats, re-proved against `visible_sessions` at call time.
list_open_topics serves by default what the calling chat's «Left open» received.

# ARCH (dsh comparison, recorded per the rented-brain rule): dsh already ships
# cross-session query machinery — `ctx.sessionQuery`, consumed by
# vendor/dsh/packages/context/session-reference (@label mentions turned into
# bounded read-only snapshots of other DSH sessions as untrusted background
# context) and the experimental agent-team session-query. This layer is NOT a
# relay of that: it answers over LORE chat rows, and the deltas dsh cannot
# state are the reason it exists here — (1) branch chains: a Lore chat is a
# continuation lineage (compacted_from), resolved via
# conversation_session_ids, not one dsh session id; (2) scope anchor + viewer
# gating: a subtree-scoped key anchors recall at a document subtree
# (require_scope_document) and visible_sessions gates to sessions the CALLER
# may see; (3) in-app-only key policy: _require_in_app_agent closes the
# person's chat corpus to external/user-minted keys — dsh has no Lore key
# policy to enforce.
"""
import base64
import binascii
import functools
import json
import logging
import re
from datetime import UTC, datetime
from typing import NamedTuple

import settings
from agent.context import get_agent_context, owned_session_row
from agent_config_load import instance_skill_disabled
from chat_memory import open_threads, persona_chats
from chat_sessions.conversation import conversation_session_ids
from chat_sessions.recall import CHAT_RECALL_SKILL
from chat_sessions.recall_search import (
    MESSAGE_FIELDS,
    live_rows,
    require_scope_document,
    root_documents,
    search_chats,
    visible_sessions,
)
from fastapi import Body, Depends, HTTPException

from access import require_full_project_access
from db import get_db, iso_str
from jobs.tasks.chat_topics_answer import is_open, own_words, topic_at, verified_outcome
from jobs.tasks.chat_topics_seed import (
    close_opened_topic,
    close_stored_topic,
    store_opened_topic,
    topics_with_opened,
)
from models import (
    ToolCloseTopic,
    ToolExportChat,
    ToolListMyChats,
    ToolListOpenTopics,
    ToolOpenTopic,
    ToolReadMyChat,
    ToolSearchMyChats,
    ToolViewChatImage,
)
from routes.tool_api._common import _require_in_app_agent
from routes.tool_api._image_view import VIEW_CHAT_IMAGE_MAX_BYTES, image_envelope
from routes.tool_api.sandbox.files import write_workspace_file
from routes.tool_api_telemetry import track_agent_tool
from scope import subtree_doc_ids

logger = logging.getLogger(__name__)

#: A timestamp as the tools return it: a str passes through, absent is "".
iso = functools.partial(iso_str, default="", passthrough_str=True)

CHAT_RECALL_WINDOW_CHARS = 8000
CHAT_READ_PAGE_CHARS = 30000


@track_agent_tool("search_my_chats")
async def tool_search_my_chats(
    body: ToolSearchMyChats = Body(...),
    ctx: dict = Depends(get_agent_context),
):
    """Search the caller's other chats of the key's project, or read the turns
    around one hit. Refused while the admin disabled the `chat-recall` skill —
    the route is reachable by a key directly, so the skill tombstone alone does
    not stop it."""
    _require_in_app_agent(ctx)
    db = await get_db()
    if await instance_skill_disabled(db, CHAT_RECALL_SKILL):
        raise HTTPException(status_code=403,
                            detail="chat-recall is disabled by the administrator")
    user_id, project_id = ctx["user"]["user_id"], ctx["project_id"]
    exclude, anchor = await _current_conversation(db, ctx)
    if body.message_id is not None:
        sessions = await visible_sessions(db, user_id, project_id, exclude,
                                          viewer_doc_id=anchor)
        return await _read_window(db, sessions, body.message_id, body.offset)
    # INVARIANT: the search spans every persona of the caller's chats — no origin_persona_id filter.
    # Why: the information is the user's, not the persona's; a persona reaching the user's chat with
    # another persona on request is a convenience (operator). Only the preloaded blocks are per persona.
    return await search_chats(
        db, user_id, project_id, body.query, exclude=exclude, scope=body.scope,
        anchor_doc_id=anchor, under_document_id=body.under_document_id,
        viewer_doc_id=anchor)


async def _current_conversation(db, ctx: dict) -> tuple[set[str], str | None]:
    """`(every session of the calling conversation, its scope document)`, or
    `(empty, None)` when there is none.

    WHY: the exclusion is a relevance filter, not a wall — an absent header or a
    session the caller does not own runs the search unexcluded instead of
    refusing; the header can only narrow the result, never widen it.
    """
    if not ctx.get("session_id"):
        return set(), None
    session = await owned_session_row(ctx)
    if not session:
        return set(), None
    root = session.get("thread_id") or ctx["session_id"]
    anchor = (await root_documents(db, {root})).get(root)
    return await conversation_session_ids(db, ctx["session_id"], session), anchor


# ─── window read ─────────────────────────────────────────────────────────────


def _image_marker(m: dict) -> dict:
    """The `images: N` marker for one served message — a COUNT, never bytes or
    URLs: the text results stay cheap and the agent learns an image exists
    without seeing it (the pixels are asked for with `view_chat_image`)."""
    n = m.get("n_images") or 0
    return {"images": n} if n > 0 else {}


async def _session_chain(db, chat_id: str) -> list[dict]:
    """The session's messages in parent_id order. Deleted rows are walked (a
    deleted row never splits the chain) and dropped from the result. Image
    COUNTS ride along (`array::len`, computed in the DB so a data-URI payload
    never enters a text read) for the `images: N` marker."""
    rows = await db.query(
        f"SELECT {MESSAGE_FIELDS}, deleted_at, "
        "IF images IS NONE THEN 0 ELSE array::len(images) END AS n_images "
        "FROM messages WHERE chat_id = $cid",
        {"cid": chat_id},
    ) or []
    return _chain_order(rows)


async def _light_chains(db, chat_ids: list[str]) -> dict[str, list[dict]]:
    """`{chat_id: chain}` for many sessions in ONE query, without content — the
    shape `_turns` groups (ids, roles, order), enough to place topics on turns."""
    rows = await db.query(
        "SELECT meta::id(id) AS id, chat_id, role, created_at, parent_id, deleted_at "
        "FROM messages WHERE chat_id IN $cids",
        {"cids": chat_ids},
    ) or []
    by_chat: dict[str, list[dict]] = {}
    for r in rows:
        by_chat.setdefault(r["chat_id"], []).append(r)
    return {cid: _chain_order(rs) for cid, rs in by_chat.items()}


def _chain_order(rows: list[dict]) -> list[dict]:
    """One session's rows in parent_id order, deleted ones walked and dropped."""
    ids = {r["id"] for r in rows}
    children: dict[str | None, list[dict]] = {}
    for r in rows:
        key = r.get("parent_id") if r.get("parent_id") in ids else None
        children.setdefault(key, []).append(r)
    ordered: list[dict] = []
    frontier = sorted(children.get(None, []), key=lambda r: iso(r.get("created_at")))
    seen: set[str] = set()
    while frontier:
        row = frontier.pop(0)
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        ordered.append(row)
        kids = sorted(children.get(row["id"], []), key=lambda r: iso(r.get("created_at")))
        frontier = kids + frontier
    return [r for r in ordered if r.get("deleted_at") is None]


def _turns(chain: list[dict]) -> list[list[dict]]:
    """Group a chain into turns: each user message opens one."""
    turns: list[list[dict]] = []
    for row in chain:
        if row["role"] == "user" or not turns:
            turns.append([row])
        else:
            turns[-1].append(row)
    return turns


def _window_messages(window: list[dict], hit_id: str, offset: int) -> tuple[list[dict], int | None]:
    """The window's messages within CHAT_RECALL_WINDOW_CHARS, and the hit's
    next_offset while it continues. The hit is served first; a hit over the
    budget (or a paging call, offset > 0) is served alone."""
    hit = next(m for m in window if m["id"] == hit_id)
    end = offset + CHAT_RECALL_WINDOW_CHARS
    served = {hit_id: hit["content"][offset:end]}
    next_offset = end if len(hit["content"]) > end else None
    remaining = 0 if offset or next_offset else CHAT_RECALL_WINDOW_CHARS - len(served[hit_id])
    pos = [m["id"] for m in window].index(hit_id)
    for i in sorted(range(len(window)), key=lambda i: abs(i - pos)):
        m = window[i]
        if m["id"] == hit_id or remaining <= 0:
            continue
        served[m["id"]] = m["content"][:remaining]
        remaining -= len(served[m["id"]])
    out = [{
        "message_id": m["id"], "role": m["role"], "created_at": iso(m.get("created_at")),
        "content": served[m["id"]],
        **({"truncated": True} if len(served[m["id"]]) < len(m["content"]) else {}),
        **_image_marker(m),
    } for m in window if m["id"] in served]
    return out, next_offset


async def _read_window(db, sessions: dict, message_id: str, offset: int) -> dict:
    """The hit's turn plus one turn above and below. A message outside the
    caller's visible sessions is a uniform 404 — no existence oracle."""
    hit = (await live_rows(db, {message_id}, sessions)).get(message_id)
    if not hit:
        raise HTTPException(status_code=404, detail="message not found")
    turns = _turns(await _session_chain(db, hit["chat_id"]))
    i = next(n for n, t in enumerate(turns) if any(m["id"] == message_id for m in t))
    window = [m for t in turns[max(0, i - 1):i + 2] for m in t]
    messages, next_offset = _window_messages(window, message_id, offset)
    result: dict = {
        "chat_id": hit["chat_id"], "chat_title": sessions[hit["chat_id"]]["title"],
        "hit_message_id": message_id, "total_chars": len(hit["content"]),
        "messages": messages,
    }
    if i >= 2:
        result["earlier"] = turns[i - 2][0]["id"]
    if i + 2 < len(turns):
        result["later"] = turns[i + 2][0]["id"]
    if next_offset is not None:
        result["next_offset"] = next_offset
    return result


# ─── table of contents: the labeller's topics placed on turns ─────────────────


async def _tocs(db, chat_ids: list[str]) -> dict[str, dict]:
    """`{chat_id: {topics, labelled_ids}}` for the ids that have a chat_tocs row.

    # see INVARIANT in chat_memory.persona_chats
    # (read_my_chat's current-session arm passes owned_session_row's id instead.)
    """
    if not chat_ids:
        return {}
    rows = await db.query(
        "SELECT meta::id(id) AS cid, topics, labelled_ids "
        "FROM $ids.map(|$x| type::record('chat_tocs', $x))",
        {"ids": sorted(chat_ids)},
    ) or []
    return {r["cid"]: r for r in rows if r.get("cid")}


def _toc_fields(toc: dict | None, turns: list[list[dict]]) -> dict:
    """`topics` (`null` without a toc row), and `unlabelled_from_turn` /
    `unlabelled_turns` while a turn is not labelled yet. A topic's `turn` is the
    index of its first exchange among `turns` (the `from_turn` that jumps to it),
    `message_id` that exchange's user message; exchanges are keyed by the user
    message that opens a turn (chat_topics.group_exchanges), so only such turns
    count as labellable. `facts` (`[{text, turn, message_id}]`, left out where
    none) is the labeller's note of what was established in the topic, each with
    its own exchange — a fact whose message is not an opening one is left out."""
    opening = {t[0]["id"]: i for i, t in enumerate(turns) if t[0]["role"] == "user"}
    fields: dict = {"topics": None}
    if toc is not None:
        topics = []
        for t in toc.get("topics") or []:
            placed = sorted((opening[m], m) for m in t.get("message_ids") or [] if m in opening)
            # WHY skip: a topic whose turns are all gone is stale; verify_tocs
            # drops the whole toc at the next pass of a chat that is being labelled.
            if placed:
                facts = [{"text": f["text"], "turn": opening[f["message_id"]], "message_id": f["message_id"]}
                         for f in t.get("facts") or [] if f.get("message_id") in opening]
                topics.append({"title": t["title"], "synopsis": t["synopsis"],
                               "turn": placed[0][0], "message_id": placed[0][1],
                               **{k: t[k] for k in ("kind", "outcome", "marks") if t.get(k)},
                               **({"facts": facts} if facts else {})})
        fields["topics"] = sorted(topics, key=lambda t: t["turn"])
    labelled = set((toc or {}).get("labelled_ids") or [])
    first = next((i for mid, i in opening.items() if mid not in labelled), None)
    if first is not None:
        fields["unlabelled_from_turn"] = first
        fields["unlabelled_turns"] = len(turns) - first
    return fields


def _chars(value: object) -> int:
    """Serialized size of a served value — the unit CHAT_READ_PAGE_CHARS counts."""
    return len(json.dumps(value, ensure_ascii=False, default=str))


# ─── list: the caller's chats, one row each ───────────────────────────────────


@track_agent_tool("list_my_chats")
async def tool_list_my_chats(
    body: ToolListMyChats = Body(...),
    ctx: dict = Depends(get_agent_context),
):
    """List the caller's other chats of the key's project — the whole pack, not
    only the indexed ones. Refused while the admin disabled the `chat-recall`
    skill, for the same reason as the search."""
    _require_in_app_agent(ctx)
    db = await get_db()
    if await instance_skill_disabled(db, CHAT_RECALL_SKILL):
        raise HTTPException(status_code=403,
                            detail="chat-recall is disabled by the administrator")
    user_id, project_id = ctx["user"]["user_id"], ctx["project_id"]
    exclude, anchor = await _current_conversation(db, ctx)
    sessions = await _listed_sessions(db, user_id, project_id, exclude,
                                      body.under_document_id, anchor)
    rows = await _list_rows(db, sessions)
    if body.title_contains is not None:
        needle = body.title_contains.lower()
        rows = [r for r in rows if needle in r["title"].lower()]
    rows.sort(key=_recency, reverse=True)
    limit = body.limit
    if limit is None:
        limit = await settings.get("CHAT_LIST_TOPICS_LIMIT") if body.with_topics else 50
    page = rows[body.offset:body.offset + limit]
    if body.with_topics:
        await _attach_topics(db, page)
    page = _fit_page(page)
    result: dict = {"rows": page, "total": len(rows)}
    if body.offset + len(page) < len(rows):
        result["next_offset"] = body.offset + len(page)
    return result


async def _attach_topics(db, page: list[dict]) -> None:
    """Add `_toc_fields` to each row; tocs and chains are read in one query
    each over the page's ids (already visible_sessions' output)."""
    ids = [r["chat_id"] for r in page]
    tocs = await _tocs(db, ids)
    chains = await _light_chains(db, ids)
    for row in page:
        row.update(_toc_fields(tocs.get(row["chat_id"]),
                               _turns(chains.get(row["chat_id"], []))))


def _fit_page(page: list[dict]) -> list[dict]:
    """Whole rows while their serialized size fits CHAT_READ_PAGE_CHARS; the
    first row is always served. The rest is the next page (`next_offset`)."""
    budget = CHAT_READ_PAGE_CHARS
    for n, row in enumerate(page):
        budget -= _chars(row)
        if n and budget < 0:
            return page[:n]
    return page


async def _listed_sessions(
    db, user_id: str, project_id: str, exclude: set[str], under_document_id: str | None,
    viewer_doc_id: str | None = None,
) -> dict:
    """The list's session set: the shared visible predicate, narrowed to a
    document subtree on request (the same arm as the search's `subtree` scope,
    404 on an unknown / deleted / foreign root included)."""
    if under_document_id is None:
        return await visible_sessions(db, user_id, project_id, exclude,
                                      viewer_doc_id=viewer_doc_id)
    await require_scope_document(project_id, under_document_id)
    under = set(await subtree_doc_ids(under_document_id, project_id))
    return await visible_sessions(db, user_id, project_id, exclude, under,
                                  viewer_doc_id=viewer_doc_id)


async def _list_rows(db, sessions: dict) -> list[dict]:
    """One row per visible session (a branch is its own session and its own
    transcript). Counts and last-message come from ONE grouped query over live
    messages — never one query per session; a session with none keeps its
    `created_at` as `last_message_at`."""
    agg = await db.query(
        "SELECT chat_id, count() AS n, "
        "time::from_unix(math::max(time::unix(created_at))) AS last_at "
        "FROM messages WHERE chat_id IN $sids AND deleted_at IS NONE GROUP BY chat_id",
        {"sids": sorted(sessions)},
    ) or []
    stats = {r["chat_id"]: r for r in agg}
    titles = await _document_titles(db, {s["document_id"] for s in sessions.values()})
    return [{
        "chat_id": sid, "thread_id": s["root"], "title": s["title"],
        "document_id": s["document_id"],
        "document_title": titles.get(s["document_id"]),
        "created_at": iso(s.get("created_at")),
        "last_message_at": iso((stats.get(sid) or {}).get("last_at") or s.get("created_at")),
        "message_count": (stats.get(sid) or {}).get("n", 0),
    } for sid, s in sessions.items()]


async def _document_titles(db, doc_ids) -> dict[str, str]:
    """`{document_id: title}` for the ids that have one. No deleted_at filter —
    a live branch can sit under a dead root, which still has a name."""
    ids = sorted(d for d in doc_ids if d)
    if not ids:
        return {}
    rows = await db.query(
        "SELECT meta::id(id) AS did, title "
        "FROM $ids.map(|$x| type::record('documents', $x))",
        {"ids": ids},
    ) or []
    return {r["did"]: r.get("title") or "" for r in rows if r.get("did")}


def _recency(row: dict) -> tuple[str, str, str]:
    """The list's order: `last_message_at` desc, ties by `created_at` then id
    (ISO strings compare chronologically — same unit the chain walk sorts by)."""
    return (row["last_message_at"], row["created_at"], row["chat_id"])


# ─── read: one chat, pages of whole turns ─────────────────────────────────────


@track_agent_tool("read_my_chat")
async def tool_read_my_chat(
    body: ToolReadMyChat = Body(...),
    ctx: dict = Depends(get_agent_context),
):
    """Read one of the caller's other chats whole, from its first turn, in pages
    of whole turns — or, with `chat_id` omitted, the caller's CURRENT session:
    the fallback read for messages the prompt no longer carries (chats started
    before the image marker, compacted history). Refused while the admin
    disabled the `chat-recall` skill; a chat outside the visible set is a
    uniform 404 — no existence oracle (an explicit `chat_id` inside the calling
    conversation included: sibling branches are not addressable, only the
    OMISSION reads the current session)."""
    _require_in_app_agent(ctx)
    db = await get_db()
    if await instance_skill_disabled(db, CHAT_RECALL_SKILL):
        raise HTTPException(status_code=403,
                            detail="chat-recall is disabled by the administrator")
    chat_id, chat = await _read_target(db, ctx, body.chat_id)
    turns = _turns(await _session_chain(db, chat_id))
    result: dict = {
        "chat_id": chat_id, "chat_title": chat["title"],
        "document_id": chat.get("document_id"), "total_turns": len(turns),
    }
    budget = CHAT_READ_PAGE_CHARS
    if body.topics_only or body.from_turn == 0:
        toc = _toc_fields((await _tocs(db, [chat_id])).get(chat_id), turns)
        result.update(toc)
        if body.topics_only:
            return result
        # WHY the floor: a huge toc must not starve the first turn to an empty cut.
        budget = max(budget - _chars(toc), CHAT_READ_PAGE_CHARS // 2)
    page, next_turn = _read_page(turns, body.from_turn, budget)
    result["turns"] = page
    if next_turn is not None:
        result["next_turn"] = next_turn
    return result


@track_agent_tool("export_chat")
async def tool_export_chat(
    body: ToolExportChat = Body(...),
    ctx: dict = Depends(get_agent_context),
):
    """Write one of the caller's chats, whole, as JSON into the caller's
    sandbox workspace. The target set is read_my_chat's (`_read_target`): the
    visible-set wall holds, omission = the calling chat. The path is
    backend-derived, never agent-supplied; the console-key gate rides on
    write_workspace_file, full project access on the console's own rule."""
    _require_in_app_agent(ctx)
    db = await get_db()
    if await instance_skill_disabled(db, CHAT_RECALL_SKILL):
        raise HTTPException(status_code=403,
                            detail="chat-recall is disabled by the administrator")
    await require_full_project_access(ctx["project_id"], ctx["user"], "use the sandbox")
    chat_id, chat = await _read_target(db, ctx, body.chat_id)
    turns = _turns(await _session_chain(db, chat_id))
    payload = {
        "chat_id": chat_id, "chat_title": chat["title"],
        "document_id": chat.get("document_id"),
        "exported_at": datetime.now(UTC).isoformat(),
        "turns": [[_message_row(m, m["content"]) for m in turn] for turn in turns],
    }
    data = json.dumps(payload, ensure_ascii=False, indent=1).encode()
    path = await write_workspace_file(ctx, f"exports/chat-{chat_id}.json", data)
    return {"path": path, "total_turns": len(turns), "bytes": len(data)}


async def _read_target(db, ctx: dict, requested: str | None) -> tuple[str, dict]:
    """`(chat_id, {title, document_id})` of the chat `read_my_chat` serves, or 404."""
    if requested is None:
        # ARCH: the current-session arm — the ONE read of the calling
        # conversation the pack allows, addressed by OMISSION and not by id:
        # the session is the caller's own (`owned_session_row`, the same
        # ownership predicate every X-Agent-Session-Id consumer uses), so the
        # visible-set wall is meaningless here, while an explicit chat_id
        # inside `exclude` must keep today's 404 (a sibling branch is a
        # different transcript).
        chat_id = ctx.get("session_id") or ""
        session = await owned_session_row(ctx) if chat_id else None
        if not session:
            raise HTTPException(status_code=404, detail="chat not found")
        chat = {"title": session.get("title") or "",
                "document_id": session.get("document_id")}
    else:
        user_id, project_id = ctx["user"]["user_id"], ctx["project_id"]
        exclude, anchor = await _current_conversation(db, ctx)
        chat_id = requested
        chat = (await visible_sessions(db, user_id, project_id, exclude,
                                       viewer_doc_id=anchor)).get(chat_id)
        if not chat:
            raise HTTPException(status_code=404, detail="chat not found")
    return chat_id, chat


def _read_page(
    turns: list[list[dict]], from_turn: int, budget: int = CHAT_READ_PAGE_CHARS,
) -> tuple[list[list[dict]], int | None]:
    """Whole turns from `from_turn` while they fit `budget` characters; the
    first turn is always served, so a page is never empty before the end.
    Returns `(served turns, next from_turn or None)`."""
    page: list[list[dict]] = []
    i = from_turn
    while i < len(turns):
        turn = turns[i]
        if page and sum(len(m["content"]) for m in turn) > budget:
            break
        served, cut = _serve_turn(turn, budget)
        page.append(served)
        budget -= sum(len(m["content"]) for m in served)
        i += 1
        if cut:
            break
    return page, (i if i < len(turns) else None)


def _serve_turn(turn: list[dict], budget: int) -> tuple[list[dict], bool]:
    """One turn's messages within `budget`. Every message is capped at
    CHAT_READ_PAGE_CHARS (a huge paste before the reply
    is never served whole); the turn's LAST message is additionally capped at
    the page budget still unused. A cut message — any position — carries
    `truncated` + `next_offset` (its tail is read with `search_my_chats`);
    a cut NON-last message does not stop the turn, so the turn's later
    messages are still served and nothing is orphaned. Returns `(served
    rows, the page must stop after this turn)`."""
    served: list[dict] = []
    cut = False
    for i, m in enumerate(turn):
        last = i == len(turn) - 1
        if not last:
            served.append(_message_row(m, m["content"][:CHAT_READ_PAGE_CHARS]))
            if len(m["content"]) > CHAT_READ_PAGE_CHARS:
                cut = True
        elif len(m["content"]) <= budget:
            served.append(_message_row(m, m["content"]))
        else:
            piece = m["content"][:budget] if budget > 0 else ""
            served.append(_message_row(m, piece))
            cut = True
            break
    return served, cut


def _message_row(m: dict, content: str) -> dict:
    """A served message; a cut one is marked `truncated` with `next_offset` (the
    number of its characters served — its rest is read with `search_my_chats`)."""
    row: dict = {
        "message_id": m["id"], "role": m["role"],
        "created_at": iso(m.get("created_at")), "content": content,
        **_image_marker(m),
    }
    if len(content) < len(m["content"]):
        row["truncated"] = True
        row["next_offset"] = len(content)
    return row


# ─── open topics: list, open, close ───────────────────────────────────────────


def _topic_to_close(topics: list[dict], first_id: str, title: str | None) -> tuple[dict | None, str]:
    """The topic `close_topic` addresses and, when there is none, why: among the
    chat's topics whose first exchange is `first_id`, the one — or, where several
    share it, the one titled `title`. A shared id is ambiguous without a title that
    names one: closing "the open one" would close the wrong topic when the user
    meant an already-closed one."""
    topic = topic_at(topics, first_id, (title,) if title else ())
    if topic is not None:
        return topic, ""
    if not any((t.get("message_ids") or [None])[0] == first_id for t in topics):
        return None, ("no topic of that chat starts at that message — it was re-labelled "
                      "or edited away, or the address is wrong")
    return None, ("several topics of that chat start at that message — pass the `title` "
                  "of the one to close")


async def _close_topic(db, ctx: dict, body: ToolCloseTopic) -> dict:
    """The close, every refusal with its reason (the handler's contract): the chat
    not visible → the address names no single topic; a topic no longer open is a
    no-op; then the one conditional write, and 409 when the topic changed under it."""
    exclude, anchor = await _current_conversation(db, ctx)
    sessions = await visible_sessions(db, ctx["user"]["user_id"], ctx["project_id"], exclude,
                                      viewer_doc_id=anchor)
    # WHY the calling conversation is admitted for its `opened_topics` only: the user
    # may take back an open mark in the chat that set it; its labelled topics are
    # closed from another chat, as before.
    own = body.chat_id in exclude
    if body.chat_id not in sessions and not own:
        raise HTTPException(
            status_code=403,
            detail=f"chat {body.chat_id} is not one of your visible chats (hidden, unindexed, "
                   "or deleted) — its topic cannot be closed from here")
    topics = (await topics_with_opened(db, [body.chat_id])).get(body.chat_id) or []
    # WHY an opened entry at a labelled topic's first exchange is dropped: «Left open»
    # does not list it (chat_memory._chat_threads), so it must not make the address ambiguous.
    starts = {(t.get("message_ids") or [None])[0] for t in topics if not t.get("opened")}
    topics = [t for t in topics if not (t.get("opened") and t["message_ids"][0] in starts)]
    if own:
        topics = [t for t in topics if t.get("opened")]
    topic, why = _topic_to_close(topics, body.message_id, body.title)
    if topic is None:
        raise HTTPException(status_code=403, detail=why)
    if not is_open(topic):
        # WHY a no-op and not a refusal: the topic is already off «Left open» — what the
        # user asked for already holds.
        logger.info("close_topic: not open chat=%s message=%s title=%r outcome=%s — no-op",
                    body.chat_id, body.message_id, topic["title"], topic.get("outcome"))
        return {"closed": True, "title": topic["title"]}
    closed_at = datetime.now(UTC).isoformat()
    close = close_opened_topic if topic.get("opened") else close_stored_topic
    if not await close(db, body.chat_id, body.message_id, topic["title"], body.outcome,
                       ctx["session_id"], closed_at):
        raise HTTPException(
            status_code=409,
            detail="the topic changed while it was being closed — list the open topics "
                   "again and retry")
    logger.info("close_topic: chat=%s message=%s title=%r outcome=%s closed_in=%s",
                body.chat_id, body.message_id, topic["title"], body.outcome, ctx["session_id"])
    return {"closed": True, "title": topic["title"]}


async def _recall_gate(ctx: dict):
    """The pack's common entry: in-app agent only, refused while the admin disabled
    the `chat-recall` skill. Returns the db."""
    _require_in_app_agent(ctx)
    db = await get_db()
    if await instance_skill_disabled(db, CHAT_RECALL_SKILL):
        raise HTTPException(status_code=403,
                            detail="chat-recall is disabled by the administrator")
    return db


@track_agent_tool("close_topic")
async def tool_close_topic(
    body: ToolCloseTopic = Body(...),
    ctx: dict = Depends(get_agent_context),
):
    """Close one open topic of the caller's visible chats on the user's plain
    words — no approval step. Refused while the admin disabled the `chat-recall`
    skill; refused, each with its reason, for a chat `visible_sessions` does not
    return and for an address that does not name exactly one topic; a topic
    already closed or no longer open is a no-op. Returns `{closed: true, title}`.

    # INVARIANT(security): the scope is the visible-session wall, re-read at call time.
    # Why: the user may close any topic of their own visible chats (operator ruling);
    # a guessed `(chat_id, message_id)` must not reach another person's or a hidden chat.
    """
    db = await _recall_gate(ctx)
    return await _close_topic(db, ctx, body)


@track_agent_tool("open_topic")
async def tool_open_topic(
    body: ToolOpenTopic = Body(...),
    ctx: dict = Depends(get_agent_context),
):
    """Mark a topic of THIS conversation open on the user's own words: `message_id`
    must be a live user message of the calling conversation and `quote` must stand
    in it (the labeller's quote rule). Stored on the calling session's
    `opened_topics`; «Left open» lists it from the next conversation on. Returns
    `{opened: true, title, chat_id, message_id}`; the same open entry twice is a no-op.

    # INVARIANT(security): only a message of the caller's own conversation, quoted.
    # Why: an open topic is a claim about what the user left hanging — the user's
    # words are its only evidence, and only their own chat may carry it.
    """
    db = await _recall_gate(ctx)
    exclude, _ = await _current_conversation(db, ctx)
    if not exclude:
        raise HTTPException(status_code=403, detail="open_topic needs the calling conversation")
    hit = (await live_rows(db, {body.message_id}, _conversation_sessions(exclude))).get(body.message_id)
    if hit is None or hit.get("role") != "user":
        raise HTTPException(status_code=403,
                            detail="message_id is not a user message of this conversation")
    outcome, quote = verified_outcome(
        {"outcome": body.outcome, "outcome_quote": body.quote}, [body.message_id],
        {body.message_id: own_words(hit.get("content") or "")})
    if quote is None:
        raise HTTPException(status_code=403,
                            detail="quote does not stand in that message — copy the user's own "
                                   "words exactly, as they wrote them")
    entry = {"message_id": body.message_id, "title": body.title.strip(), "outcome": outcome,
             "outcome_quote": quote, "opened_by": ctx["session_id"],
             "opened_at": datetime.now(UTC).isoformat()}
    added = await store_opened_topic(db, ctx["session_id"], entry)
    logger.info("open_topic: chat=%s message=%s title=%r outcome=%s added=%s",
                ctx["session_id"], body.message_id, entry["title"], outcome, added)
    return {"opened": True, "title": entry["title"], "chat_id": ctx["session_id"],
            "message_id": body.message_id}


def _thread_row(sid: str, date: str | None, topic: dict) -> dict:
    return {"chat_id": sid, "message_id": (topic.get("message_ids") or [""])[0],
            "title": topic["title"], "date": date, "outcome": topic.get("outcome"),
            "quote": topic.get("outcome_quote")}


@track_agent_tool("list_open_topics")
async def tool_list_open_topics(
    body: ToolListOpenTopics = Body(...),
    ctx: dict = Depends(get_agent_context),
):
    """The caller's open topics. Default: the «Left open» list THIS conversation
    received (its memory record — what the chat's memory row shows), as each topic
    stands now, closed ones left out. `all: true`: every open topic of the
    persona's visible chats, no limit and no window. Rows `{chat_id, message_id,
    title, date, outcome, quote}`; reads only over `visible_sessions`' output."""
    db = await _recall_gate(ctx)
    caller = await owned_session_row(ctx) if ctx.get("session_id") else None
    if not caller:
        raise HTTPException(status_code=403, detail="list_open_topics needs the calling conversation")
    memory = caller.get("memory") or {}
    if body.all:
        persona_id = memory.get("persona_id") or caller.get("origin_persona_id") or ""
        picked, _, _ = await persona_chats(
            db, session_id=ctx["session_id"], session=caller, user_id=ctx["user"]["user_id"],
            project_id=ctx["project_id"], persona_id=persona_id)
        threads = open_threads(picked, None)
        rows = [_thread_row(c["sid"], c["last_at"].date().isoformat(), t) for c, t in threads]
        return {"topics": rows, "total": len(rows)}
    exclude, anchor = await _current_conversation(db, ctx)
    visible = await visible_sessions(db, ctx["user"]["user_id"], ctx["project_id"], exclude,
                                     viewer_doc_id=anchor)
    received = [t for t in memory.get("threads") or [] if t.get("sid") in visible]
    topics = await topics_with_opened(db, [t["sid"] for t in received])
    dates = {c["sid"]: c.get("date") for c in memory.get("chats") or []}
    rows = []
    for t in received:
        current = topic_at(topics.get(t["sid"]) or [], t["message_id"], (t.get("title"),))
        if current and is_open(current):
            rows.append(_thread_row(t["sid"], dates.get(t["sid"]), current))
    return {"topics": rows, "total": len(rows)}


# ─── view: one attached image of a visible message ────────────────────────────

# The write-side admission (routes/chat/serializers.py `_validate_image_url`)
# lets in data URIs (`data:image/<subtype>;base64,<payload>`) and HTTPS URLs
# only; this parse mirrors that shape for the SERVED read.
_VIEW_IMAGE_DATA_URI_RE = re.compile(
    r"^data:(image/[a-z+]+);base64,(.+)$", re.IGNORECASE | re.DOTALL)


@track_agent_tool("view_chat_image")
async def tool_view_chat_image(
    body: ToolViewChatImage = Body(...),
    ctx: dict = Depends(get_agent_context),
):
    """One image attached to a message of the caller's other chats — the image
    follows the text under the pack's EXISTING visibility predicate: what
    `read_my_chat` cannot see, this cannot see either (uniform 404, no
    existence oracle). Refused while the admin disabled the `chat-recall` skill,
    like the rest of the pack.

    # INVARIANT(security): admission is the SAME predicate chain as the pack's reads.
    # Why: a byte route behind a weaker gate than the text reads would re-open
    #     what the pack's wall exists to close. The chain lives ONCE in
    #     `admit_chat_message` (own_conversation=False here — the calling
    #     conversation stays today's 404); error details carry no image data
    #     (the proxy forwards `buf.slice(0, 300)` to the model).
    """
    _require_in_app_agent(ctx)
    db = await get_db()
    admitted = await admit_chat_message(db, ctx, body.message_id,
                                        own_conversation=False)
    if body.index >= len(admitted.images):
        raise HTTPException(status_code=404, detail="image not found")
    return await _view_image_result(admitted.images[body.index], body, admitted)


def _conversation_sessions(ids: set[str]) -> dict[str, dict]:
    """A sessions-dict SHAPE over the conversation's session ids — `live_rows`
    and `_admitted_images` key on the ids only; the meta is never read on the
    own-conversation arm (import_file needs no title)."""
    return {sid: {"title": "", "root": sid, "document_id": None} for sid in ids}


class AdmittedChatMessage(NamedTuple):
    """One admitted chat message: its live row, its images, its chat title."""

    hit: dict
    images: list[str]
    chat_title: str


async def admit_chat_message(
    db, ctx: dict, message_id: str, *, own_conversation: bool,
) -> AdmittedChatMessage:
    """The pack's ONE admission chain for one chat message and its images —
    `tool_view_chat_image` and `import_file`'s attachment path call THIS,
    never a re-stated copy of the chain.

    `own_conversation=False` (view): the calling conversation stays invisible —
    today's uniform 404. `own_conversation=True` (import): a message of the
    calling conversation (any turn, any branch) is admitted FIRST, without the
    chat-recall off-switch — the prompt's image marker addresses exactly that
    conversation (today's attachment path never consulted the switch either);
    every other message then runs the recall wall verbatim (off-switch →
    `visible_sessions(viewer_doc_id=anchor)` → `live_rows`).

    # INVARIANT(security): the off-switch and the visible-session wall are the
    #     recall pack's whole boundary.
    #     Why: an image read behind a weaker gate than the text reads would
    #     re-open what the wall closes. A message outside the admitted
    #     sessions is a uniform 404 (no existence oracle), a dead message
    #     included: deleting a session soft-deletes its messages first
    #     (chat_sessions.delete), and `live_rows` re-checks `deleted_at IS
    #     NONE` on every read — so a deleted branch of the calling
    #     conversation is a 404 even on the own-conversation arm.
    """
    user_id, project_id = ctx["user"]["user_id"], ctx["project_id"]
    exclude, anchor = await _current_conversation(db, ctx)
    sessions: dict = {}
    hit: dict | None = None
    if own_conversation and exclude:
        sessions = _conversation_sessions(exclude)
        hit = (await live_rows(db, {message_id}, sessions)).get(message_id)
    if hit is None:
        if await instance_skill_disabled(db, CHAT_RECALL_SKILL):
            raise HTTPException(status_code=403,
                                detail="chat-recall is disabled by the administrator")
        sessions = await visible_sessions(db, user_id, project_id, exclude,
                                          viewer_doc_id=anchor)
        hit = (await live_rows(db, {message_id}, sessions)).get(message_id)
    if hit is None:
        raise HTTPException(status_code=404, detail="message not found")
    images = await _admitted_images(db, message_id, sessions)
    return AdmittedChatMessage(
        hit, images, sessions.get(hit["chat_id"], {}).get("title") or "",
    )


async def _admitted_images(db, message_id: str, sessions: dict) -> list[str]:
    """`messages.images` of the ADMITTED message. `live_rows` selects
    MESSAGE_FIELDS only, so the images are re-read here keyed by the admitted
    id, re-stating `deleted_at IS NONE AND chat_id IN $sids`; the images array
    is written only at create (MessageCreate / the driver claim / branch
    copies), so the served marker and this read cannot diverge (no TOCTOU)."""
    rows = await db.query(
        "SELECT images FROM messages "
        "WHERE meta::id(id) = $mid AND deleted_at IS NONE AND chat_id IN $sids",
        {"mid": message_id, "sids": sorted(sessions)},
    ) or []
    return (rows[0].get("images") if rows else None) or []


async def _view_image_result(
    url: str, body: ToolViewChatImage, admitted: AdmittedChatMessage,
) -> dict:
    """The served image: a stored data URI as `{image: {media_type, data}}`
    under the view cap; a linked (HTTPS) image answers `unavailable` with NO
    URL — Lore stores the link, never the bytes, never fetches it (SSRF)."""
    if not url.startswith("data:"):
        return {"unavailable": "image is a link, not stored in Lore",
                "chat_id": admitted.hit["chat_id"], "message_id": body.message_id,
                "index": body.index}
    match = _VIEW_IMAGE_DATA_URI_RE.match(url)
    if not match:
        raise HTTPException(status_code=400, detail="image is not a valid data URI")
    data = match.group(2)
    # Decoded size (base64 length overstates it ~4/3x): the cap names what the
    # DRIVER will admit, and that side sees decoded bytes.
    if (len(data) - data.count("=")) * 3 // 4 > VIEW_CHAT_IMAGE_MAX_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"image is over the {VIEW_CHAT_IMAGE_MAX_BYTES}-byte "
                   f"({VIEW_CHAT_IMAGE_MAX_BYTES // 1024 // 1024} MiB) view limit",
        )
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="image is not a valid data URI") from exc
    envelope = await image_envelope(raw, unsupported_detail="image is not a png/jpeg/gif/webp")
    return {"image": envelope["image"],
            "chat_id": admitted.hit["chat_id"], "message_id": body.message_id,
            "index": body.index, "chat_title": admitted.chat_title}
