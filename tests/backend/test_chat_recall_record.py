"""The chat row's recall record across landings: what a legacy record reads as,
what a persona switch keeps, what a turn excludes, what a branch inherits."""

from types import SimpleNamespace

from chat_auto_recall import recall_landings
from routes.chat.branches import _inherited_recall
from routes.chat.completions_harness import (
    _recall_after_switch,
    _recall_exclude,
    _recall_record,
    _recall_tokens_left,
)


# TEST-WHY: pure-logic-edge — the landings arithmetic the plugin's node rule mirrors: a legacy record is one landing, a seen-only record none, a switch drops only the newest landing, `seen` is excluded only while the tool trace is kept, and a branch keeps exactly the landings its copied log holds.
def test_landings_switch_exclude_and_branch():
    assert recall_landings({"message_id": "u1", "persona_id": "P", "chats": []}) == [{"message_id": "u1", "quoted": []}]
    assert recall_landings({"seen": ["s1"]}) == [] and recall_landings(None) == []

    stored = {"message_id": "u8", "persona_id": "P", "chats": [{"sid": "c8"}], "seen": ["s1"],
              "landings": [{"message_id": "u2", "quoted": ["x2"]}, {"message_id": "u8", "quoted": ["x8"]}]}
    assert _recall_exclude(stored, {"quoted": ["q1"]}, True) == {"x2", "x8", "s1", "q1"}, \
        "what the start block quotes is never recalled again"
    assert _recall_exclude(stored, None, False) == {"x2", "x8"}, "without the tool trace a read left the model view"

    result = SimpleNamespace(quoted=("x9",), chats=[{"sid": "c9"}], tokens=300)
    same = _recall_record(stored, "u9", "P", result)
    assert [ln["message_id"] for ln in same["landings"]] == ["u2", "u8", "u9"] and same["message_id"] == "u9"
    # The landings share one budget; one recorded without `tokens` counts as 0.
    persona = SimpleNamespace(chat_recall_budget=1000)
    assert _recall_tokens_left("s", persona, "P", same) == 700
    assert _recall_tokens_left("s", SimpleNamespace(chat_recall_budget=300), "P", same) == 0
    assert _recall_after_switch(stored, "P", "u9") is None, "no switch, no write"
    view = _recall_after_switch(stored, "Q", "u9")
    switched = _recall_record(view, "u9", "Q", result)
    assert [ln["message_id"] for ln in switched["landings"]] == ["u2", "u9"] and "off_at" not in switched, \
        "a switch replaces only the newest node; the older one stays in view"

    # Branch after message 5 of a chat with landings at 2 and 8: only 2 is in the copied log.
    copies = {"u2": "b2", "u5": "b5"}
    branch = _inherited_recall(stored, lambda mid: mid in copies, copies)
    assert branch["landings"] == [{"message_id": "b2", "quoted": ["x2"]}]
    assert (branch["message_id"], branch["chats"], branch["seen"]) == ("b2", [], ["s1"])
    assert _inherited_recall(stored, lambda mid: False, copies) is None


# TEST-WHY: pure-logic-edge — found by the gray drive 2026-12-19: a switch away to a recall-off persona and back kept the replaced landing counted and excluded.
def test_switch_away_and_back_drops_the_newest_landing_once():
    stored = {"message_id": "u8", "persona_id": "P", "chats": [{"sid": "c8"}],
              "landings": [{"message_id": "u2", "quoted": ["x2"]}, {"message_id": "u8", "quoted": ["x8"]}]}
    away = _recall_after_switch(stored, "Q", "u9")
    assert [ln["message_id"] for ln in away["landings"]] == ["u2"] and away["off_at"] == "u9"
    assert away["message_id"] == "u2" and away["chats"] == []
    assert _recall_exclude(away, None, True) == {"x2"}, "the replaced exchange may be quoted again"
    back = _recall_after_switch(away, "P", "u10")
    assert [ln["message_id"] for ln in back["landings"]] == ["u2"], \
        "the newest node was the off note — the switch back replaces it, no landing"
    landed = _recall_record(back, "u10", "P", SimpleNamespace(quoted=("x5",), chats=[], tokens=300))
    assert [ln["message_id"] for ln in landed["landings"]] == ["u2", "u10"] and "off_at" not in landed
