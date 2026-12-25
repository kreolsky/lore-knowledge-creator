"""Session CRUD routes and the session access gates for chat sessions."""
# SYSTEM: chat-sessions — session CRUD, access gating, LLM config inheritance, title pin
# The list-sessions read path (candidate load, ref/title/preview/last-activity
# aggregates, last-message sort, piggyback) lives in `sessions_list`. The CRUD
# handlers here are guard + command: the bodies (inheritance, the wire
# shape) live in `backend/chat_sessions/`. Access gates and the
# harness teardown on delete stay here. Session TITLES are minted by the harness
# titler and relayed as `session/title` (driver.client → driver.persistence
# ._persist_session_title); a PATCH only pins user renames.

import logging

import settings
from chat_sessions.create import create_session_command
from chat_sessions.delete import delete_session_command
from chat_sessions.recall import schedule_chat_index
from chat_sessions.update import update_session_command
from driver.timeline import (
    DriverChildRefused,
    DriverTimelineUnavailable,
    fetch_child_entries,
)
from fastapi import Depends, HTTPException
from json_off_loop import json_response
from surrealdb import AsyncSurreal
from tiers import require_tier

from access import can_write_note, get_document_access, get_project_access
from auth import get_current_user
from db import extract_id, fetch_one, get_db
from models import SessionCreate, SessionUpdate
from routes.chat._router import router
from routes.chat.timeline_attach import log_lineage

logger = logging.getLogger(__name__)


def _assert_agent_full_access(access: str | None) -> None:
    """Single source of the "agent mode requires full project access" policy.

    # ARCH: every AI chat runs the mutating Tool-API surface under the
    # session's standing agent key, so full access is required at CREATE —
    # before any turn can mutate through it.
    """
    if access != "full":
        raise HTTPException(
            status_code=403, detail="Full project access required for agent mode",
        )


async def _validate_reasoning_effort(model: str, effort: str) -> None:
    """400 unless `effort` is in `model`'s advertised reasoning-effort list.

    Single source of the PATCH guard: reads the
    TTL-cached /capabilities map (models_catalog.advertised_effort_levels) —
    the same map the picker renders from, so what the UI offers and what the
    guard accepts cannot drift. None (unknown model / gateway without the
    endpoint / non-reasoning model) rejects every non-null value.
    """
    from routes.chat.models_catalog import advertised_effort_levels

    levels = await advertised_effort_levels(model)
    if levels is None:
        raise HTTPException(
            status_code=400,
            detail=f"Model '{model}' does not advertise reasoning effort levels",
        )
    if effort not in levels:
        raise HTTPException(
            status_code=400,
            detail=(
                f"reasoning_effort '{effort}' is not allowed for model '{model}' "
                f"(allowed: {', '.join(levels)})"
            ),
        )


async def _require_session_access(session_id: str, user: dict) -> dict:
    """Fetch chat session and verify access. Returns session dict.

    AI chats (is_note=false): owner-only AND project member. Returns 404 to
    non-owners and to ex-members (covers "not found", "not yours", and
    "revoked" without leaking session existence).

    Note-chats (is_note=true): visible to any project member with at least
    commentator access. The note-chat is a shared comment thread, not a
    private conversation.
    """
    session = await fetch_one("chat_sessions", session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Chat session not found")
    if session.get("is_note") is True:
        did = session.get("document_id", "")
        access = (
            await get_document_access(did, user)
            if did else await get_project_access(session.get("project_id", ""), user)
        )
        if access is None or access == "readonly":
            raise HTTPException(status_code=404, detail="Chat session not found")
        return session
    if session.get("user_id") != user["user_id"]:
        raise HTTPException(status_code=404, detail="Chat session not found")
    # WHY: re-validate project membership for AI chats on EVERY request. Why: a user
    # removed from a project (or whose access was lowered) must not keep full AI-chat
    # access merely because they still own the session — they could drive
    # completions against documents they can still name. get_project_access reads
    # project_members fresh per
    # request, so this closes the data-exfiltration vector for removed/revoked users.
    # 404 (not 403) mirrors both branches above — avoids leaking session existence.
    access = await get_project_access(session.get("project_id", ""), user)
    if access is None:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return session


@router.get("/sessions/{session_id}/children/{child_id}/entries")
async def get_child_entries(
    session_id: str, child_id: str, user: dict = Depends(get_current_user),
):
    """A subagent child's own run — the driver's replay of its log, read-only.

    The ACL has two layers: `_require_session_access` proves the caller may
    read the PARENT chat (owner + project member, 404 otherwise), and the
    driver proves the child is cataloged in THAT parent's full log — a
    guessed child id from another user's run fails the second layer (404
    there as well, before any child log is opened). A note chat answers 404
    BEFORE the relay: the access function lets any project member into a
    note chat, and a note chat runs no agent, so nothing is cataloged in it.

    # ARCH: the reply is the driver's, relayed RAW — the backend derives
    # nothing from a child's frames (driver-client's relay rule). 404 = no
    # such child under this chat; 410 = the child ran but its log is gone
    # (dsh retention) — a distinct answer, never an empty run; 503 = the
    # driver could not answer (no silent degradation: an unreadable run is
    # an explicit error).
    """
    session = await _require_session_access(session_id, user)
    if session.get("is_note") is True:
        raise HTTPException(status_code=404, detail="Chat session not found")
    try:
        lineage, _ = log_lineage(session, session_id)
        return await json_response(await fetch_child_entries(lineage, child_id))
    except DriverChildRefused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
    except DriverTimelineUnavailable as exc:
        logger.warning("child entries unavailable session=%s: %s", session_id, exc)
        raise HTTPException(
            status_code=503, detail="The agent timeline could not be read",
        ) from exc


async def _guard_create_access(body: SessionCreate, user: dict) -> None:
    """404 without project access; 403 for a readonly note or a non-full AI chat."""
    target_did = body.reference_id or body.document_id
    # WHY: a project-level AI chat (neither document_id nor reference_id) is gated
    # on the project it is created in — the same full-access rule below applies
    # to that answer, so the gate never falls open for a document-less body.
    access = (
        await get_document_access(target_did, user)
        if target_did else await get_project_access(body.project_id, user)
    )
    if access is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if body.is_note and not await can_write_note({"kind": "user", "user": user}, target_did):
        raise HTTPException(status_code=403, detail="Commentator access required for note-chats")
    # INVARIANT(security): every AI chat is an agent chat — there is no second AI
    # Why: there is no Ask/read-only line. Full access is required at create, not
    # just at apply.
    # Why: this is a repeatedly-regressing area — the access gate was once scoped
    # to `mode == 'agent'`, which left a direct-API gap (a non-full user POSTing
    # with mode omitted ran the full agent loop). With the mode axis gone the gate
    # is unconditional for AI chats; the note path is exempt (notes never call the
    # LLM). The frontend blocks non-full creation too; this is the backend half
    # (defense-in-depth, never UI-hiding alone).
    if not body.is_note:
        _assert_agent_full_access(access)


@router.post("/sessions", status_code=201)
async def create_session(body: SessionCreate, user: dict = Depends(get_current_user), db: AsyncSurreal = Depends(get_db)):
    """Create a new chat session: on a document or reference, or at project level.

    An AI chat may carry neither document_id nor reference_id — a project-level
    chat (agent-first mode starts one with no document open); its access gate
    is the project itself. A note is document-owned (the model refuses it
    without one).

    Note-chats (body.is_note=true) need at least commentator access: they are
    the comment channel, and readonly users cannot start one.

    # see SYSTEM: capability-tiers — AI session create is 'ai'-gated, note-chats
    # are 'base': the gate runs BEFORE the project-access checks so the tier
    # 403 is the first answer. The note path is exempt — notes never call
    # the LLM.
    """
    if not body.is_note:
        await require_tier(user, "ai")
    await _guard_create_access(body, user)
    return await create_session_command(db, body, user["user_id"])


async def _guard_reasoning_effort(session: dict, body: SessionUpdate) -> None:
    """400 when a non-null reasoning_effort is not advertised by the target model."""
    # ARCH: the reasoning-effort guard. Null is
    # ALWAYS legal (Default — and the model-change reset PATCHes
    # {model, reasoning_effort: null} together); a non-null value must be in the
    # TARGET model's advertised list (body.model when the PATCH switches models,
    # else the row's model). Why gate here instead of turn time: a stale level
    # under a non-reasoning model would pass the router untouched and die
    # upstream with an opaque error — the 400 names the constraint while the
    # picker is still on screen. An absent map entry (gateway without the
    # /capabilities endpoint, unknown model) advertises nothing: non-null is
    # rejected — honest, retryable, never a silent drop.
    # Note sessions never take an LLM turn; the field is silently ignored for
    # them.
    if session.get("is_note") is True or "reasoning_effort" not in body.model_fields_set:
        return
    if body.reasoning_effort is None:
        return
    target_model = (
        body.model or session.get("model")
        or await settings.get("CHAT_MODEL")
    )
    await _validate_reasoning_effort(target_model, body.reasoning_effort)


def _thread_of(session: dict, session_id: str) -> str:
    """The row's thread id — its thread_id column, else its own id (a
    pre-migration row IS its own thread)."""
    return session.get("thread_id") or session_id


async def _guard_active_branch(db, session: dict, session_id: str, body: SessionUpdate) -> None:
    """400 unless a non-null active_branch_id names a LIVE AI session of the
    SAME thread as the PATCHed row (root or branch — only the root's pointer
    is ever read, but the validation is row-relative and needs no special
    case). A dead/foreign id must be a hard refusal, never a silent write:
    the chat list previews whatever this field names."""
    if (
        session.get("is_note") is True
        or "active_branch_id" not in body.model_fields_set
        or body.active_branch_id is None
    ):
        return
    branch = await fetch_one("chat_sessions", body.active_branch_id)
    if (
        not branch
        or branch.get("deleted_at")
        or branch.get("is_note") is True
        or _thread_of(branch, body.active_branch_id) != _thread_of(session, session_id)
    ):
        raise HTTPException(
            status_code=400,
            detail="active_branch_id must name a live branch of this thread",
        )


@router.patch("/sessions/{session_id}")
async def update_session(session_id: str, body: SessionUpdate, user: dict = Depends(get_current_user), db: AsyncSurreal = Depends(get_db)):
    """Update session title, model, context, agent_auto (confirm↔auto toggle), or parent document.

    ARCH: there is no in-place `mode` PATCH — the ask↔agent axis is not on the
    wire (every AI chat is an agent chat). The only mode-like write is the
    agent_auto column (the confirm↔auto selector), gated on full access +
    non-note as defense-in-depth.
    """
    session = await _require_session_access(session_id, user)
    await _guard_reasoning_effort(session, body)
    await _guard_active_branch(db, session, session_id, body)
    return await update_session_command(db, session_id, session, body, user)


async def _teardown_harness(session_id: str, session: dict) -> None:
    """Reject the session's parked asks, stop its fan-out, revoke its agent key."""
    # WHY: a session delete strands every parked approval ask of that session —
    # the message row is gone and no UI remains to answer, so the delete path
    # tells the driver to reject each parked ask and the dsh turn sees the
    # rejection instead of parking on a question nobody can ever answer.
    # Best-effort: the session is already soft-deleted; a relay failure must not
    # block the DELETE (every ask is still bounded by the driver's approval cap).
    try:
        from routes.chat.verdicts import resolve_session_asks

        await resolve_session_asks(session_id, reason="session_closed")
    except Exception:
        logger.warning(
            "resolve_session_asks failed for session %s", session_id, exc_info=True,
        )
    # WHY: a deleted session's
    # standing identity dies with it — the per-session agent key is REVOKED
    # (blast radius) and the harness fan-out stops (an unsubscribe mid-turn
    # is the channel's client-disconnect semantics: partial product +
    # disconnected halt + best-effort /stop — the driver is not left running
    # a turn nobody reads). Best-effort: the row is already soft-deleted.
    try:
        from agent.keys import revoke_session_agent_key

        from routes.chat.fanout import stop_fanout

        await stop_fanout(
            session_id,
            driver_session_id=session.get("compacted_from") or session_id,
        )
        await revoke_session_agent_key(session_id)
    except Exception:
        logger.warning(
            "harness teardown on session delete failed session=%s",
            session_id, exc_info=True,
        )


async def _thread_rows(db, thread_id: str) -> list[dict]:
    """Every live row of a thread: the root itself (a pre-migration root has
    thread_id IS NONE) plus its branches (thread_id = the root's id)."""
    # WHY two reads: one OR'd predicate with the key match scans the table;
    # the branches read uses idx_chatsessions_thread and the pre-migration
    # root is one record read. Disjoint (thread_id set vs NONE), so no row twice.
    branches = await db.query(
        "SELECT * FROM chat_sessions WHERE thread_id = $tid AND deleted_at IS NONE",
        {"tid": thread_id},
    ) or []
    legacy_root = await db.query(
        "SELECT * FROM type::record('chat_sessions', $tid) "
        "WHERE thread_id IS NONE AND deleted_at IS NONE",
        {"tid": thread_id},
    ) or []
    return branches + legacy_root


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str, user: dict = Depends(get_current_user), db: AsyncSurreal = Depends(get_db)):
    """Soft-delete a chat session and its messages, then tear down its harness side.

    # ARCH: an AI chat is a THREAD — the route
    # accepts only the thread ROOT (a branch id ⇒ 400 "delete the
    # conversation, not a branch") and runs the per-row delete + teardown for
    # EVERY row of the thread, each under its own id (every branch owns its
    # dsh session, its agent key and its fan-out). Note chats keep the
    # single-row delete.
    """
    session = await _require_session_access(session_id, user)
    if session.get("is_note") is not True:
        own_id = str(extract_id(session.get("id")) or session_id)
        if _thread_of(session, session_id) != own_id:
            raise HTTPException(
                status_code=400,
                detail="This chat is a branch — delete the conversation, not a branch",
            )
        rows = await _thread_rows(db, own_id)
    else:
        rows = [session]
    for row in rows:
        rid = str(extract_id(row.get("id")) or "")
        if not rid:
            continue
        await delete_session_command(db, rid, row)
        await _teardown_harness(rid, row)
    # WHY: a turn end reconciles its own chat only, so without this post the
    # deleted text would stay in chat_chunks until the hourly sweep.
    if session.get("is_note") is not True:
        await schedule_chat_index(session["user_id"], session["project_id"])
    return {"success": True}
