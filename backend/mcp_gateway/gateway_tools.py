"""MCP gateway-only tool handlers — init, preview_extractor, get_file,
get_artifact_source, upload_artifact, attach_file, reprocess_file (the tools
that exist ONLY on the gateway surface).

# Gateway-only tool implementations. see SYSTEM: mcp-gateway.

# ARCH: these are REGISTRY entries
# (agent_tools.entries_gateway — surfaces={"mcp"}, request_model None); the
# registry names each per-tool handler below and mcp_gateway's adapter calls it
# as handler(args, ctx). The former dispatch_gateway_only name-router is gone —
# routing lives in the ONE registry, not in a gateway-local chain.
# The signed-URL token transports this module's file tools mint against live in
# mcp_gateway/upload.py + download.py.
# Import DAG is one-way: mcp_gateway → routes.* / files_service / pipeline.*,
# NEVER the reverse.

# INVARIANT: every dispatch path operates under `ctx` (the authenticated agent
# context); write-by-effect tools re-run dispatch._require_writable at mint.
# Why: the agent must never exceed the owning user's rights — auth is per-call,
# and minting IS the write for attach_file/reprocess_file (their tokens act
# without a key), so they take the same binary-key-model gate as the mutating
# Tool-API tools.
"""
from __future__ import annotations

import asyncio
import hashlib

import settings
from agent.doc_state import resolve_live_doc_state
from agent.history_executors import gated_target
from agent.tool_api_surface import STALE_BASE_DETAIL
from artifacts import (
    artifact_enabled,
    artifact_max_bytes,
    assert_artifact_creatable,
    is_artifact_row,
)
from documents.service import assert_parent_valid
from fastapi import HTTPException
from share_guard import refuse_under_system_root
from tiers import require_tier, require_voice_for_audio_ref
from titles import refuse_long_title

from access import require_full_project_access
from mcp_gateway.dispatch import _require_writable
from mcp_gateway.download import mint_artifact_source_token
from mcp_gateway.skills import SKILL_FILE, resolve_mcp_skills
from mcp_gateway.upload import MCP_UPLOAD_ROUTE_PREFIX, mint_artifact_upload_token
from models import is_ref_row
from scope import (
    gate_mutation_target,
    reject_memory_parent,
    require_doc_in_scope,
    resolve_scoped_parent,
)

# Concrete MIME for an upload kind when `mime_for_filename` comes up empty (the
# stdlib mimetypes DB lacks .docx in the slim container image). Used only to keep
# the token well-formed; the real type is confirmed by validate_magic at redeem.
_MIME_FOR_KIND: dict[str, str] = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "markdown": "text/markdown",
    "audio": "audio/mpeg",
    "image": "image/png",
}


def _poll_after_s(kind: str, max_mb: int) -> int:
    """Coarse 'first poll after N seconds' heuristic from media type + size cap.

    NOT a promise — it just turns blind polling into bounded polling. Audio
    transcription is the slow path; docx conversion is fast; images have no derived
    text at all (the agent learns 'nothing to wait for' from processing_status=null)."""
    if kind == "audio":
        return 30 if max_mb <= 50 else 120
    if kind == "docx":
        return 15
    return 5

# Concurrency cap for the extractor dry-run (preview_extractor). A single local-LLM
# run is ~50-70s and the model serves one request at a time, so N concurrent
# preview_extractor calls would hold N web connections while stacked on the serial
# LLM queue. The semaphore mirrors the LLM's own single-queue: concurrent callers
# serialize instead of piling up. A count-based per-key rate limit is
# intentionally NOT applied here — the benchmark legitimately runs many refs
# serially (21+), which a count cap would reject; the concurrency cap removes the
# real DoS vector (connection/queue pile-up) without breaking that use.
_extractor_concurrency = asyncio.Semaphore(1)


async def tool_init(_args: dict, ctx: dict) -> dict:
    """Registry handler for `init` — the bootstrap package assembler (the
    uniform (args, ctx) gateway-handler shape; init takes no arguments)."""
    from mcp_gateway.bootstrap import build_init_package

    return await build_init_package(ctx)


async def tool_get_skill(args: dict, ctx: dict) -> dict:
    """Registry handler for `get_skill` — the bytes `resources/read` serves, for a
    client without skill support. One 404 for "no such" and "not for this key"."""
    skill = (await resolve_mcp_skills(ctx)).get(str(args.get("name") or ""))
    path = str(args.get("file") or SKILL_FILE)
    if skill is None or path not in skill.files:
        raise HTTPException(status_code=404, detail="Unknown skill or file; `init` lists the skills")
    return {
        "name": skill.name, "file": path, "content": skill.files[path],
        "files": [p for p in skill.files if p != SKILL_FILE],
    }


async def _authorize_upload_mint(document_id: str, ctx: dict) -> None:
    """Run every AUTHORIZATION check the upload mint depends on. Raises, never returns
    a decision (arg shape is the caller's job).

    # INVARIANT(security): EVERY authorization decision for a signed upload happens
    # HERE, at mint time. Why: the redeem route has no key to check, so anything it
    # could still decide would be decided by whoever holds the URL — therefore the
    # full chain (read-write key, project match, host document exists, full project
    # access, subtree scope) must run NOW, under the per-call Bearer key, and the
    # caller freezes the outcome into the token's claims. Mirrors the download tool,
    # which likewise binds authorization at mint. Kept as ONE function so the chain
    # cannot be partially applied by a future second mint path.
    """
    from access import require_full_project_access
    from db import fetch_one
    from mcp_gateway.dispatch import _require_writable
    from scope import require_doc_in_scope

    # A read-only key must not mint: minting IS the write here, because the redeem
    # route accepts the token alone. Same gate dispatch_tool applies to every
    # entry the registry declares mutating.
    _require_writable(ctx)

    # Host document: uniform 404 on cross-project (no existence oracle), the same
    # shape resolve_reference_file returns for a foreign reference.
    host = await fetch_one("documents", document_id)
    if not host or host.get("project_id") != ctx["project_id"] or host.get("deleted_at"):
        raise HTTPException(status_code=404, detail="Document not found")
    # A file attaches to a
    # DOCUMENT, not to another attached node. Why refused at mint: the schema event
    # documents_parent_check (surreal/schema.surql) forbids a reference from being a
    # parent, so a redeem against a reference host 500s at create_record AFTER the
    # client streamed the whole file — and save_upload writes bytes BEFORE the
    # insert, so each attempt orphans a directory nothing reaps. Checking here (mint,
    # under the per-call Bearer key) refuses before a URL is ever handed out.
    # Reachability is not theoretical: read_document returns references[], so an
    # agent routinely holds reference-node ids that look exactly like host ids. The
    # message names the fix in the surface's own vocabulary (it deliberately dropped
    # the word "reference"), NOT the schema event's internal text — an agent reading
    # "Reference documents cannot be parents" has nothing actionable.
    if is_ref_row(host):
        raise HTTPException(
            status_code=400,
            detail="A file attaches to a document, not to another attached node — "
                   "pass the host document's id as attach_to",
        )
    await require_full_project_access(ctx["project_id"], ctx["user"], "create")
    await require_doc_in_scope(ctx.get("scope_root"), document_id)
    await refuse_under_system_root(document_id, ctx["project_id"], "attach_file")


async def _dispatch_attach_file(args: dict, ctx: dict) -> dict:
    """Mint a short-lived signed URL the client POSTs a file to — the ONE byte
    channel: no tool accepts bytes as an argument at any size, and every format
    goes through this one channel, always as a URL. Authorization: see _authorize_upload_mint's
    INVARIANT. Token model + jti replay-safety: see mcp_gateway/upload.py.
    """
    from mcp_gateway.upload import mint_upload_token

    filename, attach_to, mime, kind, max_mb = await _resolve_attach_inputs(args)
    await _authorize_upload_mint(attach_to, ctx)

    title = str(args.get("title") or "").strip()
    refuse_long_title(
        title, action="attach_file", target=attach_to,
        remedy="Nothing was attached. Send a short name, or omit title to use the file name.",
    )
    title = title or filename
    token, expires_iso, _jti = await mint_upload_token(
        project_id=ctx["project_id"], document_id=attach_to, filename=filename,
        title=title, mime=mime, user_id=ctx["user_id"],
        # S1: the redeem route has no key — the making key's label rides the token
        # (authorization-bound facts are frozen at mint, scope included).
        agent_label=ctx.get("key_label"),
        # the dsh driver's own key never flags.
        internal=ctx.get("internal") is True,
    )
    return await _build_attach_response(filename, attach_to, kind, max_mb, token, expires_iso, ctx)


async def _resolve_attach_inputs(args: dict):
    """Validate filename + attach_to and decide the media branch from the extension
    NOW (audio/image/docx/markdown), so an unsupported type fails before the
    client streams anything to a URL that would 400 at the end."""
    from files_util import classify_upload_kind, mime_for_filename

    filename = str(args.get("filename", "")).strip()
    attach_to = str(args.get("attach_to", "")).strip()
    if not filename:
        raise HTTPException(status_code=400, detail="filename is required")
    if not attach_to:
        raise HTTPException(
            status_code=400,
            detail="attach_to is required — a file node attaches to a host document",
        )

    mime = mime_for_filename(filename)
    kind, max_mb = await classify_upload_kind(filename, mime)
    if kind is None:
        raise HTTPException(status_code=400, detail=f"Unsupported file type: {mime or filename}.")
    # `mime_for_filename` can return "" (mimetypes lacks some extensions, e.g. .docx
    # in the container) — but verify_upload_token REQUIRES a non-empty mime, and the
    # magic check at redeem keys off it. Derive a concrete mime from the kind when the
    # sniffer came up empty, so the token is well-formed for every accepted format.
    if not mime:
        mime = _MIME_FOR_KIND[kind]
    return filename, attach_to, mime, kind, max_mb


async def _build_attach_response(filename: str, attach_to: str, kind: str, max_mb: int,
                                  token: str, expires_iso: str, ctx: dict) -> dict:
    """Assemble the mint response.

    # The node id is born at REDEEM, not here, so the mint
    # echoes `attach_to` (the host) and NEVER `document_id` (which appears only in
    # the redeem response). The URL is ABSOLUTE (scheme+host from forwarded headers in
    # ctx["base_url"]); a relative `path` sibling lets a client that knows better
    # ignore `url`. `example` is executable as-written and its stdout IS the redeem JSON.
    """
    import settings

    from mcp_gateway.upload import MCP_UPLOAD_ROUTE_PREFIX

    # Echoes the TTL the mint just used, read through settings so the response
    # never disagrees with the token's own exp.
    ttl = await settings.get("MCP_UPLOAD_TOKEN_TTL_S")
    path = MCP_UPLOAD_ROUTE_PREFIX + token
    base = ctx.get("base_url") or ""
    url = base + path if base else path
    example = f'curl -X POST "{url}" -F "file=@{filename}"'
    return {
        "url": url,
        "path": path,
        "method": "POST",
        "field_name": "file",
        "filename": filename,
        "attach_to": attach_to,
        "accepted": True,
        "max_size_mb": max_mb,
        "expires_in_s": ttl,
        "expires_at": expires_iso,
        "poll_after_s": _poll_after_s(kind, max_mb),
        "example": example,
    }


async def _dispatch_get_file(args: dict, ctx: dict) -> dict:
    """Mint a short-lived signed URL to download a node's stored original file:
    an absolute url, symmetric with attach_file — a URL, never bytes.

    Runs under per-call Bearer auth: resolve_reference_file verifies the agent key's
    project owns the node (uniform 404 on a cross-project id) BEFORE minting, so a
    bad id 404s immediately rather than producing a dead URL. The serve route is
    UNAUTHENTICATED: the signed JWT {ref_id, exp} is the authorization, and it
    re-resolves the file by ref_id alone (project_id=None — the token already bound it).

    # INVARIANT (security): the token authorizes exactly one ref_id and expires; it
    # is not a session and grants nothing else.
    # Why: the TTL, the single-ref_id binding and the required `exp` are what keep
    # the URL from becoming a general file oracle — none of the three is optional.
    """
    from files_service import resolve_reference_file

    from mcp_gateway.download import mint_download_token

    document_id = str(args.get("document_id", "")).strip()
    if not document_id:
        raise HTTPException(status_code=400, detail="document_id is required")
    # Verify ownership + resolve the stored name (a 404 here is the honest signal;
    # minting a URL for a missing/fileless node would just 404 on fetch).
    _abs, _mime, safe_name = await resolve_reference_file(
        ref_id=document_id, project_id=ctx["project_id"],
    )
    # WHY (security): confine to the agent KEY's subtree scope, like every
    # other node-access tool. Without it a subtree-scoped key could download a binary
    # from OUTSIDE its subtree but inside the project — an intra-project scope escape.
    from scope import require_doc_in_scope

    await require_doc_in_scope(ctx.get("scope_root"), document_id)
    token, expires_iso = await mint_download_token(document_id)
    path = f"/api/mcp/download/{token}"
    base = ctx.get("base_url") or ""
    url = base + path if base else path
    return {
        "document_id": document_id,
        "url": url,
        "filename": str(args.get("filename") or "") or safe_name,
        "expires_at": expires_iso,
    }


async def _dispatch_get_artifact_source(args: dict, ctx: dict) -> dict:
    """Mint a short-lived signed URL to the WHOLE source of one html page —
    the pull half of the external agent's page loop (pull → edit locally →
    upload). A URL, never the source as a tool result: a page is up to the
    page cap, far past what a tool answer should carry.

    Gates are read_document's (gated_target: RBAC + scope + page lock), so a
    read-only key may pull. The answer's `sha256` is the base the upload later
    names; the URL serves only that body (409 once the page changed).
    """
    document_id = str(args.get("document_id", "")).strip()
    if not document_id:
        raise HTTPException(status_code=400, detail="document_id is required")
    target = await gated_target(
        doc_id=document_id, project_id=ctx["project_id"], user=ctx["user"],
        scope_root=ctx.get("scope_root"),
    )
    if isinstance(target, dict):
        # WHY: routes.tool_api.reads._raise_soft_error's mapping, inlined — a
        # non-route module importing routes.* is the import-shape hard zero.
        err = target["error"]
        raise HTTPException(status_code=404 if "not found" in err else 403, detail=err)
    if not is_artifact_row(target.doc):
        raise HTTPException(
            status_code=422,
            detail="get_artifact_source targets an html page — a markdown "
                   "document is read with read_document",
        )
    live, _ = await resolve_live_doc_state(target.resolved)
    sha256 = hashlib.sha256(live.encode("utf-8")).hexdigest()
    token, expires_iso = await mint_artifact_source_token(target.resolved, sha256)
    path = f"/api/mcp/artifact-source/{token}"
    base = ctx.get("base_url") or ""
    return {
        "document_id": target.resolved,
        "url": base + path if base else path,
        "path": path,
        "sha256": sha256,
        "filename": f"{target.resolved}.html",
        "expires_at": expires_iso,
    }


async def _authorize_artifact_upload(args: dict, ctx: dict) -> dict:
    """Run every decision the upload_artifact URL depends on and return the
    bound target: {document_id, base_sha256} (replace) or {parent_id, title}
    (create). Raises, never returns a refusal.

    # INVARIANT(security): EVERY authorization decision for a page upload
    # happens HERE, at mint (same contract as _authorize_upload_mint).
    # Why: the redeem has no key — whatever it could still decide would be
    # decided by whoever holds the URL. The replace form is also refused here
    # when the page already moved past `base_sha256`, before the file streams.
    """
    _require_writable(ctx)
    if not artifact_enabled():
        raise HTTPException(
            status_code=422,
            detail="artifact hosting is not configured — html pages "
                   "cannot be created on this instance",
        )
    await require_full_project_access(ctx["project_id"], ctx["user"], "create")
    document_id = str(args.get("document_id") or "").strip()
    # The create form is chosen by presence (an explicit null parent_id is a
    # create that assert_artifact_creatable refuses by name, 422).
    creating = "parent_id" in args or "title" in args
    if bool(document_id) == creating:
        raise HTTPException(status_code=400, detail=(
            "pass EITHER document_id + base_sha256 (replace an existing page) OR "
            "parent_id + title (create a new page under parent_id)"
        ))
    if document_id:
        return await _authorize_artifact_replace(document_id, args, ctx)
    return await _authorize_artifact_create(str(args.get("parent_id") or "").strip(), args, ctx)


async def _authorize_artifact_replace(document_id: str, args: dict, ctx: dict) -> dict:
    """Replace form: the target is a writable html page in scope, outside the
    system root, still at the base the agent pulled."""
    row, _access = await gate_mutation_target(
        user=ctx["user"], doc_id=document_id, project_id=ctx["project_id"],
        scope_root=ctx.get("scope_root"),
    )
    if not is_artifact_row(row):
        raise HTTPException(
            status_code=422,
            detail="upload_artifact targets an html page — a markdown document "
                   "is edited with edit_document",
        )
    await refuse_under_system_root(document_id, ctx["project_id"], "upload_artifact")
    base = str(args.get("base_sha256") or "")
    if len(base) != 64 or any(c not in "0123456789abcdef" for c in base):
        raise HTTPException(status_code=422, detail=(
            "base_sha256 must be the 64 lowercase hex `sha256` get_artifact_source "
            "answered for this page"
        ))
    live, _ = await resolve_live_doc_state(document_id)
    if hashlib.sha256(live.encode("utf-8")).hexdigest() != base:
        raise HTTPException(status_code=409, detail=STALE_BASE_DETAIL)
    return {"document_id": document_id, "base_sha256": base}


async def _authorize_artifact_create(parent_id: str, args: dict, ctx: dict) -> dict:
    """Create form: the parent can take a new page — the create_document
    chain (routes/tool_api/creates.py) minus the apply-mode resolution, which
    MCP forces to auto."""
    title = str(args.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="title is required to create a page")
    refuse_long_title(
        title, action="upload_artifact", target=parent_id,
        remedy="Nothing was created. Send a short name in title; the page itself goes in the file.",
    )
    assert_artifact_creatable(parent_id, False)
    parent = resolve_scoped_parent(ctx.get("scope_root"), parent_id)
    await require_doc_in_scope(ctx.get("scope_root"), parent)
    await assert_parent_valid(parent, ctx["project_id"], for_reference=False)
    await reject_memory_parent(parent, ctx["project_id"])
    await refuse_under_system_root(parent, ctx["project_id"], "upload_artifact")
    return {"parent_id": parent, "title": title}


async def _dispatch_upload_artifact(args: dict, ctx: dict) -> dict:
    """Mint a short-lived signed URL the client POSTs ONE html file to — it
    replaces a page in place (document_id + base_sha256) or creates one under
    parent_id. The bytes take the ONE byte channel, bounded by the page cap,
    never by the /mcp JSON cap. Authorization: _authorize_artifact_upload.
    """
    target = await _authorize_artifact_upload(args, ctx)
    token, expires_iso = await mint_artifact_upload_token(
        project_id=ctx["project_id"], user_id=ctx["user_id"],
        scope_root=ctx.get("scope_root"), internal=ctx.get("internal") is True,
        target=target,
    )
    path = MCP_UPLOAD_ROUTE_PREFIX + token
    base = ctx.get("base_url") or ""
    url = base + path if base else path
    return {
        "url": url,
        "path": path,
        "method": "POST",
        "field_name": "file",
        "max_size_mb": await artifact_max_bytes() // 2**20,
        "expires_in_s": await settings.get("MCP_UPLOAD_TOKEN_TTL_S"),
        "expires_at": expires_iso,
        "example": f'curl -X POST "{url}" -F "file=@index.html"',
    }


def _require_mcp_reprocessable(ref: dict) -> None:
    """The MCP-edge retryable-state gate (see _dispatch_reprocess_file's
    docstring for the WHY: force-auto MCP must not wipe a corrected
    transcript)."""
    status = ref.get("processing_status")
    if status not in ("error", "processing"):
        raise HTTPException(
            status_code=400,
            detail="reprocess_file is only for a node whose processing_status is "
                   "'error' or 'processing' and whose text is empty.",
        )
    if bool((ref.get("content") or "").strip()):
        raise HTTPException(
            status_code=403,
            detail="This node has text that would be wiped; retry it from the "
                   "document's reference panel in the app.",
        )


async def _dispatch_reprocess_file(args: dict, ctx: dict) -> dict:
    """Re-run a node's conversion, gated to the stuck/failed state.

    The shared `_validate_reprocessable` accepts error|ready|processing|queued and is shared
    with the app's REST retry endpoint (an escape hatch). The MCP gate subtracts
    `ready` AND the non-empty-text case: MCP is force-auto with no confirmation tier,
    so an ungated call could destroy a human-corrected transcript irreversibly (binary
    nodes are not covered by the History panel — `_reprocess_reference` wipes content).
    `processing` is INSIDE the gate: a node stuck at processing has no text to wipe, so
    the reason for refusing simply does not apply (a dead worker is the case manual
    retry exists for). The gate leaves ONE real dead end — error + non-empty text — and
    names the human exit verbatim so the agent reports a next action, not a blind retry.

    # WHY: this is an MCP-EDGE check. `_validate_reprocessable` is byte-identical
    # (asserted unchanged by test_d7_shared_validate_reprocessable_is_unchanged).
    # Why: MCP is force-auto (no confirmation tier) — the narrowing stays HERE so the app's REST retry escape hatch stays intact in the shared helper.
    """
    from db import fetch_one
    from mcp_gateway.dispatch import _require_writable
    from scope import require_doc_in_scope

    _require_writable(ctx)
    document_id = str(args.get("document_id", "")).strip()
    if not document_id:
        raise HTTPException(status_code=400, detail="document_id is required")
    ref = await fetch_one("documents", document_id)
    # One uniform 404 for a missing/soft-deleted/non-ref/foreign-project row —
    # no existence oracle across projects (the load_owned_proposal discipline).
    if (
        not ref or ref.get("deleted_at") or not is_ref_row(ref)
        or ref.get("project_id") != ctx["project_id"]
    ):
        raise HTTPException(status_code=404, detail="Document not found")
    await require_doc_in_scope(ctx.get("scope_root"), document_id)
    await refuse_under_system_root(document_id, ctx["project_id"], "reprocess_file")
    await require_voice_for_audio_ref(ref, ctx["user"])
    _require_mcp_reprocessable(ref)
    from files_service import reprocess_reference

    result = await reprocess_reference(document_id, ref, user_id=ctx["user_id"])
    return {"status": "applied", "document_id": document_id, **result}


async def _dispatch_preview_extractor(args: dict, ctx: dict) -> dict:
    """Dry-run the extractor via the SAME resolver the editor uses.

    # ARCH: one resolution path. The tool calls
    # resolve_extractor_params (the helper extracted from run_agent) so the editor
    # and the benchmark can no longer resolve different model/config/source. The
    # flow runs synchronously in the web process (~50s of local LLM) — acceptable
    # for a dev/benchmark tool; the flow is async I/O so it does not block the loop.
    # Gated by the resolver's require_project_full (project-scoped agent key).
    # WHY: this DRY entry point never creates a document / emits —
    # run_extractor_dry is flow-only. Why: a side-effecting dry-run would corrupt the
    # benchmark baseline (spied in test_dry_run_returns_data_without_side_effects).
    # Scope: a property of this dispatcher, NOT of pipelines. A pipeline writes its own
    # output on the wet path — see the module docstring of pipeline.extractor.params.
    # Renamed run_extractor → preview_extractor (dry_run:false is rejected, so
    # the old name promised an action the tool cannot perform).
    """
    from pipeline.extractor.runner import run_extractor_dry

    # see SYSTEM: capability-tiers — 'ai' gate: a dry-run is a real model run.
    # Principal = the key owner (ctx["user"], resolve_key_principal).
    await require_tier(ctx["user"], "ai")
    params_list = await _resolve_extractor_params_list(args, ctx)
    params = _select_extractor_params(params_list, args)

    # Serialize heavy LLM runs (see _extractor_concurrency): the local model serves
    # one request at a time, so concurrent dry-runs queue here rather than pile up.
    async with _extractor_concurrency:
        result = await run_extractor_dry(params)
    # Echo the resolved inputs so a parity check can prove the tool ran the same
    # source/config/target/project/model the editor would have used.
    result["resolved"] = {
        "source_doc_id": params.source_doc_id,
        "config_doc_id": params.config_doc_id,
        "target_doc_id": params.target_doc_id,
        "project_id": params.project_id,
        "model": params.model,
    }
    return result


async def _resolve_extractor_params_list(args: dict, ctx: dict) -> list:
    """Validate inputs, reject wet runs, resolve params via the editor's resolver,
    then confine to the agent KEY's scope (project_id + subtree scope_root).

    # WHY (security): the resolver already carries the COMPLETE launch gate
    # (require_project_full — see the INVARIANT in pipeline.extractor.params). The two
    # checks below are a NARROWING that applies ONLY on this path, where the caller is
    # an agent KEY rather than a user: they bind to the key's project_id AND subtree
    # scope_root, so a project-A key cannot extract from a project-B reference even if
    # the owning user is a member of B. The key's scope is narrower than its owner's
    # membership — that is what these lines close, and nothing more. A surface with no
    # agent key (the agent chat, the editor) needs no equivalent and must not invent one.
    """
    from pipeline.extractor.params import resolve_extractor_params

    from scope import require_doc_in_scope

    reference_id = str(args.get("reference_id", "")).strip()
    if not reference_id:
        raise HTTPException(status_code=400, detail="reference_id is required")
    if args.get("dry_run", True) is False:
        raise HTTPException(
            status_code=400,
            detail="preview_extractor is dry-run only; a real run that creates a "
                   "document uses POST /api/agent-config/run",
        )

    # The resolver carries require_project_full — same gate as the editor. ctx["user"]
    # is the key owner (authenticated per-call by authenticate_agent_token).
    params_list = await resolve_extractor_params(reference_id, ctx["user"])
    if params_list[0].project_id != ctx["project_id"]:
        raise HTTPException(
            status_code=403,
            detail="Reference is outside this agent key's project scope",
        )
    await require_doc_in_scope(ctx.get("scope_root"), reference_id)
    return params_list


def _select_extractor_params(params_list: list, args: dict):
    """Disambiguate to a single config (by config_doc_id, erroring on multiples) and
    apply an optional model override."""
    from dataclasses import replace

    config_doc_id = args.get("config_doc_id")
    if config_doc_id:
        params_list = [p for p in params_list if p.config_doc_id == str(config_doc_id)]
        if not params_list:
            raise HTTPException(
                status_code=404,
                detail=f"No agent config with config_doc_id {config_doc_id} for this reference",
            )
    if len(params_list) > 1:
        raise HTTPException(
            status_code=400,
            detail="Multiple agent configs for this reference; pass config_doc_id to disambiguate",
        )

    params = params_list[0]
    model_override = args.get("model")
    if model_override:
        params = replace(params, model=str(model_override))
    return params


__all__ = ["tool_init"]
