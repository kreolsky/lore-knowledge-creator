"""Migration: chat_left_open_drop — remove the open-topics fields and the threads setting.

# ARCH: conversation memory carries no open topics and a topic carries no outcome;
#   open work lives in task lists. This migration is the ONLY place the fields are
#   removed: schema.surql no longer declares them (a fresh DB never has them) and
#   carries no REMOVE — apply_schema runs before the runner, so a REMOVE there
#   would do the work and leave this one a no-op. The removal happens after the
#   fingerprint preflight and is absorbed by the record step.
#   Old chat_tocs topics keep their stored outcome keys inert: no reader is left,
#   and the SCHEMAFULL table strips them at the row's next save.

Idempotent (`IF EXISTS`, UNSET, DELETE); no-op on a fresh DB.
"""

from __future__ import annotations

from migrations._shared import logger

_FIELDS: tuple[tuple[str, str], ...] = (
    *((f"opened_topics[*].{k}", "chat_sessions") for k in (
        "message_id", "title", "outcome", "outcome_quote",
        "opened_by", "opened_at", "closed_at", "closed_in")),
    ("opened_topics", "chat_sessions"),
    *((f"memory.threads[*].{k}", "chat_sessions") for k in ("sid", "message_id", "title")),
    ("memory.threads", "chat_sessions"),
    *((f"topics[*].{k}", "chat_tocs") for k in ("outcome", "outcome_quote", "closed_at", "closed_in")),
    ("agent_defaults.chat_threads", "users"),
)


async def _migrate_chat_left_open_drop(db) -> None:
    """Remove the open-topics fields, the profile threads value and its admin rows (idempotent)."""
    await db.query("UPDATE users UNSET agent_defaults.chat_threads WHERE agent_defaults.chat_threads != NONE")
    for field, table in _FIELDS:
        await db.query(f"REMOVE FIELD IF EXISTS {field} ON {table}")
    # WHY no count of removed fields: REMOVE ... IF EXISTS does not report one.
    await db.query("DELETE instance_settings WHERE key IN ['CHAT_THREADS_MAX', 'AGENT_DEFAULT_CHAT_THREADS']")
    logger.info("chat_left_open_drop: REMOVE IF EXISTS over %d fields, the profile threads value and its settings", len(_FIELDS))
