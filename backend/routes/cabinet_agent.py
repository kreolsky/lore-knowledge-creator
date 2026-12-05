"""Cabinet agent defaults — the user's profile layer of the agent settings cascade.

The profile (users.agent_defaults) is one for all of the user's projects; each
key overrides the admin default and is overridden by a persona that names it
(see ARCH in persona_settings.py). Values are checked against the same AGENT_KEYS
row the frontmatter parse reads, and every number against its admin ceiling.
"""
from __future__ import annotations

from agent_config_load import load_agent_layers
from fastapi import APIRouter, Body, Depends, HTTPException
from persona_settings import AGENT_KEYS
from surrealdb import AsyncSurreal

from auth import get_current_user
from db import get_db

router = APIRouter()


def _key_rows(admin: dict, profile: dict) -> dict:
    """`{keys: [...]}` — per cascaded key its input type, the admin value (as the
    turn sees it, clamped to the ceiling), the ceiling and the profile value."""
    rows = []
    for key, spec in AGENT_KEYS.items():
        ceiling = admin.get(spec.ceiling) if spec.ceiling else None
        value = admin.get(spec.admin)
        if ceiling is not None and value is not None and value > ceiling:
            value = ceiling
        rows.append({"key": key, "type": spec.type, "choices": list(spec.choices),
                     "admin_value": value, "max": ceiling, "profile_value": profile.get(key)})
    return {"keys": rows}


@router.get("/api/cabinet/agent-defaults")
async def get_agent_defaults(user: dict = Depends(get_current_user)):
    """The profile form's rows (_key_rows)."""
    return _key_rows(*await load_agent_layers(user["user_id"]))


def _checked(key: str, value: object, admin: dict) -> object:
    """`value` for `key` if the key table and the ceiling accept it, else 422."""
    spec = AGENT_KEYS.get(key)
    if spec is None:
        raise HTTPException(status_code=422, detail=f"{key} is not an agent setting")
    if value is None:
        return None
    if not spec.valid(value):
        raise HTTPException(status_code=422, detail=spec.complaint.format(value=value).split(" — ")[0])
    ceiling = admin.get(spec.ceiling) if spec.ceiling else None
    if ceiling is not None and value > ceiling:
        raise HTTPException(status_code=422, detail=f"{key} must be at most {ceiling}, got {value}")
    return value


@router.patch("/api/cabinet/agent-defaults")
async def patch_agent_defaults(
    body: dict[str, int | bool | str | None] = Body(...),
    user: dict = Depends(get_current_user),
    db: AsyncSurreal = Depends(get_db),
):
    """Set or clear profile keys: `{key: value}` sets, `{key: null}` goes back to
    inherited; keys not named stay. One refused key refuses the whole body."""
    admin, profile = await load_agent_layers(user["user_id"])
    changes = {key: _checked(key, value, admin) for key, value in body.items()}
    merged = {k: v for k, v in {**profile, **changes}.items() if v is not None}
    await db.query(
        "UPDATE type::record('users', $id) SET agent_defaults = $defaults, updated_at = time::now()",
        {"id": user["user_id"], "defaults": merged},
    )
    return _key_rows(admin, merged)
