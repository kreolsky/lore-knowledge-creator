"""Web search: provider for the harness-served web_search tool."""
from settings_registry import _section, setting

# ─── Web search: provider for the harness-served web_search tool ─────────────
# ARCH: Lore owns these values, the harness owns search. The resolved provider
# and its ONE credential ride EVERY turn payload (driver.client), and the
# harness applies them with dsh's own calls at the turn's start — an admin
# change reaches the next message, no restart. There is NO off state: the
# web_search tool is always offered, and a provider with an empty key/URL
# fails every search with an explicit error naming the provider and this
# panel. To stop searching, clear the key/URL.
_section("search", "Web search")
# WHY default deepseek and no "off": an unpinned provider makes dsh pick any
# usable one — DeepSeek with a key resolver is always usable, so "off" spelled
# as an unpinned provider is a silent fallback, never an off switch; the
# operator's rule is that clearing the key is the off switch, and a fresh
# install's empty DeepSeek key fails loudly instead.
WEB_SEARCH_PROVIDER = setting(
    "WEB_SEARCH_PROVIDER", str, default="deepseek",
    choices=("deepseek", "brave", "tavily", "searxng", "perplexity", "router"),
    label="Search provider",
    help="The one provider behind the agent's web_search tool; it is always "
         "offered — a provider with an empty key/URL fails every search "
         "with an explicit error instead of falling back (to stop searching, "
         "clear the key/URL below). DeepSeek search is a paid model call per "
         "query. Limits (60s timeout, 8 results, 4 queries per call) are "
         "fixed in the harness config. Applies from the next message.",
)
DEEPSEEK_API_KEY = setting(
    "DEEPSEEK_API_KEY", "secret", default="",
    visible_if=("WEB_SEARCH_PROVIDER", "deepseek"),
    label="DeepSeek API key",
    help="Used when the provider is deepseek. Reset falls back to .env. "
         "Applies from the next message.",
)
BRAVE_API_KEY = setting(
    "BRAVE_API_KEY", "secret", default="",
    visible_if=("WEB_SEARCH_PROVIDER", "brave"),
    label="Brave Search API key",
    help="Used when the provider is brave. Applies from the next message.",
)
TAVILY_API_KEY = setting(
    "TAVILY_API_KEY", "secret", default="",
    visible_if=("WEB_SEARCH_PROVIDER", "tavily"),
    label="Tavily API key",
    help="Used when the provider is tavily. Applies from the next message.",
)
SEARXNG_URL = setting(
    "SEARXNG_URL", str, default="",
    visible_if=("WEB_SEARCH_PROVIDER", "searxng"),
    label="SearXNG URL",
    help="Base URL of a SearXNG instance with the JSON format enabled; used "
         "when the provider is searxng. Applies from the next message.",
)
PERPLEXITY_API_KEY = setting(
    "PERPLEXITY_API_KEY", "secret", default="",
    visible_if=("WEB_SEARCH_PROVIDER", "perplexity"),
    label="Perplexity API key",
    help="Used when the provider is perplexity (the raw Search API, no Sonar "
         "model). Applies from the next message.",
)
# WHY an admin choice and not the agent's: dsh's web_search tool has no mode
# argument, and fast is 5x cheaper per request than web.
PERPLEXITY_SEARCH_TYPE = setting(
    "PERPLEXITY_SEARCH_TYPE", str, default="fast",
    choices=("fast", "web"),
    visible_if=("WEB_SEARCH_PROVIDER", "perplexity"),
    label="Perplexity search mode",
    help="fast: lower latency and cost ($1 per 1k requests) — right for agent "
         "lookups. web: the full search ($5 per 1k) for hard or ambiguous "
         "questions. Applies from the next message.",
)
# WHY the model is the router's credential: the router already holds the
# upstream key and the egress (a per-provider proxy where the install needs
# one), so searching through it needs no second key in Lore — only which of
# its models runs the search.
WEB_SEARCH_MODEL = setting(
    "WEB_SEARCH_MODEL", str, fallback=("CHAT_MODEL",),
    visible_if=("WEB_SEARCH_PROVIDER", "router"),
    label="Web search model",
    help="Used when the provider is router: a model key of the AI API router "
         "(the AI API base URL and key above) that speaks the Anthropic "
         "Messages API and whose upstream runs native web search — Claude via "
         "api.anthropic.com (web search must be enabled for the organization "
         "in Console) or DeepSeek's Anthropic endpoint. Each search is one "
         "model call plus the upstream's per-search fee. Empty = the default "
         "chat model. Applies from the next message.",
)
