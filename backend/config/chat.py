"""Chat constants: image budget, timeouts and the edit-proposal cap (no admin section)."""
# Session TITLES are minted by the harness titler; CHAT_TITLE_MODEL above only
# names its model, served to the harness per turn (the turn payload).
# ARCH: Total budget for ALL chat image attachments in one turn, in PRESSED
# bytes — the output of /api/chat/images/normalize (never the raw source file:
# a screenshot's source can exceed this while its pressed copy fits). The
# frontend enforces this sum at send time; main.py derives the request-body
# JSON cap from it. Single source of truth — exposed to clients via
# GET /chat/models (max_attachment_mb).
CHAT_MAX_IMAGE_SIZE_MB = 5

# ─── Chat constants ────────────────────────────────────────────────────────────

CHAT_LLM_TIMEOUT_S = 300  # LLM streaming timeout (seconds)
CHAT_MODELS_TIMEOUT_S = 10  # HTTP timeout for the /models gateway probe
# Per-model capability numbers (context window, output cap, vision) are NOT
# configured here — the DRIVER resolves them off the gateway /v1/models
# (plugin caps.ts — plan collapse-the-editor-harness-layer step 4). The named
# fallbacks are the composition's own: defaultContextWindow 128000 (the
# plugin's ROUTE_DEFAULT_CONTEXT_WINDOW in harness-driver/plugin/src/index.ts)
# and dsh's default maxTokens when a gateway entry omits the ceiling. The
# frontend gauge fallback (CHAT_CONTEXT_WINDOW_FALLBACK in misc-slice.ts) is
# the client's own constant for models the picker map leaves bare.
# TTL for the cached gateway /v1/models fetch behind GET /models (the picker
# snapshot; the turn-time gates do not read it).
# A bare constant, not a setting.
CHAT_MODELS_CACHE_TTL_S = 60.0
CHAT_ERROR_TRUNCATE_CHARS = 200  # Max chars to show from error messages
MAX_PROPOSAL_NEW_TEXT_CHARS = (
    100_000  # Hard cap for agent edit_document new_string (aliased to AGENT_EDIT_MAX_CHARS)
)
