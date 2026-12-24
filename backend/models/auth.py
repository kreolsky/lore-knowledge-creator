"""Pydantic models: auth domain (split out of the former models.py)."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

# A non-empty string, whitespace-stripped and length-bounded (used by api-key labels).
StrippedStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)


# Instance roles. 'moderator' is a group manager over role='user' rows
# (users.moderator_id) — NOT an instance admin: is_instance_admin stays
# role == "admin" everywhere in the access cascade (access.py).
Role = Literal["admin", "moderator", "user"]

# Account capability tiers (see SYSTEM: capability-tiers, backend/tiers.py):
# base | voice | ai. NOT 'full' — that is a project access level
# (full|commentator|readonly); handlers check both axes side by side.
Tier = Literal["base", "voice", "ai"]

# The ONE home for the manager-role set — auth.require_user_manager_role and
# the login / /me capability flags all read it; a re-spelled ("admin", …)
# tuple at a call site is a future drift.
USER_MANAGER_ROLES: frozenset[str] = frozenset({"admin", "moderator"})


def capability_flags(role: str | None, tier: str | None = None) -> dict:
    """Per-role capability flags answered to clients (login payload, /me) —
    the frontend gates UI on these flags, never on role string comparisons.

    `tier` widens/limits the costly-feature flags (can_voice, can_ai); None
    reads as 'ai' (the schema default — a caller without the column yet must
    not lock the account out). An admin is always 'ai' (an admin with a
    lowered tier keeps both: the tier gates a key principal's descent, never
    the instance admin's own session)."""
    from tiers import TIER_ORDER

    t = tier if tier in TIER_ORDER else "ai"
    return {
        "is_admin": role == "admin",
        "can_manage_users": role in USER_MANAGER_ROLES,
        # 'public' ("All users") and any foreign-group audience row are
        # admin-only writes: the audience editor gates on this flag (an owner
        # may still set their own group's row and remove rows).
        "can_publish_project": role == "admin",
        "can_voice": role == "admin" or TIER_ORDER.index(t) >= TIER_ORDER.index("voice"),
        "can_ai": role == "admin" or TIER_ORDER.index(t) >= TIER_ORDER.index("ai"),
    }


class CreateUserAdmin(BaseModel):
    name: str = Field(max_length=100)
    email: EmailStr
    password: str = Field(min_length=6, max_length=200)
    role: Role = "user"
    # Admin-only on create; a moderator's create forces role='user' and
    # moderator_id=<self> regardless of the body (routes/users.py).
    moderator_id: str | None = None
    # Capability tier (see SYSTEM: capability-tiers). Manager-writable (no
    # ceiling on what a moderator may grant — small trusted group); None →
    # 'ai' (the schema default).
    tier: Tier | None = None


class UpdateUserAdmin(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    email: EmailStr | None = None
    password: str | None = Field(default=None, min_length=6, max_length=200)
    # ADMIN_FIELDS — a moderator whose body touches these gets 403. Presence is
    # read via model_fields_set (an explicit null clears moderator_id), never
    # via `is not None`.
    role: Role | None = None
    moderator_id: str | None = None
    # MANAGER_FIELDS — admin and moderator alike may set it on own-group users.
    tier: Tier | None = None


class CreateInvite(BaseModel):
    """POST /api/invites body — group binding for an admin's mint. A moderator's
    mint ignores it and pins their own uid (routes/invites.py)."""
    moderator_id: str | None = None
    # The tier the registered account starts at (see SYSTEM: capability-tiers).
    # Default 'ai' = the historical behaviour (invites predate tiers). The
    # Literal is load-bearing: register claims the invite BEFORE creating the
    # user, so a bad tier must 422 HERE, not burn the invite at register.
    tier: Tier = "ai"


class RegisterRequest(BaseModel):
    """POST /api/register/{token} body — same field contract as CreateUserAdmin."""
    name: str = Field(max_length=100)
    email: EmailStr
    password: str = Field(min_length=6, max_length=200)


class UpdateUser(BaseModel):
    timezone: str | None = None

    @field_validator("timezone")
    @classmethod
    def _validate_tz(cls, v: str | None) -> str | None:
        if v is not None:
            from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
            try:
                ZoneInfo(v)
            except ZoneInfoNotFoundError:
                raise ValueError(f"Invalid IANA timezone: {v}")
        return v


class UpdateProfileName(BaseModel):
    name: str = Field(max_length=100)


class UpdateProfileEmail(BaseModel):
    email: EmailStr
    current_password: str = Field(max_length=200)


class UpdateProfilePassword(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(min_length=6, max_length=200)


class UpdateProfilePin(BaseModel):
    pin: str | None = None


class VerifyPinRequest(BaseModel):
    pin: str


class UpdateApiKey(BaseModel):
    """PATCH body: each field is optional, an absent one stays as it is."""
    label: StrippedStr | None = None
    project_skills: bool | None = None

    @model_validator(mode="after")
    def _require_a_change(self) -> "UpdateApiKey":
        if self.label is None and self.project_skills is None:
            raise ValueError("nothing to change: send label or project_skills")
        return self


class CreateApiKey(BaseModel):
    """Mint ONE key row for a document.

    capabilities: non-empty subset of {widget, agent}. widget = audio widget on
    this doc; agent = MCP/Tool-API sandboxed to this doc's subtree (document_id
    is the universal scope root — the issuing doc). auto_apply is meaningful
    only with the agent capability (the MCP gateway's per-key write ceiling,
    read as a CEILING by the effective-apply computation). project_skills, agent
    capability only too, serves the project's own skills to the key over MCP.
    """
    document_id: str
    label: str = ""
    capabilities: list[str] = Field(default=["widget"])
    auto_apply: bool = False
    project_skills: bool = False
    # INVARIANT(security): a user-issued key never expires unless the caller explicitly asks
    # for a TTL. Why: the widget/mobile client stores its key once and has no
    # re-issue flow — a silent 90-day default turned working clients into
    # "invalid key" on prod. Harness-minted agent keys keep their own TTL default
    # (see AGENT_KEY_DEFAULT_TTL_DAYS) — that divergence is intentional.
    expires_in_days: int | None = Field(default=None, ge=1, le=365)

    @field_validator("capabilities")
    @classmethod
    def _validate_capabilities(cls, v: list[str]) -> list[str]:
        allowed = {"widget", "agent"}
        if not v or not set(v) <= allowed or len(set(v)) != len(v):
            raise ValueError(
                "capabilities must be a non-empty subset of {'widget', 'agent'}",
            )
        return v


class ApiKeyResponse(BaseModel):
    key_id: str
    label: str
    document_id: str
    capabilities: list[str]
    auto_apply: bool = False
    project_skills: bool = False
    created_at: str
    last_used_at: str | None
    expires_at: str | None = None


class CreateSecretRequest(BaseModel):
    """POST /api/cabinet/secrets body — the value and the base path are
    write-only: they exist in the request, the Fernet ciphertext and the tool
    handler, never in any response. At least one of the two is required
    (enforced where the row is packed, user_secrets.seal_parts). Name/hosts/
    base_path are validated at the route through user_secrets (the contract's
    single home)."""
    name: str
    value: str = Field(default="", max_length=8192)
    # Same cap as user_secrets.MAX_BASE_PATH — the contract's home is
    # normalize_base_path; this is the request-shape guard (models are a leaf).
    base_path: str = Field(default="", max_length=1024)
    description: str = Field(default="", max_length=2000)
    hosts: list[str] = Field(min_length=1, max_length=32)
    header_name: str = "Authorization"
    header_template: str = Field(default="Bearer {{value}}", max_length=1024)
    query_param: str = Field(default="", max_length=64)
    # http_request writes with this key skip the approval card.
    skip_approval: bool = False


class UpdateSecretRequest(BaseModel):
    """PATCH /api/cabinet/secrets/{name} body — every field optional; `value`
    re-enters the key and `base_path` the hidden path (a PATCH without them
    keeps the stored ciphertext; one that brings either must carry every
    secret part the row holds, though a host change may leave the path blank,
    which drops it — see INVARIANT(security) in
    routes/cabinet._secret_update_sets)."""
    value: str | None = Field(default=None, min_length=1, max_length=8192)
    description: str | None = Field(default=None, max_length=2000)
    hosts: list[str] | None = Field(default=None, min_length=1, max_length=32)
    header_name: str | None = None
    header_template: str | None = Field(default=None, max_length=1024)
    # None = keep, '' = clear (back to header mode).
    query_param: str | None = Field(default=None, max_length=64)
    # None = keep (a host change drops it); a value re-enters the path.
    base_path: str | None = Field(default=None, min_length=1, max_length=1024)
    enabled: bool | None = None
    skip_approval: bool | None = None


class McpServerKeyValue(BaseModel):
    """PUT /api/cabinet/mcp/{server_id}/secrets body — the caller's key for
    the server, write-only like CreateSecretRequest.value; the row's hosts
    binding is the server's CURRENT host (the route sets it, the user
    cannot)."""
    value: str = Field(min_length=1, max_length=8192)


class McpServerToggle(BaseModel):
    """PATCH /api/cabinet/mcp/{server_id} body — the per-user toggle for
    EVERY auth mode: adds/removes the caller in the server row's
    disabled_by."""
    enabled: bool
