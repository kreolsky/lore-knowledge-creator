"""AI API base (URL, key, models) and the STT overrides, concurrency included."""
from settings_registry import _section, setting

# ─── AI API (base for STT + Chat, OpenAI-compatible) ────────────────────────
# ARCH: Single AI_API_URL/KEY base — STT and Chat share the same server.
# STT_ env vars override the base for per-service flexibility.

_section("models", "AI API")
AI_API_URL = setting(
    "AI_API_URL", str, default="",
    label="AI API base URL",
    help="The one OpenAI-compatible base URL STT and Chat both default to "
         "(ends in /v1). The agent picks each model's wire protocol from this "
         "router's /v1/models `api` field: anthropic-messages models run over "
         "the native Messages API on the same URL and key, every other model "
         "over chat completions. Protocol and per-model compat are router "
         "config, not a setting here.",
)
AI_API_KEY = setting(
    "AI_API_KEY", "secret", default="",
    label="AI API base key",
    help="The shared key of the AI API base.",
)
CHAT_MODEL = setting(
    "CHAT_MODEL", str, default="",
    label="Default chat model",
    help="The model a new session pins when nothing else selects one. Any "
         "model the router serves works in chat, including anthropic-messages "
         "ones. It is also the fallback for the prompt refinement model and "
         "for extractor nodes without their own model, and those call chat "
         "completions directly — if this is an anthropic-messages model, set "
         "the prompt refinement model and every extractor model explicitly, "
         "or they fail with the router's wrong_api error.",
)
CHAT_TITLE_MODEL = setting(
    "CHAT_TITLE_MODEL", str, fallback=("CHAT_MODEL",),
    label="Session title model",
    help="The model the agent names chat sessions with; empty = the default "
         "chat model. A reasoning model works but thinks on every title, so "
         "a fast non-reasoning one names sessions sooner. Either wire "
         "protocol works (the title rides the model's own route). Applies "
         "from the next message.",
)

# The STT overrides keep their own admin sub-block (STT section) under this
# header: the operator reads the base pair, then the transcription overrides.
_section("models", "STT")
STT_API_URL = setting(
    "STT_API_URL", str, fallback=("AI_API_URL",),
    label="STT API URL",
    help="Transcription endpoint; empty = fall back to the AI API base URL.",
)
STT_API_KEY = setting(
    "STT_API_KEY", "secret", fallback=("AI_API_KEY",),
    label="STT API key",
    help="Transcription key; empty = fall back to the AI API base key.",
)
STT_MODEL = setting(
    "STT_MODEL", str, default="whisper-1",
    label="STT model",
    help="Model name sent to the transcription endpoint (whisper-1 format).",
)

# Shown with the rest of STT in the models tab, where an operator looks for it.
_section("models", "STT")
STT_CONCURRENCY = setting(
    "STT_CONCURRENCY", int, default=2, min=1, effect="restart",
    label="STT concurrency",
    help="In-flight transcription jobs (transcription worker max_jobs). Set in "
         ".env — the worker pool is sized at boot.",
)
