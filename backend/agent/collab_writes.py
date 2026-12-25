"""Agent-driven create + checkpoint + presence helpers (shared by Tool-API + proposals).

Part of the chat-agent-mode system: the collab-backed create paths
(create_document_via_collab / create_reference_via_collab) and the shared
pre-edit checkpoint + presence broadcast. No SYSTEM marker; this module owns
its names.
"""
import json
import logging
from uuid import uuid4

import artifacts
from fastapi import HTTPException
from markdown_normalize import normalize_list_spacing, unwrap_placeholder_brackets
from titles import shorten_title

import event_bus
from agent import doc_state
from table_serialize import extract_table_labels, import_gfm_tables
from ydoc_store import set_content

logger = logging.getLogger(__name__)


def convert_import_tables(
    content: str, check_cell_cap: bool,
) -> tuple[str | None, str | None, list[dict]]:
    """GFM tables → objects for a markdown body: the ONE conversion block the
    create factories and the empty-doc append share.

    Returns ``(converted, tables_json, tables_out)`` — None, None, [] when
    nothing converted. A create caller births the row with the PRE-conversion
    ``content``, then replaces it via ``set_content(converted, persist=True,
    tables_json=…)`` in ONE Y.Doc update.

    ``check_cell_cap`` bounds each cell at AGENT_TABLE_MAX_CELL_CHARS (nothing
    written) — agent-AUTHORED bodies only; file imports are bounded by their
    file-size cap upstream.

    Public: routes/tool_api/edits.py calls it across the package boundary
    (test_module_boundaries forbids a private reach).
    """
    converted, tables_json = import_gfm_tables(content)
    if tables_json == "{}":
        return None, None, []
    if check_cell_cap:
        from agent.table_writes import reject_table_overflow

        reject_table_overflow(
            [m["rows"] for m in json.loads(tables_json).values()]
        )
    tables_out = [
        {"table_id": tid, "label": label}
        for tid, label in extract_table_labels(converted).items()
    ]
    return converted, tables_json, tables_out


async def _create_agent_pre_edit_checkpoint(
    *,
    document_id: str,
    content: str,
    tables_json: str | None,
    original_preview: str,
) -> dict | None:
    """Snapshot the document's pre-edit state before applying an agent rewrite.

    # WHY: called only after _splice_edit's stale check passes, and
    # unconditionally (any doc/ref type, any change size), so every committed
    # mutation has history.

    # ARCH: goes through the unified writer (cp_store.create_checkpoint), so the
    # checkpoint carries content_ref + content_hash + tables state.
    """
    from auto_backup import LABEL_AGENT_AUTO
    from cp_store import create_checkpoint as _create_checkpoint

    # DEBT: audit granted auto-applies by key_id on the CHECKPOINT row — Why deferred:
    # the checkpoint is created here with `created_by=None`; threading the agent
    # key_id onto it would require (a) a new `agent_key_id` field on the checkpoints
    # table + the cp_store shared-field builder (the checkpoint_row_fields INVARIANT
    # consumed by all 7 creation paths), or (b) overloading `created_by`/`label`
    # (semantic regression in the History UI). Both cross the cp_store shared
    # invariant. The acting key_id IS recorded on the agent-tool telemetry row
    # (tool_api_telemetry.build_detail) — the audit source of truth for granted
    # auto-applies.
    # Residual owner: operator/UI — surface key_id in the checkpoint History when the
    # cp_store field addition is scoped.
    checkpoint = await _create_checkpoint(
        document_id=document_id,
        content=content,
        tables_json=tables_json,
        label=LABEL_AGENT_AUTO,
        comment=f"Before agent edit: '{original_preview}'",
        created_by=None,
    )
    await _emit_checkpoint_created(document_id, checkpoint)
    return checkpoint


async def _emit_checkpoint_created(document_id: str, checkpoint: dict) -> None:
    """Broadcast `checkpoint_created` so the History panel prepends the entry live."""
    from deps import json_safe

    await event_bus.emit(
        "checkpoint_created",
        entity_type="doc",
        entity_id=document_id,
        event={"type": "checkpoint_created", "checkpoint": json_safe(checkpoint)},
    )


async def broadcast_agent_presence(doc_id: str, user_id: str | None) -> None:
    """Fire the decorative agent-editing presence signal.

    Wrapped so a decorative broadcast failure never fails an apply — presence is
    best-effort and must never gate the mutation.
    """
    try:
        from collab.events import broadcast_agent_editing

        await broadcast_agent_editing(doc_id, on_behalf_of=user_id)
    except Exception:
        logger.debug("agent presence broadcast failed for %s", doc_id, exc_info=True)


async def create_document_via_collab(
    *,
    title: str,
    content: str,
    parent_id: str | None,
    project_id: str,
    user: dict,
    scope_root: str | None = None,
    is_system: bool = False,
    media_type: str = "markdown",
    import_tables: bool = False,
    check_cell_cap: bool = False,
) -> dict:
    """Single source of truth for agent-driven document creation.

    `is_system` marks the row as reserved system infrastructure (grouped in the
    tree apart from user documents).

    `media_type="html"`: the row is an interactive page leaf — the markdown passes (remote-image reject, list-spacing normalize,
    placeholder unwrap) are SKIPPED (the body is page source, not markdown),
    the artifact size cap applies, and the mention/embed finalize tail is
    skipped (a page cannot navigate; embeddings skip html rows).

    `import_tables`: when set and the body is markdown, every GFM table in
    `content` becomes a table object (file imports and agent-authored Tool-API
    creates set it). The row is born with the PRE-conversion body —
    documents.content never holds anchor-form text, not even for a moment —
    then `set_content(converted, …)` replaces it in ONE Y.Doc update, and the
    finalize tail runs on the PRE-conversion body (= expand_tables, so a cell's
    `[t](<id>)` link stays mention-visible). `check_cell_cap`: see
    convert_import_tables.

    Validates title + content cap, normalizes list spacing, validates the parent,
    derives a unique path (preserving the sort_key invariant), creates the row,
    and emits `document_created` with sort_key so the client tree inserts
    correctly. Every Tool-API create path (direct apply and the approved retry
    of a confirm-mode 409) lands here, so they can never drift on invariants.

    # ARCH: when `scope_root` is set, a missing parent_id defaults to the
    # subtree root (the new doc lands INSIDE the wall), and any explicit parent
    # must already be in the subtree (else 403).

    Returns {"doc_id": ..., "sort_key": ..., "tables": [{table_id, label}]?}.
    Raises HTTPException on validation failure. Caller is responsible for the
    access check (the two callers use different access-resolution helpers) and
    any proposal bookkeeping.
    """
    from documents.service import (
        assert_parent_valid,
        create_with_unique_path,
        effective_parent_id,
    )

    from config import MAX_PROPOSAL_NEW_TEXT_CHARS
    from scope import require_doc_in_scope, resolve_scoped_parent

    is_artifact = media_type == artifacts.ARTIFACT_MEDIA_TYPE
    title = shorten_title((title or "").strip())
    if not title:
        raise HTTPException(status_code=400, detail="title is required")
    if is_artifact:
        await artifacts.assert_artifact_size(len(content.encode("utf-8")))
    else:
        if len(content) > MAX_PROPOSAL_NEW_TEXT_CHARS:
            raise HTTPException(status_code=413, detail="Content too large")
        # No server-side fetch of remote images: refuse and name the fix.
        doc_state.reject_remote_images(content)
        content = unwrap_placeholder_brackets(normalize_list_spacing(content))
    # GFM tables → objects: the conversion runs AFTER the checks above (they saw
    # the pre-conversion body) and BEFORE the row birth, so a cap refusal (400)
    # writes nothing. `content` stays PRE-conversion — the row is born with it.
    converted, tables_json, tables_out = (
        convert_import_tables(content, check_cell_cap)
        if import_tables and not is_artifact else (None, None, [])
    )
    parent_id = resolve_scoped_parent(scope_root, parent_id)
    if parent_id:
        await require_doc_in_scope(scope_root, parent_id)
    await assert_parent_valid(parent_id, project_id)
    # "Under the index" IS the project root for a document (the tree renders
    # the index row childless). Stored-value normalisation AFTER the wall +
    # parent checks above — they ran on the id the caller sent.
    stored_parent = await effective_parent_id(parent_id, project_id)

    doc_id = str(uuid4())
    payload = {
        "project_id": project_id, "parent_id": stored_parent,
        "title": title, "content": content, "is_reference": False,
        "is_system": is_system,
    }
    if is_artifact:
        payload["media_type"] = artifacts.ARTIFACT_MEDIA_TYPE
    try:
        await create_with_unique_path(
            doc_id, payload, project_id=project_id, title=title,
            user_id=user.get("user_id"), user_name=user.get("name"),
        )
    except Exception:
        logger.exception("Agent create_document failed (project=%s)", project_id)
        raise HTTPException(status_code=500, detail="Failed to create document")

    await event_bus.emit(
        "document_created",
        project_id=project_id, document_id=doc_id, title=title,
        parent_id=stored_parent, is_reference=False,
        sort_key=payload.get("sort_key"),
        # WHY: the tree row a client appends from this frame is what Editor reads
        # media_type from; without it a fresh page opens as text until a reload.
        media_type=payload.get("media_type"),
    )
    if converted is not None:
        # ONE Y.Doc update replaces the born body: anchors + models land in a
        # single broadcast frame (the orphan INVARIANT on table_serialize).
        await set_content(doc_id, converted, persist=True,
                          tables_json=tables_json)
    # WHY: a create that CARRIES a body runs the same finalize tail as an edit —
    # mentions rebuilt, `content_flushed` emitted — because the embedding
    # debounce and the mention graph both listen on `content_flushed`;
    # agent-authored documents are the ones nobody edits afterwards.
    # DELIBERATE DOUBLE EMIT: the create_document primitive emits
    # content_flushed too. Keep both — this tail also rebuilds
    # mentions/backlinks, and the trailing debounce collapses the pair into one
    # embed. html artifacts skip the tail (no mentions, no embeddings).
    # The tail takes the PRE-conversion body (= expand_tables(doc)), so a link
    # inside a converted cell stays visible to rebuild_doc_mentions; passing the
    # anchor-form `converted` text would hide cell links = data loss.
    if content and not is_artifact:
        await doc_state.finalize_content_mutation(doc_id, content, project_id)
    result = {"doc_id": doc_id, "title": title, "sort_key": payload.get("sort_key")}
    if tables_out:
        result["tables"] = tables_out
    return result


async def create_reference_via_collab(
    *,
    document_id: str,
    title: str,
    content: str,
    media_type: str,
    source_url: str | None,
    project_id: str,
    user: dict,
    scope_root: str | None = None,
    author_name: str | None = None,
    import_tables: bool = False,
    check_cell_cap: bool = False,
) -> dict:
    """Single source of truth for agent-driven reference creation.

    Mirrors `create_document_via_collab` for the reference variant: validates the
    title, then delegates the row build + `reference_created` emit to
    `create_reference_row` (the shared creation chokepoint) with host_id = document_id.

    `import_tables` / `check_cell_cap`: as on `create_document_via_collab`.
    No size cap and no remote-image guard here.

    # ARCH (subtree-scoped agent keys): the host document must be inside the
    # subtree (a reference attaches to its host — the wall covers the anchor too).

    `author_name`: the DISPLAY-axis byline — the making agent
    key's label, resolved by api_key_auth.agent_author_name at the surface. None
    (default / chat-agent callers) keeps the owning user's name.

    Returns {"doc_id": ..., "tables": [{table_id, label}]?}. Raises HTTPException
    on validation failure. The caller owns the access check and proposal
    bookkeeping.
    """
    from documents.service import assert_host_in_project, create_reference_row

    from scope import require_doc_in_scope

    title = shorten_title((title or "").strip())
    if not title:
        raise HTTPException(status_code=400, detail="title is required")
    # WHY: a reference attaches to a real host. The tool layer already 422s a
    # missing host; this is defense in depth for a path that reaches the
    # primitive directly — a clear 400 beats an opaque 500 from
    # documents_reference_parent_check. Then a scoped key may only target an
    # in-scope host.
    # INVARIANT (no host normalization): host_id = document_id verbatim — the service
    # takes it as-is and MUST NOT re-resolve to the project index doc. Why: this path
    # requires a real host (above); normalizing would let a malformed empty-host
    # proposal silently re-host on the index doc.
    if not document_id:
        raise HTTPException(status_code=400, detail="A reference requires a host document")
    await assert_host_in_project(document_id, project_id)
    await require_doc_in_scope(scope_root, document_id)
    # GFM tables → objects, BEFORE the row birth (a cap refusal writes nothing).
    # `content` stays PRE-conversion — the row is born with it.
    is_markdown_body = import_tables and media_type == "markdown"
    converted, tables_json, tables_out = (
        convert_import_tables(content, check_cell_cap)
        if is_markdown_body else (None, None, [])
    )
    ref_id = str(uuid4())
    try:
        await create_reference_row(
            ref_id=ref_id, project_id=project_id, host_id=document_id,
            title=title, content=content, media_type=media_type,
            source_url=source_url,
            created_by=user.get("user_id"),
            created_by_name=(
                author_name if author_name is not None else user.get("name")
            ),
        )
    except Exception:
        logger.exception("Agent create_reference failed (project=%s)", project_id)
        raise HTTPException(status_code=500, detail="Failed to create reference")
    if converted is not None:
        # ONE Y.Doc update replaces the born body: anchors + models land in a
        # single broadcast frame (the orphan INVARIANT on table_serialize).
        await set_content(ref_id, converted, persist=True,
                          tables_json=tables_json)
    if is_markdown_body:
        # Finalize tail on the PRE-conversion body (= expand_tables(doc)), as in
        # create_document_via_collab; the birth emit + this content_flushed
        # collapse in the embedding debounce (one embed).
        await doc_state.finalize_content_mutation(ref_id, content, project_id)
    result = {"doc_id": ref_id, "title": title}
    if tables_out:
        result["tables"] = tables_out
    return result
