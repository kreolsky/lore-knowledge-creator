"""Conversation memory — the block of a persona's chats with this user, built until the chat has received memory.

The block OPENS with «In effect now» (`regimes_under`): the `type: regime` documents
under the persona's regimes folder whose `expires_at` has not passed — current
truth, taken when the chat starts. Then the earlier exchanges close to the message
that starts the chat (chat_auto_recall, run by the turn path and passed in ready), then
the chats' topics while the budget lasts: the newest chat, then the rest by last
message, newest first; a persona with `chat_memory_order: document` puts the chats
under the current document's subtree before the others. One budget holds all three.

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
from datetime import date, datetime, timedelta, timezone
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

# The «In effect now» section: how many regimes get an excerpt of their body,
# how many lines the section holds at most, and the excerpt's length.
# WHY title-only lines past REGIME_MAX rather than a cut: soonest-first puts short
# reminders ahead of a long course, so a hard cap would drop exactly the
# long-running regime; a title line keeps every regime in view at a bounded price.
REGIME_MAX = 10
REGIME_TITLE_MAX = 30
REGIME_BODY_CHARS = 300


def _regimes_header(under: str, now: datetime) -> str:
    # WHY "as of" the chat start: regimes are read once when the chat starts, so in a
    # chat continued for days one may have ended since — the model must see the date.
    return (
        "# In effect now\n"
        f"Standing circumstances the user recorded, each until its end date — as of "
        f"{now.strftime('%Y-%m-%d')} (when this chat started), unlike the chats below; if the "
        "chat has gone on since, one may have ended. Take them into account without being asked. When the user says one "
        "ended or changed, offer to update its document, or create a new `type: regime` document "
        f"with `expires_at` under (doc {under}). A line shows only the start of its document: "
        "before you rely on a specific — a dose, a limit, a date inside — open the document "
        "(doc id given)."
    )


def _regime_end(value) -> datetime | None:
    """The moment a regime stops: a datetime is its own end (naive = UTC); a
    date-only value ends at the NEXT day's 00:00 UTC — through that date
    inclusive. None = missing or unparseable.
    WHY not datetime.fromisoformat for a date: it reads `2026-12-15` as that
    day's midnight, which ends the regime a day early."""
    if not isinstance(value, str):
        return None
    try:
        if len(value) == 10:
            day = date.fromisoformat(value)
            return datetime(day.year, day.month, day.day, tzinfo=timezone.utc) + timedelta(days=1)
        end = datetime.fromisoformat(value)
    except ValueError:
        return None
    return end if end.tzinfo else end.replace(tzinfo=timezone.utc)


def _regime_rows(rows: list[dict], now: datetime) -> list[tuple[int, datetime | None, dict]]:
    """The rows the section shows, ordered: `(rank, end, row)` — in-effect regimes
    soonest end first (rank 0), then those without a valid `expires_at` (1), then
    unreadable headers (2). Expired and non-regime rows are dropped."""
    kept = []
    for row in rows:
        if row.get("props_error"):
            kept.append((2, None, row))
            continue
        props = row.get("props") or {}
        if props.get("type") != "regime":
            continue
        end = _regime_end(props.get("expires_at"))
        if end is None:
            kept.append((1, None, row))
        elif now < end:
            kept.append((0, end, row))
    far = datetime.max.replace(tzinfo=timezone.utc)
    return sorted(kept, key=lambda k: (k[0], k[1] or far))


def _excerpt(content: str | None) -> str:
    body = FRONTMATTER_RE.sub("", content or "", count=1)
    return " ".join(body.split())[:REGIME_BODY_CHARS]


def _regime_lines(rows: list[dict], contents: dict[str, str], now: datetime) -> list[str]:
    """The section's lines for `rows` (visible header docs) at `now`, `contents`
    keyed by id: an excerpt for the first REGIME_MAX, title-only past them up to
    REGIME_TITLE_MAX, then an overflow line. Never silently drops a regime that
    may be in effect."""
    kept = _regime_rows(rows, now)
    lines = []
    for i, (rank, _, row) in enumerate(kept[:REGIME_TITLE_MAX]):
        # WHY `·` is replaced: as in _topic_line — the mark separates trusted parts.
        title = (row.get("title") or "Untitled").replace("·", "-")
        until = {0: lambda: f"until {(row.get('props') or {}).get('expires_at')}",
                 1: lambda: "[no valid expires_at — ask the user when it ends]",
                 2: lambda: "[header unreadable — fix it]"}[rank]()
        line = f"- {until} · {title} (doc {row['id']})"
        if i < REGIME_MAX and rank != 2:
            excerpt = _excerpt(contents.get(row["id"])).replace("·", "-")
            line += f": {excerpt}" if excerpt else ""
        lines.append(line)
    return lines


async def regimes_text(user: dict, project_id: str, folder: str, now: datetime) -> tuple[str, int]:
    """The «In effect now» section for the persona's regimes folder `folder` (a
    Lore link or bare id) and how many regime lines it holds; ("", 0) = none.
    Read as `user` through visible_header_docs — the visibility every property
    consumer uses; PIN-locked pages are absent. `folder` is already resolved to a
    document id (task_convention.doc_ref_id); raises HTTPException for a missing /
    unreadable folder."""
    rows = await visible_header_docs(project_id=project_id, user=user, scope_root=None, under=folder)
    rows = [r for r in rows if r.get("id") != folder]
    kept = [row for _, _, row in _regime_rows(rows, now)[:REGIME_MAX]]
    contents: dict[str, str] = {}
    if kept:
        db = await get_db()
        found = await db.query(
            "SELECT meta::id(id) AS id, content FROM $ids.map(|$x| type::record('documents', $x))",
            {"ids": [r["id"] for r in kept]},
        ) or []
        contents = {f["id"]: f.get("content") or "" for f in found}
    lines = _regime_lines(rows, contents, now)
    if not lines:
        return "", 0
    total = len(_regime_rows(rows, now))
    if total > REGIME_TITLE_MAX:
        lines.append(f"…and {total - REGIME_TITLE_MAX} more under (doc {folder})")
    return "\n".join([_regimes_header(folder, now), *lines]), min(total, REGIME_TITLE_MAX)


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
    chats: list[dict], budget: int, *, regimes: str = "", similar: str = "",
) -> tuple[str, list[dict]]:
    """The block for `chats` (already ordered) and the chats it lists: each
    chat WHOLE, in order, stopping right after the chat that brings the block
    to `budget` tokens. `regimes` («In effect now», regimes_text) opens the block,
    `similar` (the excerpts, chat_auto_recall.render_recall) follows, and both are
    counted first; with no chats the block is those two alone ("" without them).
    They cost chats, never tokens on top.

    WHY whole chats and a budget that is overshot: operator ruling — nothing
    is skipped, or a piece falls out of the thread of the conversation; the
    HEADER tells the agent to search for what did not fit.
    """
    opening = [part for part in (regimes, similar) if part]
    if not chats:
        return "\n\n".join(opening), []
    parts = [*opening, HEADER]
    shown: list[dict] = []
    used = count_tokens_approx("\n\n".join(parts))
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
    db, visible: dict[str, dict], user_id: str, project_id: str, persona_id: str,
) -> list[dict]:
    """The visible sessions bound to `persona_id` (by default the start persona;
    the owner may re-bind), with their topics and last message time — every
    read runs over `visible`'s ids only (INVARIANT in persona_chats)."""
    meta = await db.query(
        "SELECT meta::id(id) AS sid, origin_persona_id "
        "FROM $ids.map(|$x| type::record('chat_sessions', $x))",
        {"ids": sorted(visible)},
    ) or []
    mine = {m["sid"]: m for m in meta if m.get("origin_persona_id") == persona_id}
    if not mine:
        return []
    tocs = await db.query(
        "SELECT chat_id, topics FROM chat_tocs WHERE user_id = $uid "
        "AND project_id = $pid AND chat_id IN $ids",
        {"uid": user_id, "pid": project_id, "ids": sorted(mine)},
    ) or []
    topics = {t["chat_id"]: t.get("topics") or [] for t in tocs}
    last_at = await last_message_at(db, sorted(mine))
    return [
        {"sid": sid, "root": visible[sid]["root"], "title": visible[sid]["title"],
         "document_id": visible[sid]["document_id"], "topics": topics.get(sid, []),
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
    db, *, session_id: str, session: dict, user_id: str, project_id: str, persona_id: str,
) -> tuple[list[dict], str | None, int]:
    """The chats seen FROM this chat that are bound to `persona_id`, one per
    thread — its newest branch (newest_branch_per_thread, the labeller's pick) —
    the viewer's document and how many chats were visible at all. Logs nothing:
    each caller logs its own exits."""
    # INVARIANT(security): the candidate set is exactly visible_sessions' output;
    # the queries below read only the session ids it returned.
    # Why: visible_sessions is the one wall between members and around deleted,
    # unindexed and hidden-subtree chats — a direct chat_tocs selection would
    # bypass it, and a synopsis restates the chat's text.
    visible, viewer_doc = await visible_for_chat(db, session_id, session, user_id, project_id)
    candidates = await _persona_candidates(db, visible, user_id, project_id, persona_id) if visible else []
    last_at = {c["sid"]: c["last_at"] for c in candidates if c["last_at"]}
    return newest_branch_per_thread(candidates, last_at), viewer_doc, len(visible)


async def build_memory_block(
    db, *, session_id: str, session: dict, user_id: str, project_id: str,
    persona_id: str, budget: int, order: str, recall: "RecallResult",
    regimes: str = "", regimes_count: int = 0,
) -> tuple[str, dict]:
    """The persona's conversation-memory block for this chat and its record
    `{chats: [{sid, date}], quoted: [user message ids]}` — every chat the block
    carries, quoted or listed, once; and every exchange it quotes, so a later recall
    never repeats it.
    `regimes` (the «In effect now» section, `regimes_count` lines, for the log)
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
        project_id=project_id, persona_id=persona_id)
    for chat in picked:
        chat["date"] = chat["last_at"].date().isoformat() if chat["last_at"] else ""
    similar = frozenset(recall.quoted)
    newest = await _newest_chat(db, picked, similar)
    first_docs = set(await subtree_doc_ids(viewer_doc, project_id)) \
        if order == "document" and viewer_doc and picked else set()
    chats = fill_chats(newest, picked, similar, first_docs)
    block, shown = render_block(chats, budget, regimes=regimes, similar=recall.block)
    tail = [e["user"]["id"] for e in (newest or {}).get("tail") or []]
    tokens = count_tokens_approx(block)
    logger.info(
        "chat memory block chat=%s persona=%s visible=%d candidates=%d fill=%d/%d regimes=%d tokens=%d "
        "best=%s similar_tokens=%d fill_tokens=%d tail=%d reason=%s",
        session_id, persona_id, visible, len(picked), len(shown), len(chats), regimes_count, tokens,
        "-" if recall.best_score is None else f"{recall.best_score:.3f}", recall.tokens,
        max(tokens - count_tokens_approx(regimes) - recall.tokens, 0), bool(tail), recall.reason,
    )
    carried: dict[str, str] = {}
    for chat in [*recall.chats, *shown]:
        carried.setdefault(chat["sid"], chat["date"])
    return block, {"chats": [{"sid": sid, "date": day} for sid, day in carried.items()],
                   "quoted": [*recall.quoted, *tail]}
