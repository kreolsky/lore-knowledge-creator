"""API key routes — CRUD + Bearer auth dependency for widget."""
# ARCH: Document-scoped Bearer tokens — widget/external access without session cookies.

from datetime import datetime, timedelta, timezone
from uuid import uuid4

# api_key_auth is a leaf module
# (stdlib + db/deps/rate_limit only), so importing it eagerly is cheap and
# cycle-free — no reason to keep the route module's per-call lazy import.
from api_key_auth import mint_token, resolve_api_key
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from surrealdb import AsyncSurreal

from access import (
    require_document_full,
    require_project_full,
    require_project_owner,
)
from auth import get_current_user
from db import (
    create_record,
    extract_id,
    fetch_one,
    get_db,
    soft_delete,
)
from models import ApiKeyResponse, CreateApiKey, UpdateApiKey
from routes._guards import guard_row

router = APIRouter()


async def _require_own_key(key_id: str, user: dict) -> dict:
    """Fetch API key and verify ownership. Raises 404/403."""
    key = await guard_row("api_keys", key_id, not_found="API key not found")
    if key["user_id"] != user["user_id"]:
        raise HTTPException(status_code=403, detail="Not your API key")
    return key


def _require_agent_capability(field: str, why: str, capabilities: list[str]) -> None:
    """422 for a switch that means nothing without the agent capability."""
    if "agent" not in capabilities:
        raise HTTPException(
            status_code=422,
            detail=f"{field} requires the 'agent' capability ({why}, unused on the widget surface)",
        )


def _key_response(row: dict) -> dict:
    """One key row as the API shows it.

    # INVARIANT(security): a stored row leaves this module only through here.
    # Why: the row carries token_hash, and a whole-row answer hands it to the browser.
    """
    return ApiKeyResponse(
        key_id=extract_id(row["id"]),
        label=row.get("label", ""),
        document_id=row["document_id"],
        capabilities=row.get("capabilities") or [],
        auto_apply=bool(row.get("auto_apply")),
        project_skills=row.get("project_skills") is True,
        created_at=str(row.get("created_at", "")),
        last_used_at=str(row["last_used_at"]) if row.get("last_used_at") else None,
        expires_at=str(row["expires_at"]) if row.get("expires_at") else None,
    ).model_dump()


async def get_api_key_context(authorization: str = Header(...)) -> dict:
    """Authenticate via Bearer API key token (widget surface).

    # ARCH (plan "glimmering-knitting-pebble"): delegates to the unified
    # `resolve_api_key` shared with the agent surface — the capability gate
    # (require='widget') and per-surface liveness live there, not here.
    """
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Invalid authorization header")
    token = authorization[7:]

    return await resolve_api_key(token, require="widget")


@router.get("/api/api-keys")
async def list_api_keys(
    document_id: str = Query(...),
    user: dict = Depends(get_current_user),
    db: AsyncSurreal = Depends(get_db),
):
    """List active API keys for current user and document."""
    await guard_row("documents", document_id, not_found="Document not found")
    await require_document_full(document_id, user)

    # INVARIANT(security): internal (agent-minted) keys never appear in user-facing lists —
    # Why: they are infrastructure credentials, not user-managed keys.
    rows = await db.query(
        "SELECT id, label, document_id, capabilities, auto_apply, project_skills, "
        "created_at, last_used_at, expires_at FROM api_keys "
        "WHERE user_id = $uid AND document_id = $did AND internal = false "
        "AND deleted_at IS NONE ORDER BY created_at DESC",
        {"uid": user["user_id"], "did": document_id},
    )
    return [_key_response(r) for r in (rows or [])]


@router.post("/api/api-keys")
async def create_api_key(
    body: CreateApiKey,
    user: dict = Depends(get_current_user),
):
    """Mint ONE key row for a document — the single issuance surface for every
    capability mix (plan "glimmering-knitting-pebble"). Returns the raw
    plaintext token once; any packaging (the widget's base64 {url, token}
    envelope) happens client-side at copy time.

    Gate asymmetry: widget-only needs doc-full; any agent capability needs project-full (the key opens a whole subtree).

    # ARCH (plan "mcp-gateway-debt-paydown", Decision 5): auto_apply is the MCP
    # gateway's per-key WRITE ceiling — it is meaningless without the agent
    # capability. A widget-only key with auto_apply=True is REJECTED with 422 here,
    # not silently dropped: silent normalization would mask a client bug (asking
    # for auto-write on a surface that cannot write). No-silent-degradation, applied
    # to the API contract.
    """
    if body.auto_apply:
        _require_agent_capability(
            "auto_apply", "it is the MCP gateway's per-key write ceiling", body.capabilities,
        )
    if body.project_skills:
        _require_agent_capability(
            "project_skills", "skills are served over MCP", body.capabilities,
        )

    doc = await guard_row("documents", body.document_id, not_found="Document not found")
    await require_document_full(body.document_id, user)

    # Operator ruling (plan "project-index-as-project-face"): ANY key on the
    # project's index doc — widget or agent — is owner-only. Why: the index is
    # the project's face and its scope is the whole project (minus the system
    # and help subtrees), a volume only the owner may delegate.
    if doc.get("is_index"):
        project = await fetch_one("projects", doc["project_id"])
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        await require_project_owner(project, user)

    if "agent" in body.capabilities:
        await require_project_full(doc["project_id"], user)
        # The system brain is never a user scope: an is_system doc cannot be an
        # agent subtree root.
        if doc.get("is_system"):
            raise HTTPException(
                status_code=422,
                detail="A system document cannot be a subtree scope root",
            )

    token, token_hash = mint_token()
    key_id = str(uuid4())

    data: dict = {
        "user_id": user["user_id"],
        "project_id": doc["project_id"],
        "document_id": body.document_id,
        "token_hash": token_hash,
        "label": body.label,
        "capabilities": body.capabilities,
        "auto_apply": body.auto_apply,
        "project_skills": body.project_skills,
    }
    expires_at_str: str | None = None
    if body.expires_in_days is not None:
        exp = datetime.now(timezone.utc) + timedelta(days=body.expires_in_days)
        data["expires_at"] = exp  # SurrealDB SDK accepts native datetime objects
        expires_at_str = exp.isoformat()

    record = await create_record("api_keys", key_id, data)

    result = ApiKeyResponse(
        key_id=key_id,
        label=body.label,
        document_id=body.document_id,
        capabilities=body.capabilities,
        auto_apply=body.auto_apply,
        project_skills=body.project_skills,
        created_at=str(record.get("created_at", "")),
        last_used_at=None,
        expires_at=expires_at_str,
    ).model_dump()
    result["token"] = token
    return result


@router.patch("/api/api-keys/{key_id}")
async def update_api_key(
    key_id: str,
    body: UpdateApiKey,
    user: dict = Depends(get_current_user),
    conn: AsyncSurreal = Depends(get_db),
):
    """Rename a key or switch its project skills (own keys only)."""
    key = await _require_own_key(key_id, user)
    if body.project_skills:
        _require_agent_capability(
            "project_skills", "skills are served over MCP", key.get("capabilities") or [],
        )
        # INVARIANT(security): turning the switch on needs project-full, as minting an
        # agent key does; turning it off needs only the key.
        # Why: it hands out documents outside the key's subtree, and the owner may
        # have lost full access since the key was minted.
        await require_project_full(key["project_id"], user)
    changes = body.model_dump(exclude_none=True)
    await conn.query(
        "UPDATE type::record('api_keys', $id) MERGE $changes",
        {"id": key_id, "changes": changes},
    )
    return _key_response({**key, **changes})


@router.delete("/api/api-keys/{key_id}")
async def delete_api_key(
    key_id: str,
    user: dict = Depends(get_current_user),
):
    """Soft-delete an API key (own keys only)."""
    await _require_own_key(key_id, user)
    await soft_delete("api_keys", key_id)
    return {"success": True}
