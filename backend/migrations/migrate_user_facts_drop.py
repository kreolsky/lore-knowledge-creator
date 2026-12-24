"""Migration: user_facts_drop — remove users.user_facts, a profile field nothing read.

# ARCH: this migration is the ONLY place the field is removed: schema.surql no
#   longer declares it (a fresh DB never has it) and carries no REMOVE. The
#   value is UNSET while the field is still declared, then the field goes.

Idempotent (UNSET, `IF EXISTS`); no-op on a fresh DB.
"""

from __future__ import annotations

from migrations._shared import logger


async def _migrate_user_facts_drop(db) -> None:
    """Unset the stored value on every user row, then remove the field (idempotent)."""
    await db.query("UPDATE users UNSET user_facts WHERE user_facts != NONE")
    await db.query("REMOVE FIELD IF EXISTS user_facts ON users")
    logger.info("user_facts_drop: users.user_facts unset and removed")
