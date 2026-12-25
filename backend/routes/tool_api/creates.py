"""Tool-API mutating create tool — create_document (unified doc + reference surface).

# ARCH: create_document unifies the deprecated create_reference surface (an
# is_reference=True flag re-routes to the reference primitive). It splits into an
# `auto` path (apply directly via the _common primitives) and a `confirm` path
# (refuse with 409 confirmation_required — the driver asks, then retries with
# the X-Agent-Verdict marker). Import DAG: imports _router + _common only.
"""
from agent.context import get_agent_context
from api_key_auth import agent_author_name
from artifacts import ARTIFACT_MEDIA_TYPE, assert_artifact_creatable
from documents.service import assert_parent_valid
from fastapi import Depends, HTTPException
from titles import refuse_long_title

from models import ToolCreateDocument
from routes.tool_api._common import (
    _apply_create_document_direct,
    _apply_create_reference_direct,
    _is_system_target,
    _refuse_unconfirmable,
    _resolve_apply_or_force,
)
from routes.tool_api_telemetry import track_agent_tool
from scope import reject_memory_parent, resolve_scoped_parent


@track_agent_tool("create_document")
async def tool_create_document(
    body: ToolCreateDocument, ctx: dict = Depends(get_agent_context),
):
    user = ctx["user"]
    refuse_long_title(
        body.title.strip(), action="create_document", target=body.parent_id,
        remedy="Nothing was created. Send a short name in title and the text in content.",
    )
    # No early access check here: the ONE full-access gate runs inside
    # _apply_create_document_direct / _apply_create_reference_direct (the
    # shared primitives skills.py also calls). A non-full principal with an
    # otherwise-invalid body gets the 422 (placement/kind) first — refused
    # either way, nothing written before the gate.
    # Placement contract: the
    # three cases split on PRESENCE, read from model_fields_set — omitted =
    # invalid, explicit null = deliberate project root, an id = that parent. The
    # ONE carve-out: under a subtree-scoped key an omitted parent resolves to
    # the scope root deliberately (scope.resolve_scoped_parent — ARCH at
    # agent/collab_writes.py), so the 422 fires only when
    # scope_root is None.
    # INVARIANT: an OMITTED parent_id is a client error under an unscoped key.
    # Why: "neither placement" silently landed at the project root before this
    # guard — the model could not tell a refused intent from an accepted one.
    if "parent_id" not in body.model_fields_set and not ctx.get("scope_root"):
        raise HTTPException(
            status_code=422,
            detail="parent_id is required: pass a parent document id, or null "
                   "for the project root; node_type=\"reference\" requires the "
                   "host as parent_id",
        )
    # node_type is the ONLY kind name, and the ONLY kind name the SCHEMA
    # advertises. The server DERIVES the row's is_reference + media_type from it
    # (a reference leaf with no file part, media_type=markdown) and overwrites
    # whatever the body carried, so a node claiming to be audio/image with no
    # file is unexpressible — the two fields survive on the model as internal
    # derived state, never as agent-settable arguments.
    if body.node_type == "reference":
        if not body.parent_id:
            raise HTTPException(
                status_code=422,
                detail="node_type=\"reference\" requires parent_id "
                       "(the host document)",
            )
        body.is_reference = True
        body.media_type = "markdown"
    elif body.node_type == "html":
        # html artifacts: an interactive page LEAF. The create gates
        # (hosting configured, parent given, never a reference) run HERE at
        # the boundary — before the apply-mode resolution below — so a
        # confirm-mode call is refused up front instead of being parked on
        # the approval card and retried into a create that can never apply
        # (see artifacts.assert_artifact_creatable). The server derives the
        # row kind from node_type and overwrites whatever the body carried.
        body.is_reference = False
        body.media_type = ARTIFACT_MEDIA_TYPE
        assert_artifact_creatable(body.parent_id, body.is_reference)
    else:
        body.is_reference = False

    # normalize_markdown opt-in, applied at the
    # boundary so BOTH the auto and the confirm path write (and the proposal card
    # shows) the SAME normalized text. Default False — agent-authored markdown must
    # NOT be reflowed. The capability moved here from the upload tool's removed
    # `content` path: a caller importing a .md file's text now passes it as
    # create_document(content=…, normalize=True) instead of upload(content=…).
    content = body.content
    # normalize is a MARKDOWN capability — never reflow an html page's source.
    if body.normalize and content and body.node_type != "html":
        from markdown_normalize import normalize_markdown

        content = normalize_markdown(content)

    # Unified apply-mode resolver. A create under the system root (a Rules child,
    # a persona, a reference on a config doc) is a self-edit: the PARENT decides
    # the is_system cell. MCP force-auto applies elsewhere (a read-write key's
    # create always applies) and is refused there.
    parent_id = resolve_scoped_parent(ctx.get("scope_root"), body.parent_id)
    # WHY here, before the apply-mode resolution: a confirm-mode call is parked on
    # an approval card, so a parent that cannot take the create (missing, foreign,
    # a reference) must fail now — not after the person has clicked «allow».
    await assert_parent_valid(parent_id, ctx["project_id"], for_reference=body.is_reference)
    await reject_memory_parent(parent_id, ctx["project_id"])
    decision = await _resolve_apply_or_force(
        ctx, ui_preference=body.apply.value,
        is_system=await _is_system_target(parent_id, ctx["project_id"]),
    )
    if decision.mode != "auto":
        _refuse_unconfirmable("create_document", decision.reason)
    # ARCH: create_document unifies create_reference.
    # When is_reference=True route through the reference primitive (the parent_id
    # is the host document). The standalone create_reference endpoint stays for
    # external callers; new agent calls go through create_document.
    if body.is_reference:
        return await _apply_create_reference_direct(
            document_id=body.parent_id, title=body.title, content=content,
            media_type=body.media_type, source_url=body.source_url,
            project_id=ctx["project_id"], user=user,
            scope_root=ctx.get("scope_root"),
            # S1: the byline is the making key's label (owner's name when the
            # key has none — internal/blank). Rights axis is created_by, unchanged.
            author_name=agent_author_name(ctx),
        )
    return await _apply_create_document_direct(
        title=body.title, content=content, parent_id=body.parent_id,
        project_id=ctx["project_id"], user=user,
        scope_root=ctx.get("scope_root"),
        media_type=body.media_type,
    )
