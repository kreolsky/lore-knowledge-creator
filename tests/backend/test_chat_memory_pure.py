"""conversation memory — the block's budget rule, its «Left open» and «In effect now» sections, pure (no DB)."""

from datetime import datetime, timedelta, timezone

from chat_memory import (
    HEADER,
    THREADS_HEADER,
    THREADS_WINDOW_DAYS,
    _regime_lines,
    _threads_text,
    open_threads,
    render_block,
)
from routes.chat.completions_harness import _memory_needs_build

from config import count_tokens_approx


def _chat(n: int, topics: int) -> dict:
    return {"sid": f"c{n}", "title": f"Chat {n}", "date": "2026-11-14",
            "topics": [{"title": f"T{n}.{i}", "synopsis": "s" * 120, "message_ids": [f"m{n}{i}"]}
                       for i in range(topics)]}


# TEST-WHY: pure-logic-edge — chats go in whole and in order until the one that crosses the budget (included), the first chat always fits however big, no title-only line is ever emitted, and the shown list (the chat's memory record) is exactly the chats in the text.
def test_whole_chats_until_the_one_crossing_the_budget():
    chats = [_chat(0, 40)] + [_chat(n, 1) for n in range(1, 60)]
    block, shown = render_block(chats, 2500)
    entries = block.split("\n\n")
    assert entries[0] == HEADER
    entries = entries[1:]
    assert all("\n- " in e for e in entries)  # every chat with its topic lines
    assert [e.split("(chat ")[1].split(")")[0] for e in entries] == [f"c{n}" for n in range(len(entries))]
    assert [c["sid"] for c in shown] == [f"c{n}" for n in range(len(entries))]
    assert entries[0].count("\n- ") == 40
    assert len(entries) < len(chats)
    cost = [count_tokens_approx("\n\n" + e) for e in entries]
    head = count_tokens_approx(HEADER)
    assert head + sum(cost[:-1]) < 2500 <= head + sum(cost)  # stops right after the crossing chat
    assert render_block([_chat(0, 40)] + chats[1:], 10)[0].count("(chat ") == 1
    assert render_block([], 8000) == ("", [])


NEWEST = datetime(2026, 11, 21, tzinfo=timezone.utc)


def _thread_chat(n: int, days_ago: int, *topics: tuple) -> dict:
    """A chat whose last message is `days_ago` before NEWEST; each topic is (title, kind, outcome[, quote])."""
    last_at = NEWEST - timedelta(days=days_ago)
    return {"sid": f"c{n}", "title": f"Chat {n}", "last_at": last_at,
            "topics": [{"title": t[0], "kind": t[1], "outcome": t[2], "synopsis": "s" * 120,
                        "message_ids": [f"m{n}{i}"], **({"outcome_quote": t[3]} if len(t) > 3 else {})}
                       for i, t in enumerate(topics)]}


# TEST-WHY: pure-logic-edge — «Left open» keeps only open/postponed topics backed by the user's words (outcome_quote), drops an unquoted `open`, smalltalk, done and rejected ones and chats past the window counted from NOW, orders by chat date then later topic first, respects the limit and 0, and `limit=None` lifts limit and window; render_block charges the section to the budget, so threads cost chats.
def test_threads_section_keeps_open_within_the_window_and_the_limit():
    q = "вернёмся к этому"
    newest = _thread_chat(0, 0, ("Свежее решено", "decision", "done"), ("Просто кончилось", "bug", "open"))
    chats = [
        newest,
        _thread_chat(1, 2, ("Ранняя отложена", "plan", "postponed", q),
                     ("Поздняя открыта · с точкой", "bug", "open", q), ("Привет", "smalltalk", "open", q)),
        _thread_chat(2, 4, ("Тоже открыта", "feature", "open", q), ("Отклонено", "idea", "rejected", q)),
        _thread_chat(3, THREADS_WINDOW_DAYS, ("На границе окна", "plan", "open", q)),
        _thread_chat(4, THREADS_WINDOW_DAYS + 1, ("За окном", "bug", "open", q)),
    ]

    def text_of(cs, limit):
        return _threads_text(open_threads(cs, limit, now=NEWEST))

    text = text_of(list(reversed(chats)), 5)  # the caller's order is not trusted
    assert text.startswith(THREADS_HEADER + "\n")
    head = len(THREADS_HEADER.split("\n"))  # the title line and its paragraph
    lines = text.split("\n")[head:]
    assert lines == [  # the chat's date, then its LATER topic first
        "- 2026-11-19 · [open] Поздняя открыта - с точкой (chat c1, from message m11)",
        "- 2026-11-19 · [postponed] Ранняя отложена (chat c1, from message m10)",
        "- 2026-11-17 · [open] Тоже открыта (chat c2, from message m20)",
        "- 2026-10-22 · [open] На границе окна (chat c3, from message m30)",
    ]
    assert text_of(chats, 2).split("\n")[head:] == lines[:2]
    assert text_of(chats, 0) == ""
    assert text_of([], 5) == ""
    assert [t["title"] for _, t in open_threads(chats, None)][-1] == "За окном", "all = no window"
    assert text_of(chats, 5) != _threads_text(open_threads(chats, 5, now=NEWEST + timedelta(days=3))), \
        "the window moves with today, not with the newest chat"
    settled = [newest, _thread_chat(1, 1, ("Всё сделано", "plan", "done"), ("Привет", "smalltalk", "open", q))]
    assert text_of(settled, 5) == "", "nothing left open — no section at all"

    for chat in chats:
        chat["date"] = chat["last_at"].date().isoformat()
    plain = render_block(chats, 10 ** 6)[0].split("\n\n")
    budget = sum(count_tokens_approx("\n\n" + e) for e in plain[:3])  # the first two chats fit
    assert [c["sid"] for c in render_block(chats, budget)[1]] == ["c0", "c1"]
    block, shown = render_block(chats, budget, threads=text)
    entries = block.split("\n\n")
    assert entries[0] == HEADER and entries[1] == text and entries[2].startswith("2026-11-21 · Chat 0")
    assert [c["sid"] for c in shown] == ["c0"], "the section is charged before the first chat — it costs chats"
    assert render_block([], budget, threads=text) == ("", []), "no chats, no block — threads come from chats"


def _regime(n: int, expires=None, error: bool = False) -> dict:
    props = {"type": "regime"} | ({"expires_at": expires} if expires is not None else {})
    return {"id": f"r{n}", "title": f"Regime {n}", "props": None if error else props,
            "props_error": "bad yaml" if error else None}


# TEST-WHY: pure-logic-edge — the first 10 regimes get an excerpt, then title-only lines up to 30; a date-only expires_at is in effect all of its day and gone at the next 00:00 UTC; expired and non-regime rows drop; soonest end first across date and datetime values; invalid expires_at marked after the valid ones, unreadable headers marked and last.
def test_regime_lines_window_order_and_caps():
    rows = [_regime(1, "2026-12-15"), _regime(2, "2026-12-14T10:00:00+00:00"), _regime(3, "2026-12-01"),
            _regime(4, "soon"), _regime(5, error=True), _regime(6),
            {"id": "x", "title": "Task", "props": {"type": "task"}, "props_error": None}]
    now = datetime(2026, 12, 14, 9, tzinfo=timezone.utc)
    lines = _regime_lines(rows, {"r1": "---\ntype: regime\n---\nTake   pill\n daily"}, now)
    assert [ln.split("(doc ")[1].split(")")[0] for ln in lines] == ["r2", "r1", "r4", "r6", "r5"]
    assert lines[1] == "- until 2026-12-15 · Regime 1 (doc r1): Take pill daily"
    assert "[no valid expires_at" in lines[2] and "[header unreadable" in lines[4]
    late = datetime(2026, 12, 15, 23, 59, tzinfo=timezone.utc)
    assert any("(doc r1)" in ln for ln in _regime_lines(rows, {}, late))
    gone = datetime(2026, 12, 16, tzinfo=timezone.utc)
    assert not any("(doc r1)" in ln for ln in _regime_lines(rows, {}, gone))
    # The first 10 get an excerpt, the rest title-only lines, capped at 30 lines.
    rows = [_regime(i, f"2027-01-{i % 28 + 1:02d}") for i in range(35)]
    lines = _regime_lines(rows, {f"r{i}": "body" for i in range(35)}, datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert len(lines) == 30
    assert all(ln.endswith(": body") for ln in lines[:10])
    assert not any(ln.endswith(": body") for ln in lines[10:])


# TEST-WHY: pure-logic-edge — with no chats the block is the regimes section alone, with chats it opens the block before HEADER; a regimes-only record is final, one with neither rebuilds.
def test_render_block_with_regimes():
    assert render_block([], 1000, regimes="# In effect now\n- x") == ("# In effect now\n- x", [])
    block, shown = render_block([_chat(1, 1)], 1000, regimes="# In effect now\n- x")
    assert block.startswith("# In effect now") and block.index(HEADER) > 0 and len(shown) == 1
    # A record that carried only regimes is final (the plugin never replaces it); one with neither rebuilds.
    assert not _memory_needs_build({"chats": [], "regimes": 2, "error": None})
    assert _memory_needs_build({"chats": [], "regimes": 0, "error": None})
    assert _memory_needs_build({"chats": [], "error": None})
