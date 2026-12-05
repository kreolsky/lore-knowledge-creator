"""Config and child document loading — the only module of pipeline.core.config that touches the DB."""
import hashlib
import json
import logging

import yaml

from db import fetch_one, get_db
from pipeline.core.config.yaml_parse import (
    _extract_template_from_code_block,
    _parse_yaml_from_code_block,
)
from pipeline.core.constants import DEFAULT_PROMPT

logger = logging.getLogger(__name__)


async def fetch_child_rows(config_doc_id: str) -> list[dict]:
    """Fetch all non-deleted child documents for a config doc (single DB query)."""
    db = await get_db()
    rows = await db.query(
        "SELECT * FROM documents WHERE parent_id = $pid AND deleted_at IS NONE",
        {"pid": config_doc_id},
    )
    return rows or []


def _child_row(rows: list[dict], *titles: str) -> dict | None:
    """First child row whose stripped lowercased title is one of ``titles``.

    The single normalization every config-child lookup shares ((title or
    "").strip().lower() against lowercased names, first match wins);
    resolve_child_docs is deliberately NOT a member — it consumes every row
    (a collect-all, no titles to find).
    """
    wanted = {t.lower() for t in titles}
    for row in rows:
        if (row.get("title") or "").strip().lower() in wanted:
            return row
    return None


async def resolve_child_docs(
    config_doc_id: str,
    *,
    rows: list[dict] | None = None,
) -> dict[str, str]:
    """Resolve ALL child documents to {title_lowercase: content} dict.

    Returns all child docs regardless of prompt placeholders.
    render_prompt handles deduplication — it skips placeholders already in its replacements.
    """
    if rows is None:
        rows = await fetch_child_rows(config_doc_id)

    resolved: dict[str, str] = {}
    for row in rows:
        title = (row.get("title") or "").strip().lower()
        content = row.get("content") or ""
        resolved[title] = content

    return resolved


async def resolve_template_doc(
    config_doc_id: str,
    *,
    rows: list[dict] | None = None,
) -> str:
    """Find the 'template' child document and extract template from its code block.

    Returns the template string.
    Raises ValueError if template doc not found.
    """
    if rows is None:
        rows = await fetch_child_rows(config_doc_id)

    row = _child_row(rows, "template")
    if row is None:
        raise ValueError(
            f"No 'template' child document found under config doc {config_doc_id}"
        )
    return _extract_template_from_code_block(row.get("content") or "")


async def resolve_typography_doc(
    config_doc_id: str,
    *,
    rows: list[dict] | None = None,
) -> dict[str, str]:
    """Find the `typography` child doc and parse its `replacements:` table.

    ARCH: output typography (spelled-out units → symbols: 'миллиметров' → 'мм',
    'штук' → 'шт.') is a DETERMINISTIC post-step driven by config, not a prompt rule.
    Deliberately NOT the `dictionary` doc: that one is a PROMPT SLOT — the pipeline
    template injects it verbatim under "## Important information", so anything put
    there is read by the model and changes extraction. Measured 2026-07-27: filling
    `dictionary` with a replacement table shifted 8 unrelated fields.
    Why: the model rewrites units inconsistently and prompt-level bans on this class
    measurably do not hold (CIR 2026-07-27); a replacement table also lets the clinic
    change the printed form without a code change.

    Shape (yaml in a code block, same as the other config children):

        replacements:
          "миллиметров": "мм"
          "штук": "шт."

    Returns {} when the doc is absent, empty, or has no `replacements:` key.
    """
    if rows is None:
        rows = await fetch_child_rows(config_doc_id)

    row = _child_row(rows, "typography")
    if row is None:
        return {}
    content = (row.get("content") or "").strip()
    if not content:
        return {}
    try:
        parsed = _parse_yaml_from_code_block(content)
    except ValueError:
        logger.warning("[typography] unparseable content in config %s", config_doc_id)
        return {}
    table = parsed.get("replacements", parsed)
    if not isinstance(table, dict):
        return {}
    return {
        str(k): str(v) for k, v in table.items()
        if isinstance(k, str) and k.strip()
    }


async def resolve_instructions_doc(
    config_doc_id: str,
    *,
    rows: list[dict] | None = None,
) -> str:
    """Find the instructions child document under a config doc.

    Looks for child docs titled "instructions".
    Returns instructions string, or empty string if not found.
    """
    if rows is None:
        rows = await fetch_child_rows(config_doc_id)

    row = _child_row(rows, "instructions")
    if row is None:
        return ""
    return (row.get("content") or "").strip()


async def parse_pipeline_config_from_doc(config_doc_id: str) -> dict:
    """Load config document, extract YAML config from first code block.

    Returns a dict with keys ``pipeline`` and ``prompt``. Missing keys are filled
    with defaults from constants.py. Empty content yields defaults; malformed
    YAML raises ValueError so the caller's error-note path runs.
    """
    doc = await fetch_one("documents", config_doc_id)
    if not doc:
        raise ValueError(f"Config document {config_doc_id} not found")

    content = (doc.get("content") or "").strip()

    config: dict = {}
    if content:
        try:
            config = _parse_yaml_from_code_block(
                content, doc_label=f"config document {config_doc_id}"
            )
        except (ValueError, yaml.YAMLError):
            # WHY: malformed YAML must surface — no silent fallback to defaults.
            # The extract task's error path attaches an error note to the source
            # doc (`_create_error_note` in jobs/tasks/extract.py).
            logger.error(
                "[parse_pipeline_config_from_doc] Malformed YAML in config doc %s",
                config_doc_id,
            )
            raise

    return {
        "pipeline": config.get("pipeline", "extractor"),
        "prompt": config.get("prompt", DEFAULT_PROMPT),
    }


def config_version(config_doc: dict, child_rows: list[dict]) -> str:
    """Short fingerprint of a config: its own content plus every child's
    (title, content). Any edit changes it, the template included."""
    # WHY: children sort by the (title, content) PAIR — two children may share a
    # title (_child_row tolerates it, first match wins), and sorting by title
    # alone would let DB row order change the hash with no edit.
    children = sorted(
        ((row.get("title") or ""), (row.get("content") or "")) for row in child_rows
    )
    payload = json.dumps([config_doc.get("content") or "", children], ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()[:12]
