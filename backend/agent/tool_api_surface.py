"""Standalone batch edit apply for agent writes (Tool-API / direct path).

# (see SYSTEM: chat-agent-mode, agent/__init__.py).

# ARCH: the Tool-API (routes.tool_api) and the in-editor agent both build on these.
# They are PUBLIC so the boundary test (no private chat imports outside the package)
# is respected.

# INVARIANT: identical convergence path to the in-editor agent. There is exactly
# ONE source of truth for content mutation; this must never bypass collab.  Why: a write that bypasses collab diverges from the live Y.Doc and forfeits OT convergence — every mutation path (API/tool surface or in-editor agent) must funnel through the same live-session apply.

# The write cluster lives in focused modules (no re-exports — import the owner):
#   - doc_state            : resolve_live_doc_state, reject_remote_images,
#                            route_document_content / route_document_edits,
#                            finalize_content_mutation (the leaf)
#   - collab_writes        : create_document/reference_via_collab, checkpoint, presence
#   - apply_edits_resolver : _resolve_validate_apply_edits
#   - table_writes         : validate/route/apply table-cell edits
# This module keeps the batch apply entry (apply_edits_to_document /
# apply_edit_to_document) and the resolve_edit_range gate wrapper.
"""
import hashlib
import logging

import artifacts
from artifacts import is_artifact_row
from doc_edit_lock import edit_lock
from fastapi import HTTPException

from agent.apply_edits_resolver import _resolve_validate_apply_edits
from agent.collab_writes import (
    _create_agent_pre_edit_checkpoint,
    broadcast_agent_presence,
)
from agent.doc_state import resolve_live_doc_state, route_document_content
from agent.edit_primitives import edit_range_error_detail
from config import AGENT_EDIT_MAX_CHARS

logger = logging.getLogger(__name__)


def resolve_edit_range_for_gate(
    content: str, old_string: str, *, full_rewrite_fraction: float,
) -> tuple[int, int, bool] | str:
    """Public wrapper around `resolve_edit_range` for cross-package pre-validation gates.

    # WHY: `resolve_edit_range` is private to the agent package (module-boundary test
    # forbids importing private routes.chat names from outside it); this named export
    # is the sanctioned entry point for callers like routes.tool_api's confirm-mode gate.
    """
    from agent.edit_primitives import resolve_edit_range

    return resolve_edit_range(
        content, old_string, full_rewrite_fraction=full_rewrite_fraction,
    )


async def create_agent_pre_edit_checkpoint(
    *,
    document_id: str,
    content: str,
    tables_json: str | None,
    original_preview: str,
) -> dict | None:
    """Public wrapper around `collab_writes._create_agent_pre_edit_checkpoint`
    for cross-package server-computed writes (task_convention's claim splice).

    # WHY: the checkpoint is private to the agent package (module-boundary test
    # forbids importing private agent names from outside it), the same sanctioned
    # seam as resolve_edit_range_for_gate above. Call it, do not copy it — this
    # is the ONE pre-edit checkpoint every agent content write takes.
    """
    return await _create_agent_pre_edit_checkpoint(
        document_id=document_id, content=content, tables_json=tables_json,
        original_preview=original_preview,
    )


async def apply_edits_to_document(
    *,
    doc_id: str,
    edits: list[dict],
    project_id: str,
    user: dict,
    scope_root: str | None = None,
) -> dict:
    """Apply a batch of str_replace edits directly through the live CRDT path + ONE
    checkpoint.

    Each edit dict: {old_string, new_string}. All edits resolve against the SAME
    original snapshot; ranges must not overlap (independent regional edits). Applied
    atomically: all-or-nothing (one failing edit rejects the whole batch with its
    index), one pre-edit checkpoint, one Y.Doc publish.

    Idempotent already-applied skip: an edit whose old_string is gone AND
    whose new_string is present exactly once (same folded projection) is dropped and
    reported in `skipped`. A new_string that is absent or ambiguous still raises the
    enriched 409 — a wrong old_string is surfaced, never silently swallowed.

    # WHY: identical convergence path to the in-editor agent (route_document_edits
    # is the one surgical convergence path). Exactly ONE source of truth for
    # content mutation; this must never bypass collab.  Why: the batch path shares the in-editor agent's single mutation source — bypassing collab here would diverge from the live Y.Doc and forfeit OT convergence.
    # WHY (subtree-scoped agent keys): `require_doc_in_scope` runs AFTER the
    # access gate — scope is a ceiling on top of RBAC, never a replacement.
    # WHY: full-rewrite ban is per-edit (each edit in the batch is still
    # individually small/unique/non-full-rewrite via resolve_edit_range); batching
    # pointwise edits is exactly the sanctioned path, not a rewrite.  Why: the full-rewrite ban is enforced per-edit so a batch can't smuggle a wholesale replacement via aggregation — many small pointwise edits is the sanctioned path.

    Raises HTTPException on RBAC/not-found/stale/full-rewrite/oversize/out-of-scope/
    overlap. The error detail carries the failing edit's `index` so the model can
    fix just that one.

    Returns:
      {status:"applied", document_id, applied:<n>, skipped:[{index, at_cp, reason}], checkpoint:<bool>}
      All-skipped → {status:"applied", noop:true, document_id, applied:0, skipped:[…], checkpoint:false}
    """
    if not edits:
        raise HTTPException(status_code=400, detail="No edits supplied")

    # M7: shared fetch+RBAC+scope gate (was inlined here + at the tool_api routes).
    from scope import gate_mutation_target

    target, _ = await gate_mutation_target(
        user=user, doc_id=doc_id, project_id=project_id, scope_root=scope_root,
    )

    # Per-edit oversize guard (before any lock — mirrors the single-edit cap).
    for e in edits:
        if isinstance(e.get("new_string"), str) and len(e["new_string"]) > AGENT_EDIT_MAX_CHARS:
            raise HTTPException(status_code=413, detail="Replacement text too large")

    # html artifacts: the page source is HTML, not
    # markdown — the normalize/unwrap passes below are markdown grammar and
    # would reflow it. Instead the edit path enforces the artifact size cap
    # on the GROWN page (create's ceiling — artifacts.assert_artifact_size).
    is_artifact = is_artifact_row(target)
    if is_artifact:
        live, _ = await resolve_live_doc_state(doc_id)
        # WHY bytes, not chars: the cap is a byte ceiling (create counts UTF-8
        # bytes) — a char count lets a Cyrillic page grow to ~2x the limit.
        delta = sum(
            len((e.get("new_string") or "").encode("utf-8"))
            - len((e.get("old_string") or "").encode("utf-8"))
            for e in edits
        )
        await artifacts.assert_artifact_size(len(live.encode("utf-8")) + delta)
        normalized = edits
    else:
        from markdown_normalize import (
            normalize_list_spacing,
            unwrap_placeholder_brackets,
        )

        # Normalize each edit's new_string spacing once (mirrors the single-edit normalize),
        # then unwrap `(<id>)` placeholder-bracket destinations — one of the three agent
        # write sites for the unwrap (batch edit executor; append converges onto it).
        normalized = [
            {
                "old_string": e["old_string"],
                "new_string": unwrap_placeholder_brackets(normalize_list_spacing(e["new_string"])),
            }
            for e in edits
        ]

    # ARCH: per-doc Redis lock around the FULL resolve→splice→checkpoint→write.
    # See apply_edit_to_document (single-edit) for the lost-update rationale: the
    # validation pass reads the live state, then the checkpoint + batch write must
    # be serialized against concurrent same-doc edits — on any replica. Presence
    # broadcast stays OUTSIDE (best-effort may do network I/O).
    async with edit_lock(doc_id):
        try:
            result = await _resolve_validate_apply_edits(
                doc_id=doc_id, edits=normalized, project_id=project_id,
                # A pipe table the agent AUTHORS in new_text becomes a table
                # object — markdown bodies only (the html-artifact branch above
                # keeps the page source verbatim). The skip rule inside keeps
                # partial/fenced/mid-line splices as text.
                convert_tables=not is_artifact,
            )
        except HTTPException as exc:
            raise _steer_html_full_rewrite(exc) if is_artifact else exc
    # Best-effort presence: tell live editors the agent edited this doc.
    await broadcast_agent_presence(doc_id, user.get("user_id"))
    return {"status": "applied", "document_id": doc_id, **result}


def _steer_html_full_rewrite(exc: HTTPException) -> HTTPException:
    """On an html page, a full_rewrite refusal names the page-rewrite route.

    # WHY: the generic full_rewrite text ("a SEQUENCE of small edit_document
    # calls") is the markdown advice; on a page it sends the agent into dozens
    # of point edits while a whole-page replace exists. The sentence is
    # conditional ("if you have it") because the sandbox gate is per call and
    # MCP never serves the tool — an agent without it reads the first half only.
    """
    detail = exc.detail if isinstance(exc.detail, dict) else None
    if exc.status_code != 422 or not detail or not str(detail.get("error", "")).startswith(
        edit_range_error_detail("full_rewrite")
    ):
        return exc
    steered = HTTPException(status_code=422, detail={**detail, "error": (
        "old_string covers ~the whole page — edit_document is pointwise only. To "
        "rewrite most of an existing html page, use sandbox_fetch_artifact → edit "
        "the file with sandbox_bash → replace_artifact_page, or get_artifact_source "
        "→ edit locally → upload_artifact, whichever you have; otherwise make a "
        "SEQUENCE of small edit_document calls, each "
        "replacing one unique passage. Either way the rewrite stays in this same "
        "document."
    )})
    steered.next_action = exc.next_action
    return steered


# The one refusal of a whole-page write whose base moved — shared by the MCP
# upload mint (refused before the file streams) and the core (under the lock).
STALE_BASE_DETAIL = {
    "code": "stale_base",
    "detail": "the page changed since it was pulled — call get_artifact_source "
              "again, carry your changes over and upload again",
}


async def replace_document_body(
    *, doc_id: str, new_content: str, project_id: str, base_sha256: str | None = None,
) -> dict:
    """Replace a document's WHOLE body, keeping the same document (id, links,
    History, tree place). The one whole-body replace core: the sandbox
    `replace_artifact_page` and the MCP page upload both write through it.

    An unchanged body is a no-op (no checkpoint, no write). `base_sha256`, when
    given, is the sha256 of the body the caller started from: a live body that
    differs is a 409 `stale_base` — never overwritten. Callers own the target
    gates (RBAC, scope, html-only) and content validation; this owns the size
    cap, the lock and the checkpoint-then-write.
    """
    await artifacts.assert_artifact_size(len(new_content.encode("utf-8")))
    # ARCH: the edit lock spans resolve→compare→checkpoint→write, like every
    # agent write (doc_edit_lock) — the base check and the overwrite must see
    # the same live body.
    async with edit_lock(doc_id):
        live, _ = await resolve_live_doc_state(doc_id)
        if live == new_content:
            return {"status": "applied", "document_id": doc_id, "changed": False}
        live_sha = hashlib.sha256(live.encode("utf-8")).hexdigest()
        if base_sha256 is not None and live_sha != base_sha256:
            raise HTTPException(status_code=409, detail=STALE_BASE_DETAIL)
        # INVARIANT(data-loss): the checkpoint runs BEFORE the write. Why: the
        # replace overwrites the whole body, and the checkpoint is the only route
        # back to the pre-replace page — including a human's Source-view edits
        # made after the agent's fetch.
        await _create_agent_pre_edit_checkpoint(
            document_id=doc_id, content=live, tables_json=None,
            original_preview=live[:80],
        )
        await route_document_content(
            doc_id=doc_id, new_content=new_content, project_id=project_id,
        )
    return {"status": "applied", "document_id": doc_id, "changed": True}


async def apply_edit_to_document(
    *,
    doc_id: str,
    old_string: str,
    new_text: str,
    project_id: str,
    user: dict,
    scope_root: str | None = None,
) -> dict:
    """Back-compat wrapper: a single edit is a batch of one (plan
    "quizzical-mixing-marble"). Coalesces the legacy singular form to a one-element
    edits list and delegates to apply_edits_to_document. Existing single-edit
    callers (proposal apply, Tool-API direct) keep their signature unchanged."""
    return await apply_edits_to_document(
        doc_id=doc_id,
        edits=[{"old_string": old_string, "new_string": new_text}],
        project_id=project_id, user=user, scope_root=scope_root,
    )
