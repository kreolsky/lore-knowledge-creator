"""conversation memory — the block's budget rule, its «In effect now» section, pure (no DB)."""

from datetime import datetime, timezone

from chat_memory import (
    HEADER,
    _regime_lines,
    fill_chats,
    render_block,
)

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
    # Excerpts that already spent the budget still leave the newest chat in, and only it;
    # a topic they quote is not listed again, its chat goes with it — unless it is the newest.
    picked = [c | {"last_at": datetime(2026, 11, 14 - n, tzinfo=timezone.utc), "document_id": f"d{n}"}
              for n, c in enumerate([_chat(0, 1), _chat(1, 1), _chat(2, 2), _chat(3, 1)])]
    fill = fill_chats(picked[0], picked, frozenset({"m00", "m10", "m20"}), {"d3"})
    assert [(c["sid"], len(c["topics"])) for c in fill] == [("c0", 0), ("c3", 1), ("c2", 1)], \
        "the newest stays first with chat_memory_order: document too"
    block, shown = render_block(fill, 100, regimes="REG", similar="SIM " * 400)
    assert block.startswith("REG\n\nSIM ") and [c["sid"] for c in shown] == ["c0"]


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
