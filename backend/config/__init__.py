"""Lore backend configuration.

Boot-time contract: every admin-facing value is declared ONCE, via `setting(...)` —
the call reads the env (unset OR empty counts as unset), parses/validates, registers
the admin-settings spec and returns the boot value (env, else a `fallback` base
declared above it, else `default`; `required` fails boot). Live changes ride the
admin settings API, not a re-import. Raw `os.environ.get` reads are the NAMED
exceptions — infra wiring, boot-only dials, test seams, the instance secret — each
carrying its WHY at its declaration site.
"""
# SYSTEM: config — environment configuration, prompts, and agent configs
#
# ARCH: every env-backed constant in this package is declared ONCE via setting(...) —
# the call reads the env, registers the admin-settings spec and returns the
# value for the assignment. settings_registry holds the machinery; this package
# is the sole declaration site (order matters: the root's import order is the
# declaration order, and a `fallback` fold reads a base declared above it).

# One file per domain; the root re-exports every public name, so no importer of the
# single module this package replaces changes — `from config import X` and call-time
# `config.X` reads alike (tests patch the root's namespace, which the re-exports bind).
from settings_registry import (
    ConfigError as ConfigError,  # re-export: `from config import ConfigError` callers stay valid
)
from settings_registry import (
    _require_env as _require_env,  # re-export (test seam: tests/backend/test_unit_db.py)
)

# isort: off
# WHY not alphabetical: this import order IS the registry declaration order — the
# fold order of every `fallback` link and the listing order of the admin page
# (settings_registry ARCH) — reproducing the single module top to bottom.
from .storage import (
    STORAGE_PATH,
    MAX_AUDIO_SIZE_MB,
    MAX_IMAGE_SIZE_MB,
    MAX_MARKDOWN_SIZE_MB,
    MAX_DOCX_SIZE_MB,
    MAX_PDF_SIZE_MB,
    MAX_ARCHIVE_SIZE_MB,
    PAGE_LOCK_GRACE_S,
    AUDIO_MIMES,
    IMAGE_MIMES,
)
from .infra import (
    APP_VERSION,
    SCHEMA_FINGERPRINT_FATAL,
    ALGORITHM,
    COOKIE_MAX_AGE,
    SECRET_KEY,
    CONVERTER_URL,
    EXPORT_CONVERTER_TIMEOUT_S,
    REDIS_URL,
    SURREAL_URL,
    SURREAL_USER,
    SURREAL_NS,
    SURREAL_DB,
    SURREAL_PASS_FILE,
    SURREAL_ROOT_PASS_FILE,
    SURREAL_DB_DIR,
    OUTBOUND_ALLOW_CIDRS,
)
from .mcp import (
    MCP_RUN_EXTRACTOR,
    MCP_DOWNLOAD_TOKEN_TTL_S,
    MCP_UPLOAD_TOKEN_TTL_S,
    MEM_RUN_KEY_TTL_S,
)
from .ai import (
    AI_API_URL,
    AI_API_KEY,
    CHAT_MODEL,
    CHAT_TITLE_MODEL,
    STT_API_URL,
    STT_API_KEY,
    STT_MODEL,
    STT_CONCURRENCY,
)
from .chat import (
    CHAT_MAX_IMAGE_SIZE_MB,
    CHAT_LLM_TIMEOUT_S,
    CHAT_MODELS_TIMEOUT_S,
    CHAT_MODELS_CACHE_TTL_S,
    CHAT_ERROR_TRUNCATE_CHARS,
    MAX_PROPOSAL_NEW_TEXT_CHARS,
)
from .backups import (
    BACKUP_MIN_CONTENT,
    BACKUP_DANGEROUS_RATIO,
    BACKUP_DANGEROUS_ABSOLUTE,
    HANDOFF_MIN_CONTENT,
    BACKUP_DIFF_CAP,
    THIN_RECENT_HOURS,
    THIN_DAILY_KEEP_DAYS,
    THIN_WEEKLY_KEEP_WEEKS,
    THIN_CRON_HOUR,
)
from .collab import (
    BACKPLANE_PUBLISH_TIMEOUT_S,
    BATCH_INTERVAL,
    FLUSH_INTERVAL_SEC,
    FLUSH_SNAPSHOT_MIN_INTERVAL_SEC,
)
from .model_images import MODEL_IMAGE_SAFE_MIMES, MODEL_IMAGE_MAX_PIXELS, MODEL_IMAGE_JPEG_QUALITY
from .agent_prompt import AGENT_BOOTSTRAP_PROMPT, AGENT_BASE_PERSONA_PROMPT
from .agent_defaults import (
    CHAT_MEMORY_MAX_TOKENS,
    CHAT_RECALL_MAX_TOKENS,
    AGENT_DEFAULT_CHAT_MEMORY_BUDGET,
    AGENT_DEFAULT_CHAT_RECALL_BUDGET,
    AGENT_DEFAULT_CHAT_MEMORY_ORDER,
    AGENT_DEFAULT_CHAT_RECALL_TURNS,
    AGENT_DEFAULT_CHAT_RECALL_QUERY,
    CHAT_RECALL_QUERY_MODEL,
    AGENT_DEFAULT_KEEP_TOOL_TRACE,
    AGENT_DEFAULT_PRELOAD_DEFAULTS,
    CHAT_TOPICS_BACKFILL_DAYS,
    CHAT_TOPICS_MODEL,
)
from .agent_line import (
    AGENT_FULL_REWRITE_FRACTION,
    AGENT_EDIT_MAX_CHARS,
    AGENT_READ_SLICE_CHARS,
    AGENT_READ_MAX_CHARS,
    AGENT_TABLE_MAX_ROWS,
    AGENT_TABLE_MAX_CELL_CHARS,
    AGENT_SEARCH_DIRECT_K,
)
from .harness import (
    HARNESS_DRIVER_URL,
    HARNESS_DRIVER_SECRET,
    TURN_PROGRESS_GRACE_S,
    TURN_MAX_WALL_S,
    TURN_HOLD_MAX_S,
)
from .embeddings import (
    EMBEDDING_API_URL,
    EMBEDDING_API_KEY,
    EMBEDDING_MODEL,
    EMBEDDING_BATCH_SIZE,
    EMBEDDING_CONCURRENCY,
    EMBEDDING_COOLDOWN_SEC,
    EMBEDDING_TIMEOUT_S,
    RETRIEVAL_CHUNK_MAX_CHARS,
    EMBEDDING_INPUT_MAX_CHARS,
    RETRIEVAL_QUERY_INSTRUCTION,
    RETRIEVAL_MIN_SCORE,
    CHAT_RECALL_AUTO_MIN_SCORE,
    MEMORY_DUPLICATE_FACT_THRESHOLD,
    MEMORY_MERGE_CANDIDATE_MIN_SCORE,
)
from .web_search import (
    WEB_SEARCH_PROVIDER,
    DEEPSEEK_API_KEY,
    BRAVE_API_KEY,
    TAVILY_API_KEY,
    SEARXNG_URL,
    PERPLEXITY_API_KEY,
    PERPLEXITY_SEARCH_TYPE,
    WEB_SEARCH_MODEL,
)
from .retrieval import (
    RETRIEVAL_SCORE_DROP_OFF,
    RETRIEVAL_TOP_K_MEMORY,
    RETRIEVAL_MAX_PER_DOC,
    RETRIEVAL_BUDGET_TOKENS_DOCS,
    RETRIEVAL_BUDGET_TOKENS_REFS,
    RETRIEVAL_BUDGET_TOKENS_MEMORY,
    RETRIEVAL_TOKEN_SAFETY_MARGIN,
    count_tokens_approx,
)
from .chat_recall import (
    CHAT_LIST_TOPICS_LIMIT,
    parse_nudge_percents,
    CONTEXT_NUDGE_FLOOR_TOKENS,
    CONTEXT_NUDGE_PERCENTS,
)
from .project_memory import (
    MEMORY_VERDICTS_MAX_PER_BATCH,
    MEMORY_MERGE_CANDIDATES,
    MEMORY_MERGE_CANDIDATE_QUERY_CHARS,
    MEMORY_MERGE_CANDIDATE_CHARS,
    MEMORY_FACTS_PAGE_CHARS,
)
from .sandbox import (
    SANDBOX_SSH_HOST,
    SANDBOX_SSH_PORT,
    SANDBOX_SSH_USER,
    SANDBOX_SSH_KEY_B64,
    SANDBOX_SSH_KEY_FILE,
    SANDBOX_ENABLED,
    SANDBOX_DETACH_TIMEOUT_S,
    SANDBOX_RUNS_GC_DAYS,
    SANDBOX_EXTERNAL_AGENT_KEY,
)
from .artifacts import ARTIFACT_ORIGIN, ARTIFACT_MAX_HTML_MB
from .comfy import (
    COMFYUI_URL,
    COMFYUI_ENABLED,
    COMFYUI_WORKFLOW,
    COMFYUI_PROMPT_MODEL,
    COMFYUI_PROMPT_TIMEOUT_S,
    COMFYUI_PROMPT,
    COMFYUI_SIZE_SQUARE,
    COMFYUI_SIZE_PORTRAIT,
    COMFYUI_SIZE_LANDSCAPE,
    COMFYUI_TIMEOUT_S,
    COMFY_CONCURRENCY,
)
# isort: on

__all__ = [
    "AGENT_BASE_PERSONA_PROMPT",
    "AGENT_BOOTSTRAP_PROMPT",
    "AGENT_DEFAULT_CHAT_MEMORY_BUDGET",
    "AGENT_DEFAULT_CHAT_MEMORY_ORDER",
    "AGENT_DEFAULT_CHAT_RECALL_BUDGET",
    "AGENT_DEFAULT_CHAT_RECALL_QUERY",
    "AGENT_DEFAULT_CHAT_RECALL_TURNS",
    "AGENT_DEFAULT_KEEP_TOOL_TRACE",
    "AGENT_DEFAULT_PRELOAD_DEFAULTS",
    "AGENT_EDIT_MAX_CHARS",
    "AGENT_FULL_REWRITE_FRACTION",
    "AGENT_READ_MAX_CHARS",
    "AGENT_READ_SLICE_CHARS",
    "AGENT_SEARCH_DIRECT_K",
    "AGENT_TABLE_MAX_CELL_CHARS",
    "AGENT_TABLE_MAX_ROWS",
    "AI_API_KEY",
    "AI_API_URL",
    "ALGORITHM",
    "APP_VERSION",
    "ARTIFACT_MAX_HTML_MB",
    "ARTIFACT_ORIGIN",
    "AUDIO_MIMES",
    "BACKPLANE_PUBLISH_TIMEOUT_S",
    "BACKUP_DANGEROUS_ABSOLUTE",
    "BACKUP_DANGEROUS_RATIO",
    "BACKUP_DIFF_CAP",
    "BACKUP_MIN_CONTENT",
    "BATCH_INTERVAL",
    "BRAVE_API_KEY",
    "CHAT_ERROR_TRUNCATE_CHARS",
    "CHAT_LIST_TOPICS_LIMIT",
    "CHAT_LLM_TIMEOUT_S",
    "CHAT_MAX_IMAGE_SIZE_MB",
    "CHAT_MEMORY_MAX_TOKENS",
    "CHAT_MODEL",
    "CHAT_MODELS_CACHE_TTL_S",
    "CHAT_MODELS_TIMEOUT_S",
    "CHAT_RECALL_AUTO_MIN_SCORE",
    "CHAT_RECALL_MAX_TOKENS",
    "CHAT_RECALL_QUERY_MODEL",
    "CHAT_TITLE_MODEL",
    "CHAT_TOPICS_BACKFILL_DAYS",
    "CHAT_TOPICS_MODEL",
    "COMFYUI_ENABLED",
    "COMFYUI_PROMPT",
    "COMFYUI_PROMPT_MODEL",
    "COMFYUI_PROMPT_TIMEOUT_S",
    "COMFYUI_SIZE_LANDSCAPE",
    "COMFYUI_SIZE_PORTRAIT",
    "COMFYUI_SIZE_SQUARE",
    "COMFYUI_TIMEOUT_S",
    "COMFYUI_URL",
    "COMFYUI_WORKFLOW",
    "COMFY_CONCURRENCY",
    "CONTEXT_NUDGE_FLOOR_TOKENS",
    "CONTEXT_NUDGE_PERCENTS",
    "CONVERTER_URL",
    "COOKIE_MAX_AGE",
    "ConfigError",
    "DEEPSEEK_API_KEY",
    "EMBEDDING_API_KEY",
    "EMBEDDING_API_URL",
    "EMBEDDING_BATCH_SIZE",
    "EMBEDDING_CONCURRENCY",
    "EMBEDDING_COOLDOWN_SEC",
    "EMBEDDING_INPUT_MAX_CHARS",
    "EMBEDDING_MODEL",
    "EMBEDDING_TIMEOUT_S",
    "EXPORT_CONVERTER_TIMEOUT_S",
    "FLUSH_INTERVAL_SEC",
    "FLUSH_SNAPSHOT_MIN_INTERVAL_SEC",
    "HANDOFF_MIN_CONTENT",
    "HARNESS_DRIVER_SECRET",
    "HARNESS_DRIVER_URL",
    "IMAGE_MIMES",
    "MAX_ARCHIVE_SIZE_MB",
    "MAX_AUDIO_SIZE_MB",
    "MAX_DOCX_SIZE_MB",
    "MAX_IMAGE_SIZE_MB",
    "MAX_MARKDOWN_SIZE_MB",
    "MAX_PDF_SIZE_MB",
    "MAX_PROPOSAL_NEW_TEXT_CHARS",
    "MCP_DOWNLOAD_TOKEN_TTL_S",
    "MCP_RUN_EXTRACTOR",
    "MCP_UPLOAD_TOKEN_TTL_S",
    "MEMORY_DUPLICATE_FACT_THRESHOLD",
    "MEMORY_FACTS_PAGE_CHARS",
    "MEMORY_MERGE_CANDIDATES",
    "MEMORY_MERGE_CANDIDATE_CHARS",
    "MEMORY_MERGE_CANDIDATE_MIN_SCORE",
    "MEMORY_MERGE_CANDIDATE_QUERY_CHARS",
    "MEMORY_VERDICTS_MAX_PER_BATCH",
    "MEM_RUN_KEY_TTL_S",
    "MODEL_IMAGE_JPEG_QUALITY",
    "MODEL_IMAGE_MAX_PIXELS",
    "MODEL_IMAGE_SAFE_MIMES",
    "OUTBOUND_ALLOW_CIDRS",
    "PAGE_LOCK_GRACE_S",
    "PERPLEXITY_API_KEY",
    "PERPLEXITY_SEARCH_TYPE",
    "REDIS_URL",
    "RETRIEVAL_BUDGET_TOKENS_DOCS",
    "RETRIEVAL_BUDGET_TOKENS_MEMORY",
    "RETRIEVAL_BUDGET_TOKENS_REFS",
    "RETRIEVAL_CHUNK_MAX_CHARS",
    "RETRIEVAL_MAX_PER_DOC",
    "RETRIEVAL_MIN_SCORE",
    "RETRIEVAL_QUERY_INSTRUCTION",
    "RETRIEVAL_SCORE_DROP_OFF",
    "RETRIEVAL_TOKEN_SAFETY_MARGIN",
    "RETRIEVAL_TOP_K_MEMORY",
    "SANDBOX_DETACH_TIMEOUT_S",
    "SANDBOX_ENABLED",
    "SANDBOX_EXTERNAL_AGENT_KEY",
    "SANDBOX_RUNS_GC_DAYS",
    "SANDBOX_SSH_HOST",
    "SANDBOX_SSH_KEY_B64",
    "SANDBOX_SSH_KEY_FILE",
    "SANDBOX_SSH_PORT",
    "SANDBOX_SSH_USER",
    "SCHEMA_FINGERPRINT_FATAL",
    "SEARXNG_URL",
    "SECRET_KEY",
    "STORAGE_PATH",
    "STT_API_KEY",
    "STT_API_URL",
    "STT_CONCURRENCY",
    "STT_MODEL",
    "SURREAL_DB",
    "SURREAL_DB_DIR",
    "SURREAL_NS",
    "SURREAL_PASS_FILE",
    "SURREAL_ROOT_PASS_FILE",
    "SURREAL_URL",
    "SURREAL_USER",
    "TAVILY_API_KEY",
    "THIN_CRON_HOUR",
    "THIN_DAILY_KEEP_DAYS",
    "THIN_RECENT_HOURS",
    "THIN_WEEKLY_KEEP_WEEKS",
    "TURN_HOLD_MAX_S",
    "TURN_MAX_WALL_S",
    "TURN_PROGRESS_GRACE_S",
    "WEB_SEARCH_MODEL",
    "WEB_SEARCH_PROVIDER",
    "count_tokens_approx",
    "parse_nudge_percents",
]
