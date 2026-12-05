"""Conversation memory — the block of a persona's chats with this user, built until the chat has received memory.

Order: by last message, newest first; a persona with `chat_memory_order: document`
puts the chats under the current document's subtree first.

The block OPENS with «Left open» (`chat_threads`, off by default): the newest topics
the person left open on their own words (`is_open`: the labeller's quoted ones and
the ones the agent opened with `open_topic`), each one pointer line with its date —
what stood THEN, so the persona picks up the thread without being reminded. How
many is the persona's; the lines cost the same budget as the chats below them. The
threads shown are recorded on the chat (`memory.threads`) — what the chat's memory
row shows and `list_open_topics` serves by default; the block being built once, a
close (`close_topic`, routes/tool_api/chat_recall.py) shows from the NEXT chat on.

Before both comes «In effect now» (`regimes_under`): the `type: regime` documents
under the persona's regimes folder whose `expires_at` has not passed — current
truth, taken when the chat starts; it costs the budget like the threads.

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

from chat_sessions.conversation import (
    conversation_session_ids,
    last_message_at,
    newest_branch_per_thread,
)
from chat_sessions.recall_search import root_documents, visible_sessions

from config import count_tokens_approx
from db import get_db
from doc_properties import FRONTMATTER_RE, visible_header_docs
from jobs.tasks.chat_topics_answer import is_open
from scope import subtree_doc_ids

logger = logging.getLogger(__name__)

HEADER = (
    "# Recent conversations with this user\n"
    "A table of contents of the user's earlier chats with you: each line names what a stretch "
    "of a chat was ABOUT, not what the user said, felt or decided there.\n"
    "Before you state, assume or save anything about the user from a line here, open its "
    "original with `search_my_chats` (message_id=…) or `read_my_chat` and rely on the messages. "
    "Without opening it, mention it only as a past topic (\"we talked about …\").\n"
    "One exception: what a line carries after `·` — `about: attitude («quote»)` — is the user's "
    "own words, quoted from that chat; rely on it as said THEN, for exactly what it names. "
    "Without such a mark, assume no like or dislike.\n"
    "The list is cut to a budget and omits older and not-yet-labelled chats — when the user "
    "refers to a conversation not listed here, find it with `search_my_chats` or `list_my_chats`."
)

# The «Left open» section: the window it draws from and its header; what counts as
# a thread left hanging is `is_open` (jobs/tasks/chat_topics_answer.py).
# WHY the window counts back from now (operator ruling): a chat the person has not
# returned to in that time is not needed.
# WHY the header sends the agent to the NEWER chats and a search rather than to the
# original: the original says the item is open — only a later chat can show it
# settled; and `read_my_chat` pages by turn (`from_turn`), only `search_my_chats`
# jumps to a message.
THREADS_WINDOW_DAYS = 30
THREADS_HEADER = (
    "# Left open\n"
    "What the user left open or put off in recent chats with you — as it stood THEN. "
    "A later chat may have settled it: before you treat one as still open, check the newer "
    "chats below and `search_my_chats` for its subject; the original (`search_my_chats`, "
    "message_id=…) shows only what stood then. To bring one up, ask where it stands. "
    "When the user says plainly that one of these is settled or no longer relevant, "
    "close it with `close_topic` (`done` / `rejected`). If you only suspect it is "
    "settled, ask them."
)

# The «In effect now» section: how many regimes get an excerpt of their body,
# how many lines the section holds at most, and the excerpt's length.
# WHY title-only lines past REGIME_MAX rather than a cut: soonest-first puts short
# reminders ahead of a long course, so a hard cap would drop exactly the
# long-running regime; a title line keeps every regime in view at a bounded price.
REGIME_MAX = 10
REGIME_TITLE_MAX = 30
REGIME_BODY_CHARS = 300


def _regimes_header(under: str) -> str:
    return (
        "# In effect now\n"
        "Standing circumstances the user recorded, each until its end date — true NOW, unlike "
        "the chats below. Take them into account without being asked. When the user says one "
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
    return "\n".join([_regimes_header(folder), *lines]), min(total, REGIME_TITLE_MAX)


def _shown_topics(chat: dict) -> list[dict]:
    """The chat's topics the block carries: `smalltalk` (a greeting, chatter with no
    subject) is the chat's map for the human, not memory."""
    return [t for t in chat["topics"] if t.get("kind") != "smalltalk"]


def _topic_line(topic: dict) -> str:
    """`- [kind] title — synopsis · about: attitude («quote») (from message …)`,
    empty parts and `other` left out. Facts are not rendered: they cost the
    block 17 → 10 chats per budget on the memory bench; the tools serve them.
    WHY no outcome: «Left open» is the block's one statement of what is open — an
    `open` tag here listed topics the section had left out, and the agent read
    them back as open."""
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
    return "\n".join(lines)


def _chat_threads(chat: dict) -> list[dict]:
    """The chat's open topics, later first: its labelled ones, then the ones the
    agent opened in it (`opened_topics`) at a first message no labelled topic of
    the chat starts at. `smalltalk` never counts (see _shown_topics)."""
    labelled = [t for t in reversed(_shown_topics(chat)) if is_open(t)]
    starts = {(t.get("message_ids") or [None])[0] for t in chat["topics"]}
    opened = [{**o, "message_ids": [o["message_id"]]}
              for o in reversed(chat.get("opened_topics") or [])
              if o.get("message_id") and o["message_id"] not in starts and is_open(o)]
    return labelled + opened


def open_threads(chats: list[dict], limit: int | None,
                  now: datetime | None = None) -> list[tuple[dict, dict]]:
    """The chats' open topics (`is_open`) — `(chat, topic)` pairs, the chat's
    `last_at` newest first and a chat's later topics first, only from chats whose
    last message is within THREADS_WINDOW_DAYS of `now`, the first `limit`
    (0 = none). `limit=None` lifts both the limit and the window."""
    if limit == 0 or not chats:
        return []
    since = None if limit is None else (now or datetime.now(timezone.utc)) - timedelta(days=THREADS_WINDOW_DAYS)
    ordered = sorted((c for c in chats if c["last_at"]), key=lambda c: c["last_at"], reverse=True)
    threads = [
        (chat, topic)
        for chat in ordered
        if since is None or chat["last_at"] >= since
        for topic in _chat_threads(chat)
    ]
    return threads if limit is None else threads[:limit]


def _threads_text(threads: list[tuple[dict, dict]]) -> str:
    """The «Left open» section over `open_threads`' pairs: one pointer line per thread —
    the chat's date, the outcome, the title, the chat and the message it was
    raised in; "" when there is none. Title only, no synopsis: the line is a
    pointer (~25 tokens), and the chat's own entry carries the synopsis when
    the chat fits the budget."""
    if not threads:
        return ""
    lines = [THREADS_HEADER]
    for chat, topic in threads:
        first = (topic.get("message_ids") or [""])[0]
        # WHY `·` is replaced: as in _topic_line — the title is the model's words,
        # and HEADER tells the agent to trust what follows that mark.
        lines.append(f"- {chat['last_at'].date().isoformat()} · [{topic['outcome']}] "
                     f"{topic['title'].replace('·', '-')} (chat {chat['sid']}, from message {first})")
    return "\n".join(lines)


def render_block(
    chats: list[dict], budget: int, *, threads: str = "", regimes: str = "",
) -> tuple[str, list[dict]]:
    """The block for `chats` (already ordered) and the chats it includes: each
    chat WHOLE, in order, stopping right after the chat that brings the block
    to `budget` tokens. `regimes` («In effect now», regimes_text) opens the block
    and is counted first; with no chats the block is that section alone (""
    without it). `threads` is the «Left open» section (_threads_text): it goes
    after the header and is counted before the first chat, so regimes and
    threads cost chats, never tokens on top.

    WHY whole chats and a budget that is overshot: operator ruling — nothing
    is skipped, or a piece falls out of the thread of the conversation; the
    first chat always goes in whole, and the HEADER tells the agent to search
    for what did not fit.
    """
    if not chats:
        return regimes, []
    parts = [regimes, HEADER] if regimes else [HEADER]
    shown: list[dict] = []
    used = count_tokens_approx("\n\n".join(parts))
    if threads:
        parts.append(threads)
        used += count_tokens_approx("\n\n" + threads)
    for chat in chats:
        text = _chat_text(chat)
        parts.append(text)
        shown.append(chat)
        used += count_tokens_approx("\n\n" + text)
        if used >= budget:
            break
    return "\n\n".join(parts), shown


def _memory_record(shown: list[dict], left_open: list[tuple[dict, dict]]) -> dict:
    """The chat's memory record `{chats, threads}`: `chats` — the budgeted chats, then
    the threads' chats that did not fit the budget (the «Persona memory» row lists
    every chat the agent received a line from); `threads` — the «Left open» topics
    it received, `{sid, message_id, title}` as their lines addressed them.

    WHY the threads are recorded: they are what the chat's memory row shows and
    what `list_open_topics` serves by default — the address is the first message,
    the title only tells apart the topics that share one. A topic with no first
    message is not recorded: nothing can address it."""
    record = {c["sid"]: {"sid": c["sid"], "date": c["date"]} for c in shown}
    for chat, _ in left_open:
        record.setdefault(chat["sid"], {"sid": chat["sid"], "date": chat["date"]})
    threads = [{"sid": chat["sid"], "message_id": topic["message_ids"][0],
                "title": topic["title"]}
               for chat, topic in left_open if topic.get("message_ids")]
    return {"chats": list(record.values()), "threads": threads}


async def _persona_candidates(
    db, visible: dict[str, dict], user_id: str, project_id: str, persona_id: str,
) -> list[dict]:
    """The visible sessions bound to `persona_id` (by default the start persona;
    the owner may re-bind), with their topics and last message time — every
    read runs over `visible`'s ids only (INVARIANT in persona_chats)."""
    meta = await db.query(
        "SELECT meta::id(id) AS sid, origin_persona_id, opened_topics "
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
         "opened_topics": mine[sid].get("opened_topics") or [],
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
    persona_id: str, budget: int, order: str, threads: int, regimes: str = "", regimes_count: int = 0,
) -> tuple[str, dict]:
    """The persona's conversation-memory block for this chat and its record
    `{chats: [{sid, date}], threads: [{sid, message_id, title}]}` — both lists
    empty when nothing was shown (see _memory_record for what each holds).
    `regimes` (the «In effect now» section, `regimes_count` lines, for the log)
    opens it, and is the whole block when no chat is shown.

    Chats come from `visible_sessions` minus this conversation, keep those that
    are BOUND to `persona_id` (by default the start persona; the owner may
    re-bind), one per thread — its newest branch (newest_branch_per_thread,
    the labeller's pick) — and only those with topics the block shows (no
    `smalltalk`-only chat), by last message newest first; `order="document"`
    puts the ones under the current document's subtree first. `threads` is how
    many left-open topics open the block (0 = none).
    """
    # see INVARIANT in chat_memory.persona_chats
    picked, viewer_doc, visible = await persona_chats(
        db, session_id=session_id, session=session, user_id=user_id,
        project_id=project_id, persona_id=persona_id)
    if not visible:
        logger.info("chat memory block chat=%s persona=%s: no other visible chats regimes=%d",
                    session_id, persona_id, regimes_count)
        return regimes, {"chats": [], "threads": []}
    if not picked:
        logger.info("chat memory block chat=%s persona=%s: visible=%d, none bound to this persona regimes=%d",
                    session_id, persona_id, visible, regimes_count)
        return regimes, {"chats": [], "threads": []}
    for chat in picked:
        chat["date"] = chat["last_at"].date().isoformat() if chat["last_at"] else ""
    # WHY threads over `picked`, not `chats`: a chat whose only open topic the agent
    # opened (`opened_topics`) may have no toc yet.
    left_open = open_threads(picked, threads)
    chats = sorted((c for c in picked if _shown_topics(c)), key=lambda c: c["last_at"], reverse=True)
    if order == "document" and viewer_doc:
        subtree = set(await subtree_doc_ids(viewer_doc, project_id))
        chats.sort(key=lambda c: c["document_id"] not in subtree)  # stable: subtree first
    block, shown = render_block(chats, budget, threads=_threads_text(left_open), regimes=regimes)
    logger.info(
        "chat memory block chat=%s persona=%s candidates=%d labelled=%d threads=%d regimes=%d tokens=%d",
        session_id, persona_id, len(picked), len(chats), len(left_open), regimes_count,
        count_tokens_approx(block),
    )
    return block, _memory_record(shown, left_open)
