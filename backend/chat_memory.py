"""Conversation memory — the block of a persona's chats with this user, built until the chat has received memory.

The block OPENS with «In effect now» (`states_under`): the `type: state` documents
under the persona's states folder whose `expires_at` has not passed, loaded whole —
current truth, taken when the chat starts, on a budget of its own (STATES_BUDGET). Then the earlier exchanges close to the message
that starts the chat (chat_auto_recall, run by the turn path and passed in ready), then
the chats' topics while the budget lasts: the newest chat, then the rest by last
message, newest first; a persona with `chat_memory_order: document` puts the chats
under the current document's subtree before the others. `chat_memory_budget` holds these two.

# ARCH: the block is built ONLY from `visible_sessions` (see SYSTEM: chat-recall,
# chat_sessions/recall_search.py) — the security function is called unchanged,
# and every later read (origin persona, chat_tocs, last message) runs over the
# session ids it returned, never as a selection of its own. The plugin injects
# the block as a `lore-memory` context message once per active surface (see
# ARCH in harness-driver/plugin/src/preload.ts); once a chat's record says it
# received chats (chat_sessions.memory) it is never rebuilt, so labelling
# another chat cannot void the provider's cache of the history.
"""
import logging
import re
from datetime import datetime, timedelta, timezone
from html import escape
from typing import TYPE_CHECKING

from chat_sessions.conversation import (
    conversation_session_ids,
    last_message_at,
    newest_branch_per_thread,
)
from chat_sessions.recall_search import MESSAGE_FIELDS, root_documents, visible_sessions

from config import count_tokens_approx
from db import get_db, parse_iso
from doc_properties import FRONTMATTER_RE, visible_header_docs
from scope import subtree_doc_ids

if TYPE_CHECKING:  # no runtime import — chat_auto_recall imports THIS module
    from chat_auto_recall import RecallResult

logger = logging.getLogger(__name__)

HEADER = (
    "# Recent conversations with this user\n"
    "A table of contents of the user's earlier chats with you: each line names what a stretch "
    "of a chat was ABOUT, not what the user said, felt or decided there.\n"
    "The chat tools named below come with the `chat-recall` skill: load it before you use them.\n"
    "Before you state, assume or save anything about the user from a line here, open its "
    "original with `search_my_chats` (message_id=…) or `read_my_chat` and rely on the messages. "
    "Without opening it, mention it only as a past topic (\"we talked about …\").\n"
    "One exception: what a line carries after `·` — `about: attitude («quote»)` — is the user's "
    "own words, quoted from that chat; rely on it as said THEN, for exactly what it names. "
    "Without such a mark, assume no like or dislike.\n"
    "A second exception: lines starting `user (message …)` / `assistant (message …)` are quoted "
    "originals, clipped — the last messages of a chat; rely on them as said then.\n"
    "The user's last conversation comes first. The list is cut to a budget and omits older chats "
    "and other not-yet-labelled ones — when the user "
    "refers to a conversation not listed here, find it with `search_my_chats` or `list_my_chats`."
)

# The newest chat's unlabelled tail: how many of its last exchanges are quoted.
TAIL_EXCHANGES = 2
# A quoted exchange: the user's words, then the answer at half the length — the user's
# words carry the attitude, the answer what was decided or given; the user's dominate.
USER_CHARS = 500
ANSWER_CHARS = 250

# The «In effect now» section: the tokens its loaded states may take together, and
# how many states it lists at most.
# WHY a budget apart from `chat_memory_budget`: states and earlier chats must not
# displace each other.
STATES_BUDGET = 4000
STATES_MAX = 30

# The header `type` of a state, and the name it had before.
STATE_TYPE = "state"
OLD_STATE_TYPE = "regime"

# The order of the section: in effect until a date, in effect open-ended, not begun
# yet, a document with the old type, a document whose header does not parse.
_ENDING, _OPEN, _UPCOMING, _OLD_TYPE, _UNREADABLE = range(5)

_STATE_CLOSE_RE = re.compile(r"<(?=/\s*state\b)", re.I)


def _states_header(under: str, now: datetime) -> str:
    # WHY "as of" the chat start: states are read once when the chat starts, so in a
    # chat continued for days one may have ended since — the model must see the date.
    # WHY "standing request … counts as this request": the base persona prompt lets the
    # agent change a document only when the request says to, and offer otherwise
    # (configs/agent_base_persona_prompt.md) — without it the states go stale.
    return (
        "# In effect now\n"
        f"The user's current states — standing circumstances they recorded, as of "
        f"{now.strftime('%Y-%m-%d')} (when this chat started), unlike the chats below; if the "
        "chat has gone on since, one may have ended. Take them into account without being asked. "
        "A `<state>` holds its document whole; a line starting with `-` is only a title — open its "
        "document (doc id given) before you rely on what it says.\n"
        "The user's standing request: keep these documents current. When the user says something "
        "that changes a state, update its document in the same turn — this counts as the request "
        "asking for that change. Write down what they said and keep the rest of the document as it is; "
        "a further change you think follows from it is an offer in your answer. Medicines, personal "
        "papers (a passport, a visa), bookings and money are the exception: say what you would change, "
        "and edit once the user confirms. When "
        f"a state ends, set its `expires_at`; when a new one begins, create its document under (doc {under}) "
        f"with `type: {STATE_TYPE}` in the header, `starts_at` if it begins later and `expires_at` if its "
        "end is known."
    )


def _state_start(value) -> datetime | None:
    """The moment a state begins: a datetime is itself (naive = UTC), a date-only
    value is that day's 00:00 UTC. None = missing or unparseable."""
    if not isinstance(value, str):
        return None
    try:
        start = datetime.fromisoformat(value)
    except ValueError:
        return None
    return start if start.tzinfo else start.replace(tzinfo=timezone.utc)


def _state_end(value) -> datetime | None:
    """The moment a state stops: a datetime is its own end (naive = UTC); a
    date-only value ends at the NEXT day's 00:00 UTC — through that date
    inclusive. None = missing or unparseable.
    WHY not the start's reading for a date: it takes `2026-12-15` as that
    day's midnight, which ends the state a day early."""
    moment = _state_start(value)
    if moment is None or len(value) != 10 or moment.year == datetime.max.year:
        return moment  # `9999-12-31`, written for "forever", has no next day
    return moment + timedelta(days=1)


def _state_rows(rows: list[dict], now: datetime) -> list[tuple[int, dict]]:
    """The rows the section shows, ordered: `(rank, row)` — ranks as declared above,
    soonest end (or start, when upcoming) first inside a rank. Expired rows and rows
    of another type are dropped; a missing or unparseable `expires_at` never expires,
    an unparseable `starts_at` counts as begun."""
    far = datetime.max.replace(tzinfo=timezone.utc)
    kept = []
    for row in rows:
        if row.get("props_error"):
            kept.append((_UNREADABLE, far, row))
            continue
        props = row.get("props") or {}
        end, start = _state_end(props.get("expires_at")), _state_start(props.get("starts_at"))
        if props.get("type") not in (STATE_TYPE, OLD_STATE_TYPE) or (end and end <= now):
            continue
        if props["type"] == OLD_STATE_TYPE:
            kept.append((_OLD_TYPE, far, row))
        elif start and now < start:
            kept.append((_UPCOMING, start, row))
        else:
            kept.append((_ENDING, end, row) if end else (_OPEN, far, row))
    return [(rank, row) for rank, _, row in sorted(kept, key=lambda k: k[:2])]


def _state_text(row: dict, content: str) -> str:
    """One state whole: its body, line breaks kept, header stripped.
    WHY tags, and a closing one inside the body neutralised: a whole body carries
    its own headings and would run into the next state."""
    props = row.get("props") or {}
    until = props.get("expires_at")
    attrs = f'title="{escape(row.get("title") or "Untitled")}" doc="{row["id"]}"'
    if until is not None:
        attrs += f' until="{escape(str(until))}"'
    marks = "".join(f" [{key} unreadable — fix it]" for key, read in
                    (("starts_at", _state_start), ("expires_at", _state_end))
                    if props.get(key) is not None and read(props[key]) is None)
    body = _STATE_CLOSE_RE.sub("&lt;", FRONTMATTER_RE.sub("", content, count=1).strip())
    return f"<state {attrs}>{marks}\n{body}\n</state>"


def _state_line(rank: int, row: dict) -> str:
    """A state by its title alone, with the reason its body is not there."""
    # WHY `·` is replaced: as in _topic_line — the mark separates trusted parts.
    title = (row.get("title") or "Untitled").replace("·", "-")
    named = f"{title} (doc {row['id']})"
    if rank == _UPCOMING:
        return f"- from {row['props']['starts_at']} · {named}"
    reason = {
        _OLD_TYPE: f'old type "{OLD_STATE_TYPE}" — change it to "{STATE_TYPE}"',
        _UNREADABLE: "header unreadable — fix it",
    }.get(rank, "not loaded: over the size limit — open the document")
    return f"- {named} [{reason}]"


def _state_entries(kept: list[tuple[int, dict]], contents: dict[str, str]) -> tuple[list[str], list[str]]:
    """The section's entries for `kept` (_state_rows), `contents` keyed by id, and
    the titles of the states in effect that did not fit STATES_BUDGET.
    WHY never a partial body: a cut dose or limit reads as the complete one. A state
    that does not fit becomes a title line; a later, smaller one may still fit."""
    entries, over, used = [], [], 0
    for rank, row in kept:
        if rank in (_ENDING, _OPEN):
            text = _state_text(row, contents.get(row["id"]) or "")
            cost = count_tokens_approx(text)
            if used + cost <= STATES_BUDGET:
                used += cost
                entries.append(text)
                continue
            over.append(row.get("title") or "Untitled")
        entries.append(_state_line(rank, row))
    return entries, over


async def states_text(user: dict, project_id: str, folder: str, now: datetime) -> tuple[str, int, list[str]]:
    """The «In effect now» section for the persona's states folder `folder`, how many
    states it lists and the titles of those too big to load; ("", 0, []) = none.
    Read as `user` through visible_header_docs — the visibility every property
    consumer uses; PIN-locked pages are absent. `folder` is already resolved to a
    document id (task_convention.doc_ref_id); raises HTTPException for a missing /
    unreadable folder."""
    rows = await visible_header_docs(project_id=project_id, user=user, scope_root=None, under=folder)
    every = _state_rows([r for r in rows if r.get("id") != folder], now)
    if not every:
        return "", 0, []
    kept = every[:STATES_MAX]
    contents: dict[str, str] = {}
    if ids := [row["id"] for rank, row in kept if rank in (_ENDING, _OPEN)]:
        db = await get_db()
        found = await db.query(
            "SELECT meta::id(id) AS id, content FROM $ids.map(|$x| type::record('documents', $x))",
            {"ids": ids},
        ) or []
        contents = {f["id"]: f.get("content") or "" for f in found}
    entries, over = _state_entries(kept, contents)
    if len(every) > STATES_MAX:
        entries.append(f"…and {len(every) - STATES_MAX} more under (doc {folder})")
    return "\n".join([_states_header(folder, now), *entries]), len(kept), over


def _exchange_text(exchange: dict) -> str:
    user = exchange["user"]
    lines = [f"user (message {user['id']}) {_day(user.get('created_at'))}: "
             f"{_clip(user['content'], USER_CHARS)}"]
    answer = exchange.get("answer")
    if answer:
        lines.append(f"assistant (message {answer['id']}): {_clip(answer['content'], ANSWER_CHARS)}")
    return "\n".join(lines)


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit].rstrip() + " …"


def _day(value: object) -> str:
    """The day a message was said, as an ISO date ("" when the row carries none)."""
    if isinstance(value, str):
        value = parse_iso(value) if value else None
    return value.date().isoformat() if isinstance(value, datetime) else ""


def _shown_topics(chat: dict) -> list[dict]:
    """The chat's topics the block carries: `smalltalk` (a greeting, chatter with no
    subject) is the chat's map for the human, not memory."""
    return [t for t in chat["topics"] if t.get("kind") != "smalltalk"]


def _topic_line(topic: dict) -> str:
    """`- [kind] title — synopsis · about: attitude («quote») (from message …)`,
    empty parts and `other` left out. Facts are not rendered: they cost the
    block 17 → 10 chats per budget on the memory bench; the tools serve them."""
    kind = topic.get("kind")
    head = f"[{kind}] " if kind and kind != "other" else ""
    # WHY `·` is replaced: HEADER tells the agent to trust what follows it, and the
    # title and synopsis are the model's words, not a verified quote.
    body = f"{topic['title']} — {topic['synopsis']}".replace("·", "-")
    marks = "".join(
        " · " + (f"{m['about']}: " if m["about"] else "") + f"{m['attitude']} («{m['quote']}»)"
        for m in topic.get("marks") or [])
    first = (topic.get("message_ids") or [""])[0]
    return f"- {head}{body}{marks} (from message {first})"


def _chat_text(chat: dict) -> str:
    lines = [f"{chat['date']} · {chat['title'] or 'Untitled'} (chat {chat['sid']})"]
    lines += [_topic_line(t) for t in _shown_topics(chat)]
    lines += [_exchange_text(e) for e in chat.get("tail") or []]
    return "\n".join(lines)


def render_block(
    chats: list[dict], budget: int, *, states: str = "", similar: str = "",
) -> tuple[str, list[dict]]:
    """The block for `chats` (already ordered) and the chats it lists: each
    chat WHOLE, in order, stopping right after the chat that brings the block
    to `budget` tokens. `states` («In effect now», states_text) opens the block on
    its own budget and is not counted; `similar` (the excerpts,
    chat_auto_recall.render_recall) follows and is counted first: it costs chats,
    never tokens on top. With no chats the block is those two alone ("" without them).

    WHY whole chats and a budget that is overshot: operator ruling — nothing
    is skipped, or a piece falls out of the thread of the conversation; the
    HEADER tells the agent to search for what did not fit.
    """
    opening = [part for part in (states, similar) if part]
    if not chats:
        return "\n\n".join(opening), []
    parts = [*opening, HEADER]
    shown: list[dict] = []
    used = count_tokens_approx("\n\n".join([p for p in (similar, HEADER) if p]))
    for chat in chats:
        text = _chat_text(chat)
        parts.append(text)
        shown.append(chat)
        used += count_tokens_approx("\n\n" + text)
        # INVARIANT: the first chat of the list — fill_chats puts the persona's newest
        # there — always goes in, over the budget if need be.
        # Why: operator ruling — the last conversation must be continuable.
        if used >= budget:
            break
    return "\n\n".join(parts), shown


def fill_chats(newest: dict | None, picked: list[dict], quoted: frozenset[str],
               first_docs: set[str]) -> list[dict]:
    """The chats that fill the block after the excerpts, in order: `newest` first
    whatever the order setting, then the rest with shown topics by last message,
    newest first — those under `first_docs` before the others. A topic holding an
    exchange the excerpts already quote (`quoted`) is left out; a chat left with no
    topics is dropped, except the newest, which keeps its title line."""
    def unquoted(chat: dict) -> dict:
        return chat | {"topics": [t for t in _shown_topics(chat)
                                  if quoted.isdisjoint(t.get("message_ids") or [])]}

    rest = [unquoted(c) for c in picked if newest is None or c["sid"] != newest["sid"]]
    rest = sorted((c for c in rest if c["topics"]), key=lambda c: c["last_at"], reverse=True)
    rest.sort(key=lambda c: c["document_id"] not in first_docs)  # stable: subtree first
    return ([unquoted(newest)] if newest else []) + rest


async def latest_answers(db, asked: list[str], sids: list[str]) -> dict[str, dict]:
    """`{user message id: its answer}` over the live messages of `sids`. Several
    replies under one message: the latest with text is the one that stands."""
    if not asked:
        return {}
    rows = await db.query(
        f"SELECT {MESSAGE_FIELDS} FROM messages WHERE parent_id IN $ids AND role = 'assistant' "
        "AND deleted_at IS NONE AND chat_id IN $sids ORDER BY created_at",
        {"ids": asked, "sids": sids},
    ) or []
    return {row["parent_id"]: row for row in rows if (row.get("content") or "").strip()}


async def _newest_chat(db, picked: list[dict], quoted: frozenset[str]) -> dict | None:
    """The persona's newest chat, with its unlabelled `tail` — its last TAIL_EXCHANGES
    exchanges, minus those in `quoted`; None = no other chat. A chat with neither a topic
    to show nor a live user message (they were deleted) has nothing to continue: the next
    newest is taken.

    The tail is added when the last user message is in no topic — the labeller has not
    reached it: a chat with no topics yet, or one continued after labelling — and always
    when the chat has no topic to show, or its entry would be a bare title.
    WHY no check of what was said (its length, a greeting): operator ruling — the recent
    chats fill the rest anyway, and a word count dropped a real short request."""
    for chat in sorted(picked, key=lambda c: c["last_at"], reverse=True):
        # INVARIANT(security): the tail reads only the sid persona_chats returned, live rows only.
        # Why: visible_sessions is the one wall between members and around deleted chats
        # (persona_chats), and a deleted message must not come back as a quote.
        last = await db.query(
            f"SELECT {MESSAGE_FIELDS} FROM messages WHERE chat_id = $sid AND role = 'user' "
            f"AND deleted_at IS NONE ORDER BY created_at DESC LIMIT {TAIL_EXCHANGES}",
            {"sid": chat["sid"]},
        ) or []
        topics = _shown_topics(chat)
        if not topics and not last:
            continue
        labelled = {mid for t in chat["topics"] for mid in t.get("message_ids") or []}
        if topics and (not last or last[0]["id"] in labelled):
            return chat | {"tail": []}
        last = [m for m in reversed(last) if m["id"] not in quoted]
        answers = await latest_answers(db, [m["id"] for m in last], [chat["sid"]])
        return chat | {"tail": [{"user": m, "answer": answers.get(m["id"])} for m in last]}
    return None


async def _persona_candidates(
    db, visible: dict[str, dict], user_id: str, project_id: str, persona_ids: set[str],
) -> list[dict]:
    """The visible sessions bound to one of `persona_ids` (by default the start
    persona; the owner may re-bind), with their toc and last message time — every
    read runs over `visible`'s ids only (INVARIANT in persona_chats)."""
    meta = await db.query(
        "SELECT meta::id(id) AS sid, origin_persona_id "
        "FROM $ids.map(|$x| type::record('chat_sessions', $x))",
        {"ids": sorted(visible)},
    ) or []
    mine = {m["sid"]: m for m in meta if m.get("origin_persona_id") in persona_ids}
    if not mine:
        return []
    tocs = await db.query(
        "SELECT chat_id, topics, labelled_ids, labelled_hashes FROM chat_tocs WHERE user_id = $uid "
        "AND project_id = $pid AND chat_id IN $ids",
        {"uid": user_id, "pid": project_id, "ids": sorted(mine)},
    ) or []
    toc = {t["chat_id"]: t for t in tocs}
    last_at = await last_message_at(db, sorted(mine))
    return [
        {"sid": sid, "root": visible[sid]["root"], "title": visible[sid]["title"],
         "document_id": visible[sid]["document_id"], "origin_persona_id": mine[sid]["origin_persona_id"],
         **{k: toc.get(sid, {}).get(k) or [] for k in ("topics", "labelled_ids", "labelled_hashes")},
         "created_at": visible[sid]["created_at"], "last_at": last_at.get(sid)}
        for sid in mine
    ]


async def visible_for_chat(
    db, session_id: str, session: dict, user_id: str, project_id: str,
) -> tuple[dict[str, dict], str | None]:
    """`visible_sessions` as seen FROM this chat — its own conversation
    excluded, the viewer being its root document — and that document id."""
    own = await conversation_session_ids(db, session_id, session)
    root = session.get("thread_id") or session_id
    viewer_doc = (await root_documents(db, {root})).get(root)
    visible = await visible_sessions(
        db, user_id, project_id, exclude=own, viewer_doc_id=viewer_doc)
    return visible, viewer_doc


async def persona_chats(
    db, *, session_id: str, session: dict, user_id: str, project_id: str, persona_ids: set[str],
) -> tuple[list[dict], str | None, int]:
    """The chats seen FROM this chat that are bound to one of `persona_ids`, one per
    thread — its newest branch (newest_branch_per_thread, the labeller's pick) —
    the viewer's document and how many chats were visible at all. Logs nothing:
    each caller logs its own exits."""
    # INVARIANT(security): the candidate set is exactly visible_sessions' output;
    # the queries below read only the session ids it returned.
    # Why: visible_sessions is the one wall between members and around deleted,
    # unindexed and hidden-subtree chats — a direct chat_tocs selection would
    # bypass it, and a synopsis restates the chat's text.
    visible, viewer_doc = await visible_for_chat(db, session_id, session, user_id, project_id)
    candidates = await _persona_candidates(db, visible, user_id, project_id, persona_ids) if visible else []
    last_at = {c["sid"]: c["last_at"] for c in candidates if c["last_at"]}
    return newest_branch_per_thread(candidates, last_at), viewer_doc, len(visible)


async def build_memory_block(
    db, *, session_id: str, session: dict, user_id: str, project_id: str,
    persona_id: str, budget: int, order: str, recall: "RecallResult",
    states: str = "", states_count: int = 0,
) -> tuple[str, dict]:
    """The persona's conversation-memory block for this chat and its record
    `{chats: [{sid, date}], quoted: [user message ids]}` — every chat the block
    carries, quoted or listed, once; and every exchange it quotes, so a later recall
    never repeats it.
    `states` (the «In effect now» section, `states_count` of them, for the log)
    opens it, `recall` (the excerpts close to the message, already cut to the budget
    by the caller) follows, fill_chats takes what is left.

    Chats come from `visible_sessions` minus this conversation, keep those that
    are BOUND to `persona_id` (by default the start persona; the owner may
    re-bind), one per thread — its newest branch (newest_branch_per_thread,
    the labeller's pick) — and only those with topics the block shows (no
    `smalltalk`-only chat), the newest chat excepted (_newest_chat).
    """
    # see INVARIANT in chat_memory.persona_chats
    picked, viewer_doc, visible = await persona_chats(
        db, session_id=session_id, session=session, user_id=user_id,
        project_id=project_id, persona_ids={persona_id})
    for chat in picked:
        chat["date"] = chat["last_at"].date().isoformat() if chat["last_at"] else ""
    similar = frozenset(recall.quoted)
    newest = await _newest_chat(db, picked, similar)
    first_docs = set(await subtree_doc_ids(viewer_doc, project_id)) \
        if order == "document" and viewer_doc and picked else set()
    chats = fill_chats(newest, picked, similar, first_docs)
    block, shown = render_block(chats, budget, states=states, similar=recall.block)
    tail = [e["user"]["id"] for e in (newest or {}).get("tail") or []]
    tokens, states_tokens = count_tokens_approx(block), count_tokens_approx(states)
    logger.info(
        "chat memory block chat=%s persona=%s visible=%d candidates=%d fill=%d/%d states=%d states_tokens=%d tokens=%d "
        "best=%s similar_tokens=%d fill_tokens=%d tail=%d reason=%s",
        session_id, persona_id, visible, len(picked), len(shown), len(chats), states_count, states_tokens, tokens,
        "-" if recall.best_score is None else f"{recall.best_score:.3f}", recall.tokens,
        max(tokens - states_tokens - recall.tokens, 0), bool(tail), recall.reason,
    )
    carried: dict[str, str] = {}
    for chat in [*recall.chats, *shown]:
        carried.setdefault(chat["sid"], chat["date"])
    return block, {"chats": [{"sid": sid, "date": day} for sid, day in carried.items()],
                   "quoted": [*recall.quoted, *tail]}
