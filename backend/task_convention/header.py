"""The task convention's header writes: what may be written into a
task header, the live read of a task document, and the one splice that
writes it (see SYSTEM: task-convention)."""

from __future__ import annotations

import json
import re

from agent.doc_state import resolve_live_doc_state, route_document_edits
from agent.tool_api_surface import create_agent_pre_edit_checkpoint

from doc_properties import FRONTMATTER_RE, parse_header
from task_convention.common import _refuse

#: `agent_name` is written INTO the task header, so a newline or `:` would
#: inject header keys — the grammar is validated before anything is read.
#: `\w` is Unicode on str patterns: any script's letters and digits pass,
#: while `:`, newlines and bidi/format controls do not.
AGENT_NAME_RE = re.compile(r"^[^\W_][\w .@-]{0,63}$")


#: A top-level header line `key: value` — unindented only, so a `status:`
#: inside a nested mapping is not the convention's key.
_HEADER_KEY_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):(.*)$")


#: YAML value shapes that are NOT a scalar — the claim write refuses them
#: under its keys instead of guessing a serialization.
_NON_SCALAR_PREFIXES = ("[", "{", "|", ">")


class HeaderLineError(ValueError):
    """The header holds a non-scalar value under a claim key (status /
    assignee / claimed_until) — the claim refuses rather than serialize a
    guess. A 409 at the handler, never a silent rewrite."""


def splice_header_keys(
    block: str, values: dict[str, str], drop: tuple[str, ...] = (),
) -> str:
    """The header block with each `values` key's line replaced by `key: value`
    (appended at the block's end — before the closing fence — when absent)
    and each `drop` key's line removed. Values are written as given: the
    caller serializes them.

    Top-level lines only (an indented `status:` belongs to a nested mapping).
    A non-scalar value under a touched key raises HeaderLineError — the
    caller refuses with 409 and writes nothing.
    """
    trailing = "\n" if block.endswith("\n") else ""
    core = block[:-1] if trailing else block
    lines = core.split("\n") if core else []
    touched = (*values, *drop)
    seen: list[str] = []
    out: list[str] = []
    for line in lines:
        m = _HEADER_KEY_LINE_RE.match(line)
        key = m.group(1) if m else None
        if key not in touched:
            out.append(line)
            continue
        value = m.group(2).strip()
        if any(value.startswith(p) for p in _NON_SCALAR_PREFIXES):
            raise HeaderLineError(
                f"header key `{key}` holds a non-scalar value; fix it by "
                f"hand before changing it",
            )
        if key in values:
            out.append(f"{key}: {values[key]}")
            seen.append(key)
    out.extend(f"{k}: {v}" for k, v in values.items() if k not in seen)
    return "\n".join(out) + trailing


def build_claimed_block(
    block: str, *, status: str, agent_name: str, claimed_until: str,
) -> str:
    """The claim's header block: `status:` replaced, `assignee:` /
    `claimed_until:` upserted, both double-quoted."""
    return splice_header_keys(block, {
        "status": status,
        "assignee": json.dumps(agent_name, ensure_ascii=False),
        "claimed_until": json.dumps(claimed_until),
    })


def _splice_or_refuse(
    block: str, values: dict[str, str], drop: tuple[str, ...], expected: dict,
) -> str:
    """splice_header_keys with the 409 mapping — a non-scalar under a touched
    key refuses and nothing is written.

    # WHY: the line edit is verified by re-parsing its result. A value under a
    # touched key that spans lines (`assignee:` + an indented `- x`, a folded
    # plain scalar) leaves its continuation lines behind after the one-line
    # replace and breaks the header; the parse of the new block must equal
    # `expected` (the old header with exactly the touched keys changed), or
    # the write refuses instead of writing a header it would itself report as
    # invalid.
    """
    try:
        new_block = splice_header_keys(block, values, drop)
    except HeaderLineError as exc:
        _refuse("non_scalar_claim_key", str(exc))
    if parse_header(f"---\n{new_block}---\n") != (expected, None):
        _refuse(
            "non_scalar_claim_key",
            "a status, assignee or claimed_until value spans several header "
            "lines; fix it by hand first",
        )
    return new_block


async def _read_live_task(document_id: str):
    """(live_text, tables_json, header match, props) of a task document, or
    409 not_a_task. Call under edit_lock."""
    live_text, tables_json = await resolve_live_doc_state(document_id)
    props, error = parse_header(live_text)
    if not isinstance(props, dict) or props.get("type") != "task":
        _refuse(
            "not_a_task",
            "This document's header does not say `type: task`"
            + (f" ({error})" if error else ""),
        )
    return live_text, tables_json, FRONTMATTER_RE.match(live_text), props


async def _splice_header(
    *, document_id: str, project_id: str, live_text: str, tables_json,
    match, new_block: str, preview: str,
) -> None:
    """Checkpoint, then ONE splice over the header block through
    route_document_edits."""
    await create_agent_pre_edit_checkpoint(
        document_id=document_id, content=live_text, tables_json=tables_json,
        original_preview=preview,
    )
    await route_document_edits(
        doc_id=document_id, project_id=project_id,
        edits=[{
            "from_cp": match.start(1), "to_cp": match.end(1),
            "new_text": new_block, "original_text": match.group(1),
        }],
    )
