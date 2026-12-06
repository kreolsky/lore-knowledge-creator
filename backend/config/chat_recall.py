"""Chats: the chat-recall page limit and the context-length nudge."""
from settings_registry import SettingValueError, _section, setting

# ─── Chats ────────────────────────────────────────────────────────────────────
# The agent's chat-recall tools over the user's own other chats.
_section("search", "Chats")
CHAT_LIST_TOPICS_LIMIT = setting(
    "CHAT_LIST_TOPICS_LIMIT", int, default=25, min=1, max=100,
    label="Chats per page with topics",
    help="Max chats per page when topics are attached; long tables of "
         "contents can make a page shorter — the rest comes with the next "
         "page. Applies from the next call.",
)

# ─── Context-length nudge ────────────────────────────────────────────────────
# ARCH: the backend carries two numbers and derives no threshold. The client
# computes them per model window (t_i = p_i/100·W, kept only when t_i >= floor)
# and shows the new-chat banner at each — the live window exists only in the turn's
# context_usage stream; the backend persists `used` alone and the relay derives
# nothing. The banner reacts to the percentages alone; the floor only drops a
# percentage stop that lands under it, so a small window is not nudged at a
# uselessly small size — it never lifts a stop up to the floor.
# WHY a str key, not a list: the registry's row form is one JSON scalar per key
# and its admin input is a text field — `parse_nudge_percents` is the single
# rule for the shape, run on every PUT and at boot, and the same function is
# the parser the /chat/models body reads.


def parse_nudge_percents(value: str) -> list[int]:
    """CONTEXT_NUDGE_PERCENTS → its integers; SettingValueError on any other shape.

    Doubles as the setting's `validate` (coerce discards the return) and as the
    parser the /chat/models body reads — one source for the rule: 1 to 3
    strictly ascending integers in 1..95, comma-separated."""
    try:
        nums = [int(part) for part in str(value).split(",")]
    except ValueError:
        raise SettingValueError(
            f"CONTEXT_NUDGE_PERCENTS: {value!r} is not comma-separated integers (e.g. 20,25,30)",
        ) from None
    if not 1 <= len(nums) <= 3:
        raise SettingValueError(f"CONTEXT_NUDGE_PERCENTS: 1 to 3 values, got {len(nums)}")
    if any(not 1 <= n <= 95 for n in nums):
        raise SettingValueError(f"CONTEXT_NUDGE_PERCENTS: each value in 1..95, got {value!r}")
    if any(a >= b for a, b in zip(nums, nums[1:])):
        raise SettingValueError(f"CONTEXT_NUDGE_PERCENTS: strictly ascending, got {value!r}")
    return nums


CONTEXT_NUDGE_FLOOR_TOKENS = setting(
    "CONTEXT_NUDGE_FLOOR_TOKENS", int, default=150000, min=0,
    label="Context nudge floor, tokens",
    help="Percentage stops that land below this many tokens are dropped, "
         "not moved: the suggestion fires only at the percentages. With floor "
         "150000 and 20,25,30: a 1M window nudges at 200k/250k/300k, a 512k "
         "one once at ~157k (30%), a window under 500k never. Applies from "
         "the next chat-panel open.",
)
CONTEXT_NUDGE_PERCENTS = setting(
    "CONTEXT_NUDGE_PERCENTS", str, default="20,25,30", validate=parse_nudge_percents,
    label="Context nudge thresholds, % of window",
    help="Comma-separated, 1 to 3 strictly ascending integers in 1..95: the "
         "share of the model's context window at which the new-chat suggestion "
         "appears — at most one banner per value per chat, and after the last "
         "it never comes back. Applies from the next chat-panel open.",
)
