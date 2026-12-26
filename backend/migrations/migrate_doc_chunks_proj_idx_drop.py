"""Migration: doc_chunks_proj_idx_drop — remove the index on project_id alone.

# WHY: `doc_chunks_proj_kind_idx` (project_id, kind) serves the same reads by its prefix.
#   schema.surql declares the new one and apply_schema runs before the runner, so reads
#   by project have an index at every moment.

Idempotent (`IF EXISTS`); no-op on a fresh DB.
"""

from __future__ import annotations

from migrations._shared import logger


async def _migrate_doc_chunks_proj_idx_drop(db) -> None:
    """Remove the superseded index (idempotent)."""
    await db.query("REMOVE INDEX IF EXISTS doc_chunks_proj_idx ON doc_chunks")
    logger.info("doc_chunks_proj_idx_drop: the index on project_id alone removed")
