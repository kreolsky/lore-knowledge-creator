"""Widget routes — desktop recorder upload, status, note, batch extract, schema, feedback."""
# ARCH: API-key auth (not JWT). Desktop widget authenticates via per-document
# API keys resolved by get_api_key_context, bypassing session cookies entirely.
# ARCH: /api/widget/extract is a SEPARATE surface from /api/widget/upload on
# purpose — upload promises the transcription_complete → wet-extraction path; extract promises NO document. The two coexist on one key.
# ARCH: /api/widget/note is the note ingress —
# a system note that ARRIVED FROM OUTSIDE. It flags the key owner via
# inbox.mark_arrived (notes default ON) and emits note_session_created inline
# with the minimal {session_id} frame, exactly like the extractor's
# _emit_note_created — but WITHOUT importing from chat_sessions.create
# (module-boundary precedent: runner.py's docstring).

import json
import logging
import mimetypes
from typing import Any

from documents.service import find_reference_by_idempotency_key
from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from files_util import (
    AUDIO_CHUNK_SIZE,
    detect_media_type,
    mime_for_filename,
    save_audio_upload,
)
from inbox import KIND_NOTE, KIND_REF, mark_arrived
from notes_service import create_system_note
from pipeline.core.config import (
    config_version,
    fetch_child_rows,
    mark_table_attr_keys,
    resolve_ranges_doc,
    resolve_variables_sections,
)
from pipeline.extractor.params import extractor_config_rows, resolve_extractor_params
from pipeline.extractor.runner import PIPELINE_AUTHOR_ID
from pydantic import BaseModel, ValidationError
from tiers import require_tier

from config import AUDIO_MIMES
from db import extract_id, fetch_one, get_db
from event_bus import emit
from jobs import pool as jobs_pool
from models import WidgetSession, is_ref_row
from routes.api_keys import get_api_key_context
from routes.tool_api.imports import (
    _categorise_upload_bytes,
    _import_document,
    _sandbox_path_max_bytes,
)

router = APIRouter()
logger = logging.getLogger(__name__)

# WHY: a widget note body is bounded so one caller cannot push an unbounded
# transcript through the note path in one POST — the note body is stored whole
# in a single messages row (no chunking), and the composer-side cap is the only
# other bound. 100_000 chars ≈ a long session transcript; a real recording's
# text lands well below it.
MAX_WIDGET_NOTE_BODY = 100_000

# WHY: doctor feedback is stored whole in the reference's file_meta, so one key
# cannot pile unbounded blobs there; a real approved protocol is a few KB.
MAX_WIDGET_FEEDBACK_BYTES = 100_000

_ONE_CONFIG_DETAIL = "one agent config per widget document"


class WidgetNoteBody(BaseModel):
    title: str | None = None
    body: str


@router.post("/api/widget/note")
async def widget_note(
    note: WidgetNoteBody,
    ctx: dict = Depends(get_api_key_context),
):
    """Create a system note on the key's bound document — the note INGRESS.

    The note is authored by the PIPELINE_AUTHOR_ID sentinel (the "system notes"
    author), titled with the key label (plus the optional caller title), flagged
    for the key owner (inbox.mark_arrived — notes toggle defaults ON), and
    announced live via note_session_created with the minimal {session_id} frame.

    # ARCH: create_system_note NEVER raises and returns None on failure
    # (the notes_service contract: diagnostics are best-effort). THIS surface is not
    # diagnostics — the caller asked for a note and must not read silence as
    # success, so None turns into an explicit 5xx (no silent degradation).
    """
    if not note.body.strip():
        raise HTTPException(status_code=400, detail="body must not be empty")
    if len(note.body) > MAX_WIDGET_NOTE_BODY:
        raise HTTPException(
            status_code=413,
            detail=f"Note body too large (max {MAX_WIDGET_NOTE_BODY} chars)",
        )
    session_uid = await _create_widget_note(ctx, note)
    if session_uid is None:
        logger.error("Widget note creation failed (doc %s)", ctx["scope_root"])
        raise HTTPException(status_code=500, detail="Note could not be created")

    # The dsh driver's own (internal) key never flags — external = a key that is
    # not internal, the same rule the MCP dispatch hook applies.
    if ctx.get("internal") is not True:
        await mark_arrived(
            KIND_NOTE, object_id=session_uid, project_id=ctx["project_id"],
            document_id=ctx["scope_root"], recipient_id=ctx["user_id"],
        )
    await _emit_widget_note_created(ctx["scope_root"], session_uid)
    return {"session_id": session_uid}


async def _create_widget_note(ctx: dict, note: WidgetNoteBody) -> str | None:
    """The system-note row: PIPELINE_AUTHOR_ID author, key-label title."""
    label = ctx.get("key_label") or "Widget"
    title = label if not (note.title or "").strip() else f"{label} — {note.title.strip()}"
    return await create_system_note(
        project_id=ctx["project_id"],
        document_id=ctx["scope_root"],
        title=title,
        body=note.body,
        author_id=PIPELINE_AUTHOR_ID,
    )


async def _emit_widget_note_created(document_id: str, session_uid: str) -> None:
    """The realtime nudge, inline (this is a WEB-process route — the bus
    subscriber in collab/events.py fans it to the doc channel directly; no
    worker → backplane hop). Minimal payload per the _emit_note_created ARCH:
    the receiving replica does a best-effort loadSessions."""
    await emit(
        "note_session_created",
        entity_type="doc",
        entity_id=document_id,
        event={"type": "note_session_created", "session_id": session_uid},
    )


async def _require_upload_voice_tier(file: UploadFile, ctx: dict) -> str:
    """Resolve the part's filename and 'voice'-gate it when it names audio
    (see SYSTEM: capability-tiers). Principal = the widget key owner
    (ctx["user"], resolve_key_principal — they minted and pay for the
    key); audio-ness is read from the filename extension, so the gate
    precedes every byte read. Returns the original filename."""
    original_name = file.filename or _fallback_name(file.content_type)
    if detect_media_type(mime_for_filename(original_name)) == "audio":
        await require_tier(ctx["user"], "voice")
    return original_name


@router.post("/api/widget/upload")
async def widget_upload(
    file: UploadFile = File(...),
    ctx: dict = Depends(get_api_key_context),
):
    """Upload ANY supported file from the desktop widget; it lands as a
    reference under the key's bound document.

    # ARCH: the widget rides the SAME import
    dispatcher the MCP import_file tool uses (_import_document,
    is_reference=True, binary_allowed=True) — one funnel for caps, magic
    validation, format dispatch, thumbnails/transcription, and the
    reference_created event. The former audio-only gate is gone; audio still
    transcribes through the dispatcher's binary branch (normalize_audio_upload +
    enqueue_transcription). The response shape {reference_id, status} is
    UNCHANGED — the Rust client deserializes both fields strictly but never
    reads the status VALUE (it polls by id), so audio's status changing from
    'queued' to 'applied' is harmless.

    The reference flags the key owner ONLY when the doc's refs toggle is ON
    (inbox.mark_arrived; refs default OFF — deposits are routine).
    """
    project_id = ctx["project_id"]
    document_id = ctx["scope_root"]

    original_name = await _require_upload_voice_tier(file, ctx)
    data = await _read_capped(file, await _sandbox_path_max_bytes(original_name))
    content, content_base64 = _categorise_upload_bytes(data, original_name)
    result = await _import_document(
        is_reference=True,
        binary_allowed=True,
        filename=original_name,
        content=content,
        content_base64=content_base64,
        title=original_name,
        parent_id=None,
        document_id=document_id,
        project_id=project_id,
        user=ctx["user"],
        scope_root=document_id,
    )
    ref_id = result["reference_id"]
    # The dsh driver's own (internal) key never flags (same rule as the note
    # route and the MCP dispatch hook).
    if ctx.get("internal") is not True:
        await mark_arrived(
            KIND_REF, object_id=ref_id, project_id=project_id,
            document_id=document_id, recipient_id=ctx["user_id"],
        )
    return {"reference_id": ref_id, "status": result["status"]}


async def _read_capped(file: UploadFile, max_bytes: int) -> bytes:
    """Read the multipart part in chunks, refusing it with 413 past max_bytes.

    # WHY: a bare file.read() buffers the whole part before any size check, and
    the dispatcher then holds it again as base64 and decoded bytes — an
    oversized recording would cost several times its size in the web process
    before _import_document's own cap could refuse it. The cap is the same
    extension-derived one the sandbox byte channel applies.
    """
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(AUDIO_CHUNK_SIZE):
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"File too large (max {max_bytes // (1024 * 1024)}MB)",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _fallback_name(mime: str | None) -> str:
    """A filename for a part that shipped none — the extension from its MIME."""
    ext = (mime or "").split("/")[-1] or "bin"
    safe = "".join(ch for ch in ext if ch.isalnum())[:8] or "bin"
    return f"widget-recording.{safe}"


@router.get("/api/widget/info")
async def widget_info(ctx: dict = Depends(get_api_key_context)):
    """Return the key's target project and document names for the settings UI."""
    # INVARIANT: serial reads on the shared Surreal conn — never gather (single WS reader).
    # Why: concurrent queries contend ~10-20x slower; two reads stay cheap serial.
    doc = await fetch_one("documents", ctx["scope_root"])
    project = await fetch_one("projects", ctx["project_id"])
    return {
        "project_id": ctx["project_id"],
        "project_name": project.get("name") if project else None,
        "document_id": ctx["scope_root"],
        "document_title": doc.get("title") if doc else None,
    }


@router.get("/api/widget/status/{reference_id}")
async def widget_status(
    reference_id: str,
    ctx: dict = Depends(get_api_key_context),
):
    """Poll transcription status for a widget-uploaded reference."""
    ref = await fetch_one("documents", reference_id)
    if not ref or not is_ref_row(ref):
        raise HTTPException(status_code=404, detail="Reference not found")
    if ref.get("parent_id") != ctx["scope_root"]:
        raise HTTPException(status_code=403, detail="Reference does not belong to this key's document")

    return {
        "reference_id": reference_id,
        "status": ref.get("processing_status"),
        "content": ref.get("content", "") if ref.get("processing_status") == "ready" else None,
    }


# ─── Batch extract: audio → JSON of config variables, no document ────────────


def _parse_widget_session(raw: str) -> WidgetSession:
    """Parse the `session` form field. 400 (not 422): the caller is an API-key
    utility reading a JSON error body, not a browser form."""
    # 400 not 422: a missing form field lands here too (Form default ""), so a
    # silent field omission is a named client error.
    try:
        data = json.loads(raw) if raw.strip() else None
    except json.JSONDecodeError:
        raise HTTPException(
            status_code=400,
            detail='session must be a JSON object: {"id": "<external session id>"}',
        )
    if not isinstance(data, dict):
        raise HTTPException(
            status_code=400,
            detail='session must be a JSON object: {"id": "<external session id>"}',
        )
    try:
        return WidgetSession.model_validate(data)
    except ValidationError:
        raise HTTPException(
            status_code=400,
            detail="session.id is required and must be a non-empty string",
        )


def _extract_state(ref: dict) -> dict:
    """The reference's file_meta.extract sub-object ({} when absent)."""
    return ((ref.get("file_meta") or {}).get("extract")) or {}


async def _resolve_single_extract_config(reference_id: str, ctx: dict):
    """Exactly ONE agent_configs row on the sandbox document.

    Uses the SAME resolver the editor and MCP use (incl. its require_project_full
    gate on the key-owning user) — 0 rows raises the resolver's own 400. >1 row
    is ambiguous for this surface: the key IS the protocol.
    """
    params_list = await resolve_extractor_params(reference_id, ctx["user"])
    if len(params_list) > 1:
        raise HTTPException(status_code=400, detail=_ONE_CONFIG_DETAIL)
    return params_list[0]


async def _enqueue_widget_extract(params) -> None:
    # Default queue — STT deliberately runs outside STT_CONCURRENCY (the WHY is
    # at the worker registration). Stable job_id collapses a still-running
    # duplicate (arq dedups on the pending job key; keep_result=0 frees it at
    # terminal state).
    await jobs_pool.enqueue(
        "widget_extract_task", params.reference_id,
        source_doc_id=params.source_doc_id,
        config_doc_id=params.config_doc_id,
        target_doc_id=params.target_doc_id,
        project_id=params.project_id,
        title_template=params.title_template,
        model=params.model,
        job_id=f"widget-extract:{params.reference_id}",
    )


async def _init_extract_state(reference_id: str, session: WidgetSession) -> None:
    """The ONE whole-object write of file_meta.extract — immediately after
    save_audio_upload, before anything else exists.

    INVARIANT: every LATER write is a nested field path (SET
    file_meta.extract.status = …). Why: a whole-object SET here after the task
    started would drop session/started_at the earlier writes made; the object
    exists from this point on, so nested merges never error.
    """
    # WHY: the object arrives as a $meta param, never as a SurrealQL object
    # literal — `session` is a protected variable name in SurrealQL and a
    # literal key of that name is rejected ("'session' is a protected variable
    # and cannot be set"). Params are data, not parsed, so the stored KEY keeps
    # the plan's name. started_at is time::now() here AND in the failed-replay
    # reset — one type (datetime) for the field.
    db = await get_db()
    await db.query(
        "UPDATE type::record('documents', $id) SET file_meta.extract = $meta, "
        "file_meta.extract.started_at = time::now()",
        {
            "id": reference_id,
            "meta": {
                "status": "queued",
                "session": session.model_dump(exclude_none=True),
            },
        },
    )


async def _replay_hit_response(existing: dict, ctx: dict, session: WidgetSession) -> dict:
    """Serve an idempotency-key hit: the existing job, reset if it failed.

    A failed job is re-enqueued (the stable arq job_id is freed at terminal
    state, keep_result=0), so one STT outage never burns a session id. A hit
    with NO extract state at all is a crash window between row-create and init
    (or a first POST that 400'd on config resolution) — treated as a fresh
    tail: init (with the REQUEST's session — the row never got one) + resolve
    + enqueue.
    """
    ref_id = extract_id(existing["id"])
    status = _extract_state(existing).get("status")

    if status in ("failed", None):
        params = await _resolve_single_extract_config(ref_id, ctx)
        if status == "failed":
            db = await get_db()
            await db.query(
                "UPDATE type::record('documents', $id) SET "
                "file_meta.extract.status = 'queued', "
                "file_meta.extract.error = NONE, "
                "file_meta.extract.started_at = time::now()",
                {"id": ref_id},
            )
        else:
            await _init_extract_state(ref_id, session)
        await _enqueue_widget_extract(params)
        status = "queued"

    return {"job_id": ref_id, "status": status}


async def _create_extract_job(
    file, mime: str, original_name: str, ctx: dict, sess: WidgetSession, idem: str,
) -> dict:
    """The miss path: save the audio, resolve the ONE config, init state, enqueue."""
    try:
        ref_id, _, _ = await save_audio_upload(
            file, mime, original_name, ctx["project_id"], ctx["scope_root"],
            title=original_name, processing_status="queued",
            created_by=ctx["user_id"],
            created_by_name=(ctx.get("user") or {}).get("name"),
            idempotency_key=idem,
        )
    except Exception:
        loser_hit = await find_reference_by_idempotency_key(ctx["project_id"], idem)
        if loser_hit:
            return await _replay_hit_response(loser_hit, ctx, sess)
        raise

    # Config resolution happens HERE, not in the worker — the key-owning user's
    # require_project_full gate runs in the web process; the worker resolves
    # nothing. A 400 here leaves the audio row (an accepted upload); a replay
    # of the same session id re-runs this tail once the config exists.
    params = await _resolve_single_extract_config(ref_id, ctx)

    await _init_extract_state(ref_id, sess)
    await _enqueue_widget_extract(params)
    return {"job_id": ref_id, "status": "queued"}


@router.post("/api/widget/extract")
async def widget_extract(
    file: UploadFile = File(...),
    session: str = Form(""),
    ctx: dict = Depends(get_api_key_context),
):
    """Upload one recording under a widget key; receive a job that turns it into
    the config's variables as JSON — no document is created.

    `session` is a JSON form field: {"id": "<external session id>"}. The
    session id is the idempotency key: a replay returns the SAME job (reset +
    re-enqueued if that job failed).

    # see SYSTEM: capability-tiers — 'ai' gate (ai ⊃ voice: the extraction runs a
    # model on the transcript). Principal = the widget key owner.
    """
    await require_tier(ctx["user"], "ai")
    sess = _parse_widget_session(session)

    mime = file.content_type or mimetypes.guess_type(file.filename or "")[0] or ""
    if mime not in AUDIO_MIMES:
        logger.warning("Widget extract rejected — unsupported MIME: %s", mime)
        raise HTTPException(status_code=400, detail=f"Only audio files accepted, got: {mime}")

    project_id = ctx["project_id"]
    # WHY project-scoped key: idx_documents_idem is UNIQUE over the BARE field,
    # so a key without the project would let two clinics sharing a session id
    # collide into a 500 (the lookup is project-scoped, the index is not).
    idem = f"widget-extract:{project_id}:{sess.id}"

    # ARCH: SELECT-before-create replay guard (the files.py pattern in full);
    # the unique index backs the simultaneous window, _create_extract_job's
    # catch-arm serves the race loser.
    existing = await find_reference_by_idempotency_key(project_id, idem)
    if existing:
        return await _replay_hit_response(existing, ctx, sess)

    original_name = file.filename or f"widget-recording.{mime.split('/')[-1]}"
    return await _create_extract_job(file, mime, original_name, ctx, sess, idem)


async def _owned_job(job_id: str, ctx: dict) -> dict:
    """The job's reference row, if it lives under this key's document.

    404 — not a reference; 403 — a reference of another document.
    """
    ref = await fetch_one("documents", job_id)
    if not ref or not is_ref_row(ref):
        raise HTTPException(status_code=404, detail="Job not found")
    if ref.get("parent_id") != ctx["scope_root"]:
        raise HTTPException(
            status_code=403,
            detail="Reference does not belong to this key's document",
        )
    return ref


@router.get("/api/widget/extract/{job_id}")
async def widget_extract_status(
    job_id: str,
    ctx: dict = Depends(get_api_key_context),
):
    """Poll a widget-extract job. `variables`, `field_status` and `trace` are
    null unless status == done (and for jobs finished before they existed)."""
    state = _extract_state(await _owned_job(job_id, ctx))
    status = state.get("status")
    done = status == "done"
    return {
        "job_id": job_id,
        "status": status,
        "variables": state.get("variables") if done else None,
        "field_status": state.get("field_status") if done else None,
        "trace": state.get("trace") if done else None,
        "transcript_ref": job_id,
        "error": state.get("error"),
    }


@router.post("/api/widget/extract/{job_id}/feedback")
async def widget_extract_feedback(
    job_id: str,
    body: Any = Body(...),
    ctx: dict = Depends(get_api_key_context),
):
    """Store the doctor-approved variables beside a done job's result.

    Stored verbatim; a repeat replaces the previous copy. Nothing is compared or
    classified on receipt: the benchmark reviews the accumulated triples later.
    """
    # WHY: hand-validated, not a pydantic model — the partner contract names 400
    # for a malformed body (as for `session`), and a model would answer 422.
    variables = body.get("variables") if isinstance(body, dict) else None
    if not isinstance(variables, dict):
        raise HTTPException(
            status_code=400,
            detail='body must be a JSON object: {"variables": {...}}',
        )
    state = _extract_state(await _owned_job(job_id, ctx))
    if state.get("status") != "done":
        raise HTTPException(status_code=409, detail="Feedback is accepted only for a done job")
    size = len(json.dumps(variables, ensure_ascii=False).encode())
    if size > MAX_WIDGET_FEEDBACK_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Feedback too large (max {MAX_WIDGET_FEEDBACK_BYTES} bytes)",
        )
    db = await get_db()
    await db.query(
        "UPDATE type::record('documents', $id) SET "
        "file_meta.extract.feedback = { variables: $vars, received_at: time::now() }",
        {"id": job_id, "vars": variables},
    )
    return {"job_id": job_id, "feedback": "stored"}


@router.get("/api/widget/schema")
async def widget_schema(ctx: dict = Depends(get_api_key_context)):
    """The key's protocol shape: every key a done job's `variables` can carry,
    with its source and, for variables, kind/options/default."""
    rows = await extractor_config_rows(ctx["scope_root"], ctx["project_id"], ctx["user"])
    if len(rows) > 1:
        raise HTTPException(status_code=400, detail=_ONE_CONFIG_DETAIL)
    config_doc_id = extract_id(rows[0].get("config_doc_id"))
    doc = await fetch_one("documents", ctx["scope_root"])
    config_doc = await fetch_one("documents", config_doc_id)
    if not config_doc:
        raise HTTPException(status_code=400, detail="Agent config document not found")
    child_rows = await fetch_child_rows(config_doc_id)
    return {
        "document_id": ctx["scope_root"],
        "document_title": doc.get("title") if doc else None,
        "config_version": config_version(config_doc, child_rows),
        "fields": await _schema_fields(config_doc_id, child_rows),
    }


async def _schema_fields(config_doc_id: str, child_rows: list[dict]) -> list[dict]:
    """variable, calculate and mark entries, in the order the run emits them."""
    (variables, types, calculations, enums, kinds, defaults, _, _, _) = (
        await resolve_variables_sections(config_doc_id, rows=child_rows)
    )
    fields = [
        {"name": name, "source": "variable",
         "kind": kinds.get(name) or types.get(name),
         "options": enums.get(name), "default": defaults.get(name)}
        for name in variables
    ]
    fields += [_bare_field(name, "calculate") for name in calculations]
    # Same binding rule and naming as apply_mark_tables (compute.py): a table
    # named after a variable or calculate: output, with output attributes,
    # emits `<table>_<attr>`.
    ranges = await resolve_ranges_doc(config_doc_id, rows=child_rows)
    bound = {*variables, *calculations}
    fields += [
        _bare_field(f"{table_name}_{attr}", "mark")
        for table_name, table in ranges.items() if table_name in bound
        for attr in mark_table_attr_keys(table)
    ]
    return fields


def _bare_field(name: str, source: str) -> dict:
    return {"name": name, "source": source, "kind": None, "options": None, "default": None}
