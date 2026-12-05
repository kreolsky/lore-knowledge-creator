"""Chat topics — the labelling answer: window cut, parse, mark verification, window stitching, and a topic found by its address. Pure.

# WHY a module of its own: everything here is text in, dicts out — no DB, no
# model; chat_topics owns what is labelled and when.
"""
from __future__ import annotations

import json
import re

# The stored toc's shape: absent = 1 (title, synopsis), 2 adds kind, outcome, marks, 3 adds facts
# (with the synopsis of substance, the answer ends seen and smalltalk).
TOC_VERSION = 3
CHAT_TOPICS_WINDOW = 60
# A window's rendered size: the request stays near 20k tokens however long the turns are.
CHAT_TOPICS_WINDOW_CHARS = 60_000

# Closed lists of the prompt; anything else the model writes becomes the last word.
KINDS = ("feature", "bug", "idea", "decision", "question", "plan", "personal", "smalltalk", "other")
OUTCOMES = ("done", "open", "postponed", "rejected", "none")
# The outcomes that count as a topic the person left hanging: what «Left open» lists
# (chat_memory) and what close_topic may close — only together with the user's words
# behind them (is_open).
THREAD_OUTCOMES = ("open", "postponed")
MARKS_MAX, QUOTE_MAX, ATTITUDE_MAX, ABOUT_MAX = 3, 120, 40, 80
FACTS_MAX, FACT_MAX = 5, 200
# Two synopses joined longer than this keep the later one alone (how the topic ended; the
# earlier specifics live on in the facts).
SYNOPSIS_JOIN_MAX = 600


def render_exchange(n: int, ex: dict) -> str:
    """The bench's rendering of one numbered exchange."""
    return f"{n}. Пользователь: {ex['user']}\n   Ассистент: {ex['asst']}"


def next_window(rest: list[dict]) -> list[dict]:
    """The exchanges from the start of `rest` one call takes: up to
    CHAT_TOPICS_WINDOW and CHAT_TOPICS_WINDOW_CHARS, at least one."""
    window: list[dict] = []
    size = 0
    for n, ex in enumerate(rest[:CHAT_TOPICS_WINDOW]):
        size += len(render_exchange(n, ex)) + 1
        if window and size > CHAT_TOPICS_WINDOW_CHARS:
            break
        window.append(ex)
    return window


def window_count(exchanges: list[dict]) -> int:
    """How many calls labelling `exchanges` from scratch takes."""
    count = 0
    while exchanges:
        exchanges = exchanges[len(next_window(exchanges)):]
        count += 1
    return count


# ─── marks: the user's own words ─────────────────────────────────────────────


def own_words(text: str) -> str:
    """A user message without its quoted lines, whitespace and case folded.

    WHY quoted lines go: the clarify button puts the ASSISTANT's text into the
    user's message as `> …` lines."""
    return _fold("\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith(">")))


def _fold(text: str) -> str:
    return " ".join(text.split()).casefold()


def _clean_mark(raw: object) -> dict | None:
    """The mark with whitespace collapsed, or None when it breaks the shape.

    WHY dropped and never clipped: a shortened quote can mean the opposite."""
    if not isinstance(raw, dict):
        return None
    values = [raw.get(k) if raw.get(k) is not None else "" for k in ("about", "attitude", "quote")]
    if not all(isinstance(v, str) for v in values):
        return None
    about, attitude, quote = (" ".join(v.split()) for v in values)
    if not attitude or not quote or len(about) > ABOUT_MAX \
            or len(attitude) > ATTITUDE_MAX or len(quote) > QUOTE_MAX:
        return None
    return {"about": about, "attitude": attitude, "quote": quote}


def verified_marks(marks: list, message_ids: list[str], said: dict[str, str]) -> list[dict]:
    """The marks whose quote stands in a user message among `message_ids`
    (`said` = message id → own_words), in order."""
    # INVARIANT(security): a mark is kept only when its quote is a substring of what the USER
    # wrote in an exchange the topic covers.
    # Why: a wrong attitude produced a wrong answer about the person, and a quote that outlives
    # its message would keep text the user edited away; no instruction to the model is a wall.
    texts = [said[m] for m in message_ids if m in said]
    clean = [m for m in map(_clean_mark, marks) if m]
    return [m for m in clean if any(_stands_in(_fold(m["quote"]), t) for t in texts)]


# Words that turn what follows into its opposite when the quote starts right after them.
_NEGATIONS = {"не", "ни", "нет", "not", "never", "no", "don't", "dont", "doesn't", "didn't"}


def _stands_in(quote: str, text: str) -> bool:
    """True when `quote` occurs in `text` as whole words and not right after a negation.

    WHY: a substring alone lets the model quote «люблю Muse» out of «не люблю Muse» —
    the user's words with the opposite meaning."""
    start = text.find(quote)
    while start != -1:
        end = start + len(quote)
        cut_left = start > 0 and text[start - 1].isalnum() and quote[0].isalnum()
        cut_right = end < len(text) and text[end].isalnum() and quote[-1].isalnum()
        before = text[:start].split()
        negated = bool(before) and before[-1].strip(",.;:!?—-«»\"'()") in _NEGATIONS
        if not (cut_left or cut_right or negated):
            return True
        start = text.find(quote, start + 1)
    return False


def verified_outcome(raw: dict, message_ids: list[str], said: dict[str, str]) -> tuple[str, str | None]:
    """The item's outcome and, for an open or postponed one, the user's words that
    left it so — `(outcome, quote)`; an open/postponed outcome whose `outcome_quote`
    does not stand in the topic's user messages becomes `none`."""
    outcome = raw.get("outcome") if raw.get("outcome") in OUTCOMES else OUTCOMES[-1]
    if outcome not in THREAD_OUTCOMES:
        return outcome, None
    quote = raw.get("outcome_quote")
    quote = " ".join(quote.split()) if isinstance(quote, str) else ""
    # INVARIANT(persisted): a topic is open only on the user's own words, quoted from its exchanges.
    # Why: the labeller marked every chat that ended without a result `open` (prod: 6 of 48
    # topics, none of them left open by the user) — «Left open» listed finished chats.
    texts = [said[m] for m in message_ids if m in said]
    if quote and len(quote) <= QUOTE_MAX and any(_stands_in(_fold(quote), t) for t in texts):
        return outcome, quote
    return OUTCOMES[-1], None


def is_open(topic: dict) -> bool:
    """True for a topic «Left open» lists and close_topic may close: an open or
    postponed outcome backed by the user's words (`outcome_quote`, or `opened_by`
    for a topic the agent opened on them), not closed. A stored outcome without
    either — labelled before the quote rule — reads as not open."""
    return (topic.get("outcome") in THREAD_OUTCOMES and not topic.get("closed_at")
            and bool(topic.get("outcome_quote") or topic.get("opened_by")))


def _join_synopsis(earlier: str, later: str) -> str:
    """Equal (folded) ⇒ the earlier; else both, or the later alone when the two together
    exceed SYNOPSIS_JOIN_MAX — it carries how the topic ended, and the earlier
    specifics live on in the facts."""
    if not earlier or not later or _fold(earlier) == _fold(later):
        return earlier or later
    joined = f"{earlier} {later}"
    return later if len(joined) > SYNOPSIS_JOIN_MAX else joined


def _join(earlier: dict, later: dict) -> dict:
    """`earlier` continued by the equal-titled `later`: the synopsis of both, the later
    outcome unless `none`, the later kind only over `other` / `smalltalk`, exchanges
    united, facts united by folded text (a repeated fact keeps its first exchange; the newest
    FACTS_MAX), marks united by
    (about, quote) (the newest MARKS_MAX). A later outcome other than `none` reopens
    a closed topic: `closed_at` and `closed_in` go with the outcome they closed."""
    joined = {**earlier, "message_ids": list(dict.fromkeys(
        earlier["message_ids"] + later["message_ids"]))}
    joined["synopsis"] = _join_synopsis(earlier["synopsis"], later["synopsis"])
    if later["outcome"] != "none" or "outcome" not in earlier:
        joined["outcome"] = later["outcome"]
        # WHY the quote goes with its outcome: it is the evidence for THAT outcome.
        joined.pop("outcome_quote", None)
        if later.get("outcome_quote"):
            joined["outcome_quote"] = later["outcome_quote"]
    if later["outcome"] != "none":
        # WHY the close goes with the outcome it closed: the topic was continued and
        # the labeller's fresh verdict stands — the same ruling as an edit reopening it.
        joined.pop("closed_at", None)
        joined.pop("closed_in", None)
    if earlier.get("kind", "other") in ("other", "smalltalk"):
        joined["kind"] = later["kind"]
    known = {_fold(f["text"]) for f in earlier.get("facts") or []}
    added = [f for f in later.get("facts") or [] if _fold(f["text"]) not in known]
    facts = (list(earlier.get("facts") or []) + added)[-FACTS_MAX:]
    if facts:
        joined["facts"] = facts
    newer = {(m["about"], m["quote"]) for m in later["marks"]}
    marks = [m for m in earlier.get("marks") or [] if (m["about"], m["quote"]) not in newer]
    return {**joined, "marks": (marks + later["marks"])[-MARKS_MAX:]}


# ─── a topic by its address, and the closes a save must keep ─────────────────


def topic_at(topics: list[dict], first_id: str, titles: tuple[str | None, ...] = ()) -> dict | None:
    """The one topic among `topics` whose first exchange is `first_id`; when several
    share it (one exchange may open several topics), the one whose title is in
    `titles`; None when there is none or the titles do not settle it.

    WHY the id leads and the title only tells its sharers apart: the id is what
    «Left open» shows and the agent addresses a topic by, while a title is the
    model's to rewrite."""
    same = [t for t in topics if (t.get("message_ids") or [None])[0] == first_id]
    if len(same) > 1 and titles:
        same = [t for t in same if t.get("title") in titles]
    return same[0] if len(same) == 1 else None


def carry_closes(topics: list[dict], stored: list[dict]) -> list[dict]:
    """`topics` with the closes of `stored` carried onto the topics that replace
    them: `outcome`, `closed_at` and `closed_in` move onto a topic that has no
    close of its own, sits at the same first exchange and covers nothing beyond
    the closed topic's exchanges.

    WHY "covers nothing beyond": a topic that gained an exchange was CONTINUED,
    so its outcome is the labeller's fresh verdict — which is also what reopens
    a topic the user closed (see _join). A close the labeller never saw (it
    landed while its model call ran) and a plain re-creation of the same
    exchanges both match; a topic pruned for an edited exchange has no successor
    here and stays open by the same ruling."""
    out = []
    for topic in topics:
        ids = topic.get("message_ids") or []
        old = topic_at(stored, ids[0], (topic.get("title"),)) if ids else None
        if old and old.get("closed_at") and not topic.get("closed_at") \
                and set(ids) <= set(old.get("message_ids") or []):
            topic = {**topic, "outcome": old["outcome"], "closed_at": old["closed_at"],
                     "closed_in": old["closed_in"]}
        out.append(topic)
    return out


# ─── the model answer ────────────────────────────────────────────────────────


def _items(text: str) -> list[dict]:
    """The answer's titled items: <think> stripped, the first `[...]` read as JSON."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    match = re.search(r"\[.*\]", text, re.S)
    try:
        items = json.loads(match.group(0)) if match else []
    except json.JSONDecodeError:
        return []
    return [i for i in items if isinstance(i, dict)
            and isinstance(i.get("title"), str) and i["title"].strip()]


def _turn_ok(n: object) -> bool:
    """A turn number as the model should write it — a plain int (JSON `true` is not turn 1)."""
    return isinstance(n, int) and not isinstance(n, bool)


def _turn_owners(items: list[dict], size: int) -> list[list[int]]:
    """Per exchange of the window, the items covering it; turns outside the
    window dropped, an uncovered exchange inherits the previous one's items
    (the first: the next covered one's). All empty ⇒ nothing was covered."""
    owners: list[list[int]] = [[] for _ in range(size)]
    for k, item in enumerate(items):
        for n in item.get("turns") or []:
            if _turn_ok(n) and 0 <= n < size and k not in owners[n]:
                owners[n].append(k)
    first = next((o for o in owners if o), [])
    for n in range(size):
        if not owners[n]:
            owners[n] = owners[n - 1] if n else first
    return owners


def _clean_fact(raw: object, turns: dict[int, str]) -> dict | None:
    """The fact with whitespace collapsed and its exchange's message id, or None when it
    breaks the shape: `text` 1–FACT_MAX characters, `turn` one of THIS topic's exchanges
    (`turns` = its exchange numbers → message ids).

    WHY dropped and never clipped or re-pointed: a shortened fact can mean something
    else, and a fact pinned to an exchange its topic does not cover would open the
    wrong place. A fact's `message_id` is therefore always one of its topic's
    `message_ids` — what seed_toc and _trimmed rely on."""
    if not isinstance(raw, dict) or not isinstance(raw.get("text"), str):
        return None
    text = " ".join(raw["text"].split())
    n = raw.get("turn")
    if not text or len(text) > FACT_MAX or not _turn_ok(n) or n not in turns:
        return None
    return {"text": text, "message_id": turns[n]}


def parse_topics(text: str, window: list[dict]) -> tuple[list[dict], int, int, int, int]:
    """The answer's topics over `window` (exchanges with `id` and `said`) as
    `{title, synopsis, kind, outcome, marks, message_ids[, facts]}`, how many marks the
    model returned and how many are kept, the same for facts (`facts` = `[{text,
    message_id}]`, the key absent when none is kept — readers treat absent and `[]`
    alike). An equal title merges; no usable topic ⇒ [] (the caller logs a failure)."""
    items = _items(text)
    owners = _turn_owners(items, len(window))
    said = {e["id"]: e["said"] for e in window}
    topics: dict[str, dict] = {}
    returned = facts_returned = 0
    for k, item in enumerate(items):
        # the topic's exchanges: exchange number → message id, in window order
        own = {n: window[n]["id"] for n, o in enumerate(owners) if k in o}
        ids = list(own.values())
        raw = item.get("marks") if isinstance(item.get("marks"), list) else []
        raw_facts = item.get("facts") if isinstance(item.get("facts"), list) else []
        returned += len(raw)
        facts_returned += len(raw_facts)
        if not ids:
            continue
        facts = [f for f in (_clean_fact(r, own) for r in raw_facts) if f][:FACTS_MAX]
        outcome, outcome_quote = verified_outcome(item, ids, said)
        topic = {
            "title": item["title"].strip(), "synopsis": str(item.get("synopsis") or "").strip(),
            "kind": item.get("kind") if item.get("kind") in KINDS else KINDS[-1],
            "outcome": outcome, **({"outcome_quote": outcome_quote} if outcome_quote else {}),
            "marks": verified_marks(raw, ids, said)[:MARKS_MAX], "message_ids": ids,
            **({"facts": facts} if facts else {}),
        }
        same = topics.get(topic["title"])
        topics[topic["title"]] = _join(same, topic) if same else topic
    order = {e["id"]: n for n, e in enumerate(window)}
    for t in topics.values():
        t["message_ids"].sort(key=order.__getitem__)
    return (list(topics.values()), returned, sum(len(t["marks"]) for t in topics.values()),
            facts_returned, sum(len(t.get("facts") or []) for t in topics.values()))


def _trimmed(topic: dict, frozen: list[str], said: dict[str, str]) -> dict:
    """An earlier topic narrowed to its frozen exchanges.

    INVARIANT(security): its marks are re-verified over what is left.
    Why: a quote joined from an unfrozen exchange would outlive that exchange's
    edit — the topic no longer lists it (see the INVARIANT in verify_tocs).
    WHY its facts are cut with the exchanges: the unfrozen exchange is labelled
    again and would bring its fact back twice."""
    kept = {**topic, "message_ids": [m for m in topic["message_ids"] if m in frozen]}
    if kept.get("marks"):
        kept["marks"] = verified_marks(kept["marks"], kept["message_ids"], said)
    if kept.get("outcome_quote"):
        kept["outcome"], quote = verified_outcome(kept, kept["message_ids"], said)
        if quote is None:
            kept.pop("outcome_quote")
    if kept.get("facts"):
        facts = [f for f in kept["facts"] if f["message_id"] in frozen]
        if facts:
            kept["facts"] = facts
        else:
            kept.pop("facts")
    return kept


def merge_window(toc: dict, exchanges: list[dict], window: list[str],
                 found: list[dict], freeze: bool) -> dict:
    """The toc after labelling `window`: earlier topics keep only their frozen
    exchanges, a found topic whose title equals an earlier one joins it, and a
    freezing window adds its exchanges to frozen_ids. `exchanges` = every
    exchange of the chat in order (`id`, `said`)."""
    order = [e["id"] for e in exchanges]
    said = {e["id"]: e["said"] for e in exchanges}
    frozen = set(toc["frozen_ids"]) | (set(window) if freeze else set())
    kept = [_trimmed(t, toc["frozen_ids"], said) for t in toc["topics"]]
    by_title = {t["title"]: t for t in kept if t["message_ids"]}
    for t in found:
        same = by_title.get(t["title"])
        by_title[t["title"]] = _join(same, t) if same else dict(t)
    labelled = frozen | set(window)
    pos = {m: k for k, m in enumerate(order)}
    topics = sorted(by_title.values(), key=lambda t: min(pos.get(m, 0) for m in t["message_ids"]))
    for t in topics:
        t["message_ids"] = sorted(t["message_ids"], key=lambda m: pos.get(m, 0))
        t["frozen"] = all(m in frozen for m in t["message_ids"])
    return {**toc, "topics": topics,
            "frozen_ids": [m for m in order if m in frozen],
            "labelled_ids": [m for m in order if m in labelled]}
