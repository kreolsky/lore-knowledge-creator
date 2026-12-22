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



# The memory keys share the cascade above; they live on their own admin tab.
_section("memory", "Conversation memory")
# Ceilings. Why: a budget is author-typed text in a document any project editor
# can change, and the block rides the first turn of every chat — an unbounded
# number would flood the prompt. Clamped with a warning; a profile above one is refused.
CHAT_MEMORY_MAX_TOKENS = setting(
    "CHAT_MEMORY_MAX_TOKENS", int, default=16_000, min=1, max=32_000,
    label="Conversation memory cap, tokens",
    help="Ceiling on chat_memory_budget at every layer. A profile cannot save more; "
         "a persona or default asking for more gets this many tokens (a warning is logged).",
)
AGENT_DEFAULT_CHAT_MEMORY_BUDGET = setting(
    "AGENT_DEFAULT_CHAT_MEMORY_BUDGET", int, default=8_000, min=0, max=32_000,
    ceiling="CHAT_MEMORY_MAX_TOKENS",
    label="Conversation memory, tokens",
    help="Memory budget for every persona, Default included, unless a user's profile "
         "or the persona says otherwise. 0 = memory off. Clamped to the memory cap.",
)
AGENT_DEFAULT_CHAT_MEMORY_ORDER = setting(
    "AGENT_DEFAULT_CHAT_MEMORY_ORDER", str, default="recent", choices=("recent", "document"),
    label="Memory order",
    help="recent = newest chats first; document = chats under the current document first.",
)

_section("memory", "Auto-recall")
CHAT_RECALL_MAX_TOKENS = setting(
    "CHAT_RECALL_MAX_TOKENS", int, default=8_000, min=1, max=32_000,
    label="Auto-recall cap, tokens",
    help="Ceiling on chat_recall_budget at every layer, as for the memory cap.",
)
AGENT_DEFAULT_CHAT_RECALL_BUDGET = setting(
    "AGENT_DEFAULT_CHAT_RECALL_BUDGET", int, default=4_000, min=0, max=32_000,
    ceiling="CHAT_RECALL_MAX_TOKENS",
    label="Auto-recall, tokens",
    help="Auto-recall budget by default; works only while memory is on. 0 = off. "
         "Clamped to the auto-recall cap.",
)
# WHY no ceiling on the window: its cost is per-turn latency, already bounded
# by the 3 s recall attempt (chat_auto_recall.RECALL_TIMEOUT_S).
AGENT_DEFAULT_CHAT_RECALL_TURNS = setting(
    "AGENT_DEFAULT_CHAT_RECALL_TURNS", int, default=5, min=1, max=100_000,
    label="Auto-recall window, messages",
    help="Auto-recall is attempted on a chat's first N user messages. 5 = only the chat's "
         "start; a large number = every message.",
)
# Why a ceiling: every landing adds up to chat_recall_budget tokens to the chat's context.
CHAT_RECALL_MAX_LANDINGS = setting(
    "CHAT_RECALL_MAX_LANDINGS", int, default=10, min=1, max=100,
    label="Auto-recall cap, recalls per chat",
    help="Ceiling on chat_recall_max at every layer. The context grows by up to "
         "chat_recall_max × chat_recall_budget tokens per chat.",
)
AGENT_DEFAULT_CHAT_RECALL_MAX = setting(
    "AGENT_DEFAULT_CHAT_RECALL_MAX", int, default=1, min=1, max=100,
    ceiling="CHAT_RECALL_MAX_LANDINGS",
    label="Auto-recalls per chat",
    help="How many recalls may land in one chat (an empty attempt does not count). "
         "1 = once per chat. An exchange already quoted in the chat is never quoted again.",
)

_section("memory", "Auto-recall query")
AGENT_DEFAULT_CHAT_RECALL_QUERY = setting(
    "AGENT_DEFAULT_CHAT_RECALL_QUERY", str, default="message", choices=("message", "context", "model"),
    label="Auto-recall query",
    help="message = the user's message is searched as is; context = the message plus the "
         "previous user message; model = CHAT_RECALL_QUERY_MODEL rewrites the exchange into one "
         "query (or none for «спасибо»). Without that model, model mode warns and searches the message.",
)
CHAT_RECALL_QUERY_MODEL = setting(
    "CHAT_RECALL_QUERY_MODEL", str, default="",
    label="Auto-recall query model",
    help="Router model that writes the auto-recall query in `model` mode — a fast local "
         "model at its lowest reasoning (gray: local/orange/instant, 0.8–2.3 s). No fallback to the chat "
         "model: empty = model mode warns and searches the message as is. Runs inside the "
         "6 s model-mode recall bound (3 s in the other modes).",
)

_section("memory", "Topic labelling")
# WHY: memory on by default makes every chat with history eligible for topic
# labelling at once; the window bounds that backlog — an older chat is labelled
# again once it gets a new message, and its existing toc is still read.
CHAT_TOPICS_BACKFILL_DAYS = setting(
    "CHAT_TOPICS_BACKFILL_DAYS", int, default=14, min=1, max=3650,
    label="Topic labelling window, days",
    help="Chats whose last message is older than this are not labelled into topics.",
)
# WHY no per-user model gate when set (operator ruling 2026-12-21 — the labeller
# model is the admin's choice): every chat is labelled with it as a system consumer,
# byok chats included, on the instance key; empty = the model the chat ran on,
# CHAT_MODEL when unrecorded (chat_topics._labeller_model).
CHAT_TOPICS_MODEL = setting(
    "CHAT_TOPICS_MODEL", str, default="",
    label="Topic labelling model",
    help="Router model that labels chats into topics. Empty = the model each chat ran "
         "on (the default chat model when unrecorded); a user's own connection or a "
         "model the user lost is then not labelled. Set = every chat is labelled with "
         "it on the instance key.",
)
