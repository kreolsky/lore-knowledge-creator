"""Migration: chat_recall_max_drop — remove the recalls-per-chat setting.

# ARCH: `chat_recall_budget` is the total a chat may recall, so a count of recalls
#   bounds nothing. This migration is the ONLY place the field is removed: schema.surql
#   no longer declares it and carries no REMOVE — apply_schema runs before the runner, so
#   a REMOVE there would do the work and leave this one a no-op. The removal happens after
#   the fingerprint preflight and is absorbed by the record step.
#   A persona document still naming the key keeps it inert: no reader is left.

Idempotent (`IF EXISTS`, UNSET, DELETE); no-op on a fresh DB.
"""

from __future__ import annotations

from migrations._shared import logger


async def _migrate_chat_recall_max_drop(db) -> None:
    """Remove the profile value, its field and the admin rows (idempotent)."""
    await db.query("UPDATE users UNSET agent_defaults.chat_recall_max WHERE agent_defaults.chat_recall_max != NONE")
    await db.query("REMOVE FIELD IF EXISTS agent_defaults.chat_recall_max ON users")
    await db.query("DELETE instance_settings WHERE key IN ['CHAT_RECALL_MAX_LANDINGS', 'AGENT_DEFAULT_CHAT_RECALL_MAX']")
    logger.info("chat_recall_max_drop: the profile value, its field and its settings removed")
