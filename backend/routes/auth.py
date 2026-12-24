"""Auth routes — login, logout, current user."""

import asyncio
import logging

import settings
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from model_access import own_group_subject
from password import verify_secret
from project_members_service import group_roster
from rate_limit import (
    check_login_device_rate_limit,
    check_login_email_rate_limit,
    reset_login_device_rate_limit,
    reset_login_email_rate_limit,
)
from security_log import log_security
from surrealdb import AsyncSurreal

# NOTE: `bump_token_version` lives in the top-level auth module (backend/auth.py), not this
# routes/auth.py module. The bare `from auth import ...` resolves to the top-level package.
from auth import (
    bump_token_version,
    get_current_user,
    read_device_nonce,
    set_device_cookie,
    set_session_cookie,
)
from db import extract_id, fetch_one, get_db
from models import LoginRequest, capability_flags

logger = logging.getLogger(__name__)

router = APIRouter()


async def _login_rate_gate(request: Request, email: str) -> tuple[str, str | None]:
    """The login throttler: 429 past the budget; returns (client ip, device
    nonce) — the nonce's presence decides which counter a SUCCESS resets.

    # INVARIANT(security): a client with a valid device cookie for this account is
    # throttled only on its own counter; every other client shares the account's.
    # Why: strangers' failed guesses must never lock the owner's known device out.
    """
    client_ip = request.client.host if request.client else "unknown"
    nonce = read_device_nonce(request, email)
    allowed = (
        await check_login_device_rate_limit(nonce) if nonce
        else await check_login_email_rate_limit(email)
    )
    if not allowed:
        log_security("login_rate_limited", ip=client_ip, tier="device" if nonce else "email")
        raise HTTPException(status_code=429, detail="Too many login attempts. Try again later.")
    return client_ip, nonce


@router.post("/api/auth/login")
async def login(body: LoginRequest, request: Request, response: Response, db: AsyncSurreal = Depends(get_db)):
    """Authenticate user and set httpOnly session cookie."""
    client_ip, nonce = await _login_rate_gate(request, body.email)
    try:
        rows = await db.query(
            "SELECT * FROM users WHERE email = $e AND deleted_at IS NONE LIMIT 1",
            {"e": body.email},
        )
    except Exception:
        logger.error("DB unavailable during login")
        return JSONResponse(status_code=503, content={"detail": "Service temporarily unavailable"})
    user = rows[0] if rows else None
    if not user or not user.get("password_hash"):
        log_security("login_failed", ip=client_ip, reason="unknown_email")
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not await asyncio.to_thread(verify_secret, body.password, user["password_hash"]):
        log_security("login_failed", user_id=extract_id(user["id"]), ip=client_ip, reason="wrong_password")
        raise HTTPException(status_code=401, detail="Invalid credentials")

    # A success resets only the counter this attempt was judged on, then issues
    # a fresh device nonce: a copied cookie stops matching after this sign-in.
    if nonce:
        await reset_login_device_rate_limit(nonce)
    else:
        await reset_login_email_rate_limit(body.email)
    user_id = extract_id(user["id"])
    tv = user.get("token_version") or 0
    # ARCH: capability flags (same shape as /me) + the tier axis ride the
    # login payload — the UI gates on flags straight after login, never on
    # role/tier strings in TSX. A pre-migration NONE tier lands as 'ai'.
    payload = {
        "user_id": user_id, "name": user["name"],
        "email": user.get("email", ""), "role": user["role"],
        "tier": user.get("tier") or "ai",
        **capability_flags(user["role"], user.get("tier")),
    }
    # The caller's own group subject (roster invite picker, same shape as /me)
    # — from the just-fetched row, so a group move lands on the next login.
    payload["group_subject"] = own_group_subject(user_id, user["role"], user.get("moderator_id"))
    set_session_cookie(request, response, user_id, user["name"], user.get("email", ""), user["role"], token_version=tv)
    set_device_cookie(request, response, body.email)
    log_security("login_success", user_id=user_id, ip=client_ip)
    return payload


@router.post("/api/auth/logout")
async def logout(request: Request, response: Response):
    """Clear the session cookie and invalidate the user's token version server-side.

    # INVARIANT(security): logout must be server-enforced, not cookie-only. Why: deleting only the
    # client cookie leaves a stolen cookie valid server-side for up to JWT TTL (14 days) +
    # the 60s token_version cache. bump_token_version() fans the invalidation to every
    # replica via the event_bus, so a reused stolen cookie is rejected on the next request.
    """
    cookie = request.cookies.get("lore_session")
    if cookie:
        try:
            user = await get_current_user(request=request, lore_session=cookie)
            await bump_token_version(user["user_id"])
        except HTTPException as exc:
            # Expired/invalid cookie — nothing to invalidate, still clear client-side.
            if exc.status_code != 401:
                raise
        except Exception as exc:
            logger.error("Request refused: logout could not bump the token version", exc_info=True)
            raise HTTPException(status_code=503, detail="Logout failed, the session is still active") from exc
    # WHY the device cookie stays: it marks a device, not a session.
    response.delete_cookie(key="lore_session", samesite="lax")
    return {"success": True}


@router.get("/api/auth/me")
async def me(request: Request, response: Response, user: dict = Depends(get_current_user), db: AsyncSurreal = Depends(get_db)):
    """Return current authenticated user info with has_pin flag.

    Sliding window: re-issues the session cookie on every call, pushing
    the expiration 14 days from now so active users are never logged out.
    """
    try:
        rows = await db.query(
            "SELECT pin_hash, token_version, role, moderator_id, tier, locked_doc_ids "
            "FROM type::record('users', $id)",
            {"id": user["user_id"]},
        )
        db_user = rows[0] if rows else {}
        user["has_pin"] = bool(db_user and db_user.get("pin_hash"))
        # Page PIN lock (SYSTEM: page-lock): ALWAYS a list (NONE = no locks) —
        # the frontend types it string[], never string[] | null.
        user["locked_doc_ids"] = list(db_user.get("locked_doc_ids") or []) if db_user else []
        # Page PIN lock grace (same SYSTEM): LIVE settings read, so an admin
        # change lands on the next /me probe. Deliberately NOT on the
        # login/register payloads — absent grace on the client means the
        # fail-safe immediate PIN re-lock.
        user["page_lock_grace_s"] = await settings.get("PAGE_LOCK_GRACE_S")
        # Artifact Source-view byte cap (see SYSTEM: artifact-serve): the
        # human writer's refusal ceiling, read through the module at call
        # time so the ONE owner (and a test pin) is authoritative. A LIVE
        # settings read — an admin change lands on the next /me probe, the
        # same posture as page_lock_grace_s above.
        import artifacts

        user["artifact_max_bytes"] = await artifacts.artifact_max_bytes()
        tv = (db_user.get("token_version") or 0) if db_user else 0
        # ARCH: /me answers with the DB role (fresh even when the JWT claim is
        # stale — a role flip takes effect without re-login), and with capability
        # flags so the frontend never compares role strings in TSX. Same
        # freshness for the tier: a downgrade flips can_voice/can_ai on the
        # next /me, without re-login.
        if db_user and db_user.get("role"):
            user["role"] = db_user["role"]
        user["tier"] = (db_user.get("tier") if db_user else None) or "ai"
        user.update(capability_flags(user.get("role"), user.get("tier")))
        # Same freshness for the group pointer: moderator_id is re-read here, so
        # a group move lands on the next /me, not at token expiry.
        user["group_subject"] = own_group_subject(
            user["user_id"], user.get("role"), db_user.get("moderator_id"),
        )
    except Exception:
        logger.error("DB unavailable during /me for user %s", user["user_id"])
        return JSONResponse(status_code=503, content={"detail": "Service temporarily unavailable"})
    set_session_cookie(request, response, user["user_id"], user["name"], user.get("email", ""), user.get("role", "user"), token_version=tv)
    return user


@router.get("/api/me/group-roster")
async def my_group_roster(
    user: dict = Depends(get_current_user), db: AsyncSurreal = Depends(get_db),
):
    """The caller's moderator group as [{user_id, name, email}] — the invite
    picker's data source (a group-bound owner invites roster emails only,
    require_group_scoped_invite). [] for an admin or a user without a group;
    active rows only.

    # INVARIANT(security): the roster relaxes anti-enumeration INSIDE the
    # group only. Why: every listed account shares the caller's moderator —
    # the same surface the group's admin panel already shows them — while a
    # no-group or admin caller learns nothing (empty list, no oracle).
    """
    row = await fetch_one("users", user["user_id"])
    if not row:
        return []
    return await group_roster(
        db, user_id=user["user_id"],
        role=row.get("role"), moderator_id=row.get("moderator_id"),
    )
