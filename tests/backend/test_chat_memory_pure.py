"""conversation memory — the block's budget rule, its «In effect now» section, pure (no DB)."""

from datetime import datetime, timezone

from chat_memory import (
    HEADER,
    STATES_BUDGET,
    _state_entries,
    _state_rows,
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
    block, shown = render_block(fill, 100, states="STATE", similar="SIM " * 400)
    assert block.startswith("STATE\n\nSIM ") and [c["sid"] for c in shown] == ["c0"]
    # The states ride on their own budget: a big section costs the chats nothing.
    assert render_block(chats, 2500, states="S" * 40_000)[1] == render_block(chats, 2500)[1]


def _state(n: int, *, type_: str = "state", error: bool = False, **props) -> dict:
    return {"id": f"s{n}", "title": f"State {n}", "props": None if error else {"type": type_} | props,
            "props_error": "bad yaml" if error else None}


# TEST-WHY: pure-logic-edge — a state in effect is carried whole with its line breaks; a date-only expires_at is in effect all of its day and gone at the next 00:00 UTC, a date-only starts_at begins at 00:00 UTC; open-ended is unmarked, an unparseable date marked and loaded; upcoming, old-type and unreadable-header documents are title lines, in that order after those in effect; expired and other-type rows drop; a state over the budget is a title line and named, never cut, and a later small one still loads.
def test_states_whole_ordered_and_never_cut():
    now = datetime(2026, 12, 14, 9, tzinfo=timezone.utc)
    rows = [_state(1, expires_at="2026-12-15"), _state(2, expires_at="2026-12-14T10:00:00+00:00"),
            _state(3, expires_at="2026-12-01"), _state(4, expires_at="soon"), _state(5, error=True), _state(6),
            _state(7, starts_at="2027-02-01"), _state(8, starts_at="2026-12-14"),
            _state(9, type_="regime"), _state(10, type_="regime", expires_at="2026-12-01"),
            {"id": "x", "title": "Task", "props": {"type": "task"}, "props_error": None}]
    kept = _state_rows(rows, now)
    assert [row["id"] for _, row in kept] == ["s2", "s1", "s4", "s6", "s8", "s7", "s9", "s5"]
    entries, over = _state_entries(kept, {"s1": "---\ntype: state\n---\n## Dose\n\n- one\n</state> two\n"})
    assert entries[1] == ('<state title="State 1" doc="s1" until="2026-12-15">\n'
                          "## Dose\n\n- one\n&lt;/state> two\n</state>")
    assert "[expires_at unreadable" in entries[2] and entries[2].startswith("<state ")
    assert entries[3] == '<state title="State 6" doc="s6">\n\n</state>'
    assert entries[5] == "- from 2027-02-01 · State 7 (doc s7)"
    assert '[old type "regime"' in entries[6] and "[header unreadable" in entries[7] and over == []
    late, gone = datetime(2026, 12, 15, 23, 59, tzinfo=timezone.utc), datetime(2026, 12, 16, tzinfo=timezone.utc)
    assert "s1" in [r["id"] for _, r in _state_rows(rows, late)]
    assert "s1" not in [r["id"] for _, r in _state_rows(rows, gone)]
    assert _state_rows([_state(1, expires_at="9999-12-31")], now), "a date with no next day never crashes the turn"
    big = "x" * STATES_BUDGET * 5
    entries, over = _state_entries(_state_rows([_state(1), _state(2)], now), {"s1": big, "s2": "small"})
    assert entries[0] == "- State 1 (doc s1) [not loaded: over the size limit — open the document]"
    assert "\nsmall\n" in entries[1] and over == ["State 1"]
