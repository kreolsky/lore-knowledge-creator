"""Admin model-access routes — model grants and groups (see SYSTEM: model-access).

# ARCH: every route is require_admin — a moderator gets no group/grant surface;
# they see their models in the picker and their users in the existing user list.
# Moderator groups are VIRTUAL (derived from users.moderator_id): GET /groups
# lists them read-only, and every write route takes an admin group id only, so a
# `mod:` id is a 404.
"""

from __future__ import annotations

import logging
from uuid import uuid4

import settings
from fastapi import APIRouter, Depends, HTTPException
from model_access import (
    GROUP_PREFIX,
    HIDDEN_SUBJECT,
    MOD_PREFIX,
    PUBLIC_SUBJECT,
    TOOLS_SUBJECT,
    group_order_positions,
    group_subject,
    model_order_positions,
    moderator_subject,
    order_models,
)
from pydantic import BaseModel, Field
from surrealdb import AsyncSurreal

from access import emit_access_changed_recomputed
from auth import require_admin
from db import create_record, get_db, run_in_transaction
from routes.chat import gateway_model_ids

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin-model-access"])


class ModelSubjects(BaseModel):
    subjects: list[str]


class GroupName(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class GroupMembers(BaseModel):
    user_ids: list[str]


class ModelOrder(BaseModel):
    model_ids: list[str]


class GroupOrder(BaseModel):
    subjects: list[str]


async def _grants_by_model(db: AsyncSurreal, table: str = "model_grants") -> dict[str, list[str]]:
    rows = await db.query(f"SELECT model_id, subject FROM {table}")
    out: dict[str, list[str]] = {}
    for r in rows or []:
        out.setdefault(r["model_id"], []).append(r["subject"])
    return out


def _is_group_grant(subject: str) -> bool:
    return subject.startswith((MOD_PREFIX, GROUP_PREFIX))


async def _validate_subjects(db: AsyncSurreal, subjects: list[str]) -> None:
    """422 for a malformed subject, a `mod:` uid that is not a live moderator,
    a `group:` id that does not exist, or `hidden` / `tools` beside any other subject."""
    # WHY: a public/group grant on a hidden model would let users run a model
    # they cannot pick — hidden is exclusive. A tools tier beside a grant is just
    # that grant's tier, so tools is exclusive too; hidden is checked first.
    for tier_subject, code in ((HIDDEN_SUBJECT, "hidden_exclusive"), (TOOLS_SUBJECT, "tools_exclusive")):
        if tier_subject in subjects and len(subjects) > 1:
            raise HTTPException(status_code=422, detail={"code": code})
    mod_uids = [s.removeprefix(MOD_PREFIX) for s in subjects if s.startswith(MOD_PREFIX)]
    group_ids = [s.removeprefix(GROUP_PREFIX) for s in subjects if s.startswith(GROUP_PREFIX)]
    malformed = [
        s for s in subjects
        if s not in (PUBLIC_SUBJECT, HIDDEN_SUBJECT, TOOLS_SUBJECT) and not s.startswith((MOD_PREFIX, GROUP_PREFIX))
    ]
    live_mods = await db.query(
        "SELECT VALUE meta::id(id) FROM $ids.map(|$x| type::record('users', $x)) "
        "WHERE role = 'moderator' AND deleted_at IS NONE",
        {"ids": [u for u in mod_uids if u]},
    ) if mod_uids else []
    live_groups = await db.query(
        "SELECT VALUE meta::id(id) FROM $ids.map(|$x| type::record('groups', $x))",
        {"ids": [g for g in group_ids if g]},
    ) if group_ids else []
    unknown = malformed + [
        moderator_subject(u) for u in mod_uids if u not in set(live_mods or [])
    ] + [group_subject(g) for g in group_ids if g not in set(live_groups or [])]
    if unknown:
        raise HTTPException(status_code=422, detail={"code": "unknown_subject", "subjects": unknown})


@router.get("/models")
async def list_model_grants(_: dict = Depends(require_admin), db: AsyncSurreal = Depends(get_db)):
    """Gateway roster ∪ granted ids → [{id, in_gateway, is_default, subjects, parked}],
    in the admin order (order_models). `parked` = the group subjects a Hidden/Tools
    model carried before it went there (model_parked_grants), for the client to restore.

    `in_gateway` is None on every row when the gateway cannot be read: the grants
    stay listed and revocable during a gateway outage, and the client names the
    outage instead of marking every model "not in gateway"."""
    try:
        roster: set[str] | None = set(await gateway_model_ids())
    except Exception:
        logger.warning("admin models: gateway roster unreadable", exc_info=True)
        roster = None
    grants = await _grants_by_model(db)
    parked = await _grants_by_model(db, "model_parked_grants")
    default_model = await settings.get("CHAT_MODEL")
    ids = (roster or set()) | set(grants)
    positions = await model_order_positions(db)
    return [
        {
            "id": mid,
            "in_gateway": None if roster is None else mid in roster,
            "is_default": mid == default_model,
            "subjects": sorted(grants.get(mid, [])),
            "parked": sorted(parked.get(mid, [])),
        }
        for mid in order_models(ids, positions)
    ]


@router.put("/model-order")
async def put_model_order(
    body: ModelOrder, _: dict = Depends(require_admin), db: AsyncSurreal = Depends(get_db),
):
    """Full replace of the admin model order: position = index in `model_ids`.

    Not under /models/… — PUT /models/{model_id:path} would take the path."""
    model_ids = list(dict.fromkeys(body.model_ids))
    statements = ["DELETE model_order"]
    params: dict = {}
    for i, mid in enumerate(model_ids):
        statements.append(f"CREATE model_order CONTENT {{ model_id: $m{i}, position: {i} }}")
        params[f"m{i}"] = mid
    await run_in_transaction(db, statements, params)
    return {"model_ids": model_ids}


@router.put("/models/{model_id:path}")
async def put_model_grants(
    model_id: str, body: ModelSubjects,
    _: dict = Depends(require_admin), db: AsyncSurreal = Depends(get_db),
):
    """Full replace of a model's subjects. A kept subject keeps its row; a
    revoked one is deleted, so granting it again creates a fresh row."""
    subjects = list(dict.fromkeys(body.subjects))
    await _validate_subjects(db, subjects)
    # WHY: every fresh chat is created on CHAT_MODEL, so a hidden default would
    # put a model in the composer that the picker does not list.
    # The same holds for tools: a tools-tier model is never in the chat picker.
    if model_id == await settings.get("CHAT_MODEL"):
        for tier_subject, code in ((HIDDEN_SUBJECT, "default_model_hidden"), (TOOLS_SUBJECT, "default_model_tools")):
            if tier_subject in subjects:
                raise HTTPException(status_code=422, detail={"code": code})
    current = await db.query(
        "SELECT VALUE subject FROM model_grants WHERE model_id = $m", {"m": model_id},
    ) or []
    removed = [s for s in current if s not in subjects]
    added = [s for s in subjects if s not in current]
    statements: list[str] = []
    params: dict = {"m": model_id, "removed": removed}
    if removed:
        statements.append("DELETE model_grants WHERE model_id = $m AND subject IN $removed")
    for i, subject in enumerate(added):
        statements.append(f"CREATE model_grants CONTENT {{ model_id: $m, subject: $s{i} }}")
        params[f"s{i}"] = subject
    statements.extend(_parked_statements(current, subjects, params))
    if statements:
        await run_in_transaction(db, statements, params)
    parked = await db.query(
        "SELECT VALUE subject FROM model_parked_grants WHERE model_id = $m", {"m": model_id},
    ) or []
    return {"id": model_id, "subjects": sorted(subjects), "parked": sorted(parked)}


def _parked_statements(current: list[str], subjects: list[str], params: dict) -> list[str]:
    """Transaction statements that keep model_parked_grants in step with a grant PUT.

    Into Hidden/Tools with group grants in hand: those groups REPLACE the parked set.
    Into Hidden/Tools with none (Hidden → Tools): the parked set stays. Out of
    Hidden/Tools: the parked set is deleted — the client sent the restored groups
    in `subjects` if it wanted them back.
    """
    if HIDDEN_SUBJECT not in subjects and TOOLS_SUBJECT not in subjects:
        return ["DELETE model_parked_grants WHERE model_id = $m"]
    groups = [s for s in current if _is_group_grant(s)]
    if not groups:
        return []
    statements = ["DELETE model_parked_grants WHERE model_id = $m"]
    for i, subject in enumerate(groups):
        statements.append(f"CREATE model_parked_grants CONTENT {{ model_id: $m, subject: $p{i} }}")
        params[f"p{i}"] = subject
    return statements


# ─── Groups ───────────────────────────────────────────────────────────────────


def _group_payload(
    gid: str, kind: str, name: str, members: list[dict], grants: dict[str, list[str]],
) -> dict:
    subject = moderator_subject(gid) if kind == "moderator" else group_subject(gid)
    return {
        "id": subject if kind == "moderator" else gid,
        "subject": subject,
        "kind": kind,
        "name": name,
        "members": members,
        "models": sorted(m for m, subs in grants.items() if subject in subs),
    }


@router.get("/groups")
async def list_groups(_: dict = Depends(require_admin), db: AsyncSurreal = Depends(get_db)):
    """Admin groups and one read-only entry per live moderator (kind='moderator',
    name = the moderator's name — the client renders the "Moderator · " label),
    in the admin group order; unplaced ones after it, admin groups first."""
    groups = await db.query(
        "SELECT meta::id(id) AS id, name, created_at FROM groups ORDER BY created_at ASC",
    ) or []
    users = await db.query(
        "SELECT meta::id(id) AS uid, name, role, moderator_id, created_at FROM users "
        "WHERE deleted_at IS NONE ORDER BY created_at ASC",
    ) or []
    memberships = await db.query("SELECT group_id, user_id FROM group_members") or []
    grants = await _grants_by_model(db)
    by_uid = {u["uid"]: u for u in users}

    def member(uid: str) -> dict:
        return {"user_id": uid, "name": by_uid[uid]["name"]}

    out = [
        _group_payload(g["id"], "admin", g["name"], [
            member(m["user_id"]) for m in memberships
            if m["group_id"] == g["id"] and m["user_id"] in by_uid
        ], grants)
        for g in groups
    ]
    out.extend(
        _group_payload(mod["uid"], "moderator", mod["name"], [
            member(u["uid"]) for u in users if u.get("moderator_id") == mod["uid"]
        ], grants)
        for mod in users if mod.get("role") == "moderator"
    )
    positions = await group_order_positions(db)
    # WHY: a stable sort — unplaced groups keep the created_at order above, after the placed.
    return sorted(out, key=lambda g: (g["subject"] not in positions, positions.get(g["subject"], 0)))


@router.put("/group-order")
async def put_group_order(
    body: GroupOrder, _: dict = Depends(require_admin), db: AsyncSurreal = Depends(get_db),
):
    """Full replace of the admin group order: position = index in `subjects`.

    Purely visual — no access reads it. Not under /groups/… — PATCH/DELETE
    /groups/{group_id} would read "group-order" as an id."""
    subjects = list(dict.fromkeys(body.subjects))
    statements = ["DELETE group_order"]
    params: dict = {}
    for i, subject in enumerate(subjects):
        statements.append(f"CREATE group_order CONTENT {{ subject: $s{i}, position: {i} }}")
        params[f"s{i}"] = subject
    await run_in_transaction(db, statements, params)
    return {"subjects": subjects}


async def _require_admin_group(db: AsyncSurreal, group_id: str) -> dict:
    """The admin group row, or 404 (a `mod:` id is never a stored group)."""
    rows = await db.query(
        "SELECT meta::id(id) AS id, name FROM type::record('groups', $id)", {"id": group_id},
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Group not found")
    return rows[0]


async def _single_group(db: AsyncSurreal, group_id: str) -> dict:
    full = await list_groups({}, db)
    group = next((g for g in full if g["kind"] == "admin" and g["id"] == group_id), None)
    if group is None:  # deleted by a concurrent request after this one's check
        raise HTTPException(status_code=404, detail="Group not found")
    return group


@router.post("/groups")
async def create_group(
    body: GroupName, _: dict = Depends(require_admin), db: AsyncSurreal = Depends(get_db),
):
    gid = str(uuid4())
    await create_record("groups", gid, {"name": body.name})
    return await _single_group(db, gid)


@router.patch("/groups/{group_id}")
async def rename_group(
    group_id: str, body: GroupName,
    _: dict = Depends(require_admin), db: AsyncSurreal = Depends(get_db),
):
    await _require_admin_group(db, group_id)
    await db.query(
        "UPDATE type::record('groups', $id) SET name = $name, updated_at = time::now()",
        {"id": group_id, "name": body.name},
    )
    return await _single_group(db, group_id)


@router.delete("/groups/{group_id}")
async def delete_group(
    group_id: str, _: dict = Depends(require_admin), db: AsyncSurreal = Depends(get_db),
):
    """Hard delete: the group, its membership rows, its `group:<id>` grants (live and parked) and
    its `group:<id>` project-audience rows; every stripped project gets a
    project-wide access_changed so connected clients recompute at once."""
    await _require_admin_group(db, group_id)
    subject = group_subject(group_id)
    # The pid list cannot be read back out of run_in_transaction — pre-selected.
    pids = await db.query(
        "SELECT VALUE meta::id(id) FROM projects "
        "WHERE audiences.subject CONTAINS $subject AND deleted_at IS NONE",
        {"subject": subject},
    )
    await run_in_transaction(db, [
        "DELETE group_members WHERE group_id = $id",
        "DELETE model_grants WHERE subject = $subject",
        "DELETE model_parked_grants WHERE subject = $subject",
        "UPDATE projects SET audiences = audiences[WHERE subject != $subject] "
        "WHERE audiences.subject CONTAINS $subject",
        # Strip the dead group subject from MCP server rows (see SYSTEM:
        # mcp-servers); a server left with no subjects is admin-only until
        # re-granted. `subjects[WHERE $this != $subject]` walks an array of
        # STRINGS — filtering on a field name (`subject`) reads NONE for
        # every element and keeps them all.
        "UPDATE mcp_servers SET subjects = subjects[WHERE $this != $subject] "
        "WHERE subjects CONTAINS $subject",
        "DELETE type::record('groups', $id)",
    ], {"id": group_id, "subject": subject})
    for pid in pids or []:
        await emit_access_changed_recomputed(pid, None)
    return {"success": True}


@router.put("/groups/{group_id}/members")
async def put_group_members(
    group_id: str, body: GroupMembers,
    _: dict = Depends(require_admin), db: AsyncSurreal = Depends(get_db),
):
    """Full replace of an admin group's members; every id must be a live user (422)."""
    await _require_admin_group(db, group_id)
    user_ids = list(dict.fromkeys(body.user_ids))
    live = set(await db.query(
        "SELECT VALUE meta::id(id) FROM $ids.map(|$x| type::record('users', $x)) WHERE deleted_at IS NONE",
        {"ids": [u for u in user_ids if u]},
    ) or []) if user_ids else set()
    unknown = [u for u in user_ids if u not in live]
    if unknown:
        raise HTTPException(status_code=422, detail={"code": "unknown_user", "user_ids": unknown})
    statements = ["DELETE group_members WHERE group_id = $id"]
    params: dict = {"id": group_id}
    for i, uid in enumerate(user_ids):
        statements.append(f"CREATE group_members CONTENT {{ group_id: $id, user_id: $u{i} }}")
        params[f"u{i}"] = uid
    await run_in_transaction(db, statements, params)
    # No membership diff: the recompute reads live rows, so a no-op PUT costs
    # one harmless recompute per project — cheaper and simpler than diffing.
    # Every project carrying a group:<id> audience row may have just gained or
    # lost a connected client's grant.
    rows = await db.query(
        "SELECT VALUE meta::id(id) FROM projects "
        "WHERE audiences.subject CONTAINS $subject AND deleted_at IS NONE",
        {"subject": group_subject(group_id)},
    )
    for pid in rows or []:
        await emit_access_changed_recomputed(pid, None)
    return await _single_group(db, group_id)
