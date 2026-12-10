"""Token usage report — the day × user × model × source fact cube (see SYSTEM: token-usage)."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from token_usage import usage_cube

from access import is_instance_admin
from auth import require_user_manager_role

router = APIRouter(prefix="/api/admin/token-usage", tags=["admin-token-usage"])

MAX_RANGE_DAYS = 366


@router.get("")
async def get_token_usage(
    day_from: date = Query(alias="from"),
    day_to: date = Query(alias="to"),
    user: dict = Depends(require_user_manager_role),
) -> dict:
    """`{rows:[{day, user_id, model, source, input, output, cache_read, cache_write}],
    users:{id:label}, groups:{id:{name, members}}, oldest_day}`; days are UTC.

    Admin: everyone. Moderator: only themselves and the users assigned to them,
    with `groups` empty."""
    if day_to < day_from or (day_to - day_from).days + 1 > MAX_RANGE_DAYS:
        raise HTTPException(400, f"Range must be 1..{MAX_RANGE_DAYS} days with from <= to")
    return await usage_cube(
        day_from.isoformat(), day_to.isoformat(),
        moderator_uid=None if is_instance_admin(user) else user["user_id"])
