"""Agent defaults: the admin layer of the agent settings cascade."""
from settings_registry import _section, setting

# ─── Agent defaults ──────────────────────────────────────────────────────────
# The admin layer of the agent settings cascade (see ARCH in persona_settings.py):
# each key's default for every persona, Default included, and for numbers the
# ceiling no profile or persona goes above. Each key's name, type and validity
# live in persona_settings.AGENT_KEYS (`admin` / `ceiling` name the settings
# below); the min/max/choices here state the same validity for the admin form.
# WHY not imported from there: persona_settings sits in the doc_properties
# import closure, which reaches config — an import here closes a cycle.
_section("agent", "Agent defaults")


# Ceilings. Why: a budget is author-typed text in a document any project editor
# can change, and the block rides the first turn of every chat — an unbounded
# number would flood the prompt. Clamped with a warning; a profile above one is refused.
CHAT_MEMORY_MAX_TOKENS = setting(
    "CHAT_MEMORY_MAX_TOKENS", int, default=16_000, min=1, max=32_000,
    label="Conversation memory cap, tokens",
    help="Ceiling on chat_memory_budget at every layer. A profile cannot save more; "
         "a persona or default asking for more gets this many tokens (a warning is logged).",
)
CHAT_RECALL_MAX_TOKENS = setting(
    "CHAT_RECALL_MAX_TOKENS", int, default=8_000, min=1, max=32_000,
    label="Auto-recall cap, tokens",
    help="Ceiling on chat_recall_budget at every layer, as for the memory cap.",
)
AGENT_DEFAULT_CHAT_MEMORY_BUDGET = setting(
    "AGENT_DEFAULT_CHAT_MEMORY_BUDGET", int, default=8_000, min=0, max=32_000,
    ceiling="CHAT_MEMORY_MAX_TOKENS",
    label="Conversation memory, tokens",
    help="Memory budget for every persona, Default included, unless a user's profile "
         "or the persona says otherwise. 0 = memory off. Clamped to the memory cap.",
)
AGENT_DEFAULT_CHAT_RECALL_BUDGET = setting(
    "AGENT_DEFAULT_CHAT_RECALL_BUDGET", int, default=4_000, min=0, max=32_000,
    ceiling="CHAT_RECALL_MAX_TOKENS",
    label="Auto-recall, tokens",
    help="Auto-recall budget by default; works only while memory is on. 0 = off. "
         "Clamped to the auto-recall cap.",
)
AGENT_DEFAULT_CHAT_MEMORY_ORDER = setting(
    "AGENT_DEFAULT_CHAT_MEMORY_ORDER", str, default="recent", choices=("recent", "document"),
    label="Memory order",
    help="recent = newest chats first; document = chats under the current document first.",
)
AGENT_DEFAULT_KEEP_TOOL_TRACE = setting(
    "AGENT_DEFAULT_KEEP_TOOL_TRACE", bool, default=True,
    label="Keep the tool trace",
    help="Off = a finished turn's tool results leave the model view; the calls and the loaded skills stay.",
)
AGENT_DEFAULT_PRELOAD_DEFAULTS = setting(
    "AGENT_DEFAULT_PRELOAD_DEFAULTS", bool, default=True,
    label="Preload the default skills",
    help="Off = the main-* skills stay visible but are loaded only when a request needs them.",
)
# WHY: memory on by default makes every chat with history eligible for topic
# labelling at once; the window bounds that backlog — an older chat is labelled
# again once it gets a new message, and its existing toc is still read.
CHAT_TOPICS_BACKFILL_DAYS = setting(
    "CHAT_TOPICS_BACKFILL_DAYS", int, default=14, min=1, max=3650,
    label="Topic labelling window, days",
    help="Chats whose last message is older than this are not labelled into topics.",
)
