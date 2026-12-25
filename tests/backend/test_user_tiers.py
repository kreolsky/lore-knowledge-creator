"""User capability tiers (see SYSTEM: capability-tiers, backend/tiers.py).

One parametrized test over the gated route table asserting the EXACT
`tier_required:<tier>` detail (a bare 403 also comes from project access ⇒ a
bare-403 assertion would be a false green), plus the principal rules: note
sessions are base, a downgrade bites on the next request, a soft-deleted user
holds nothing, only the internal agent key carries its owner's live role, schedule fire re-checks
the creator, /me + login carry can_voice/can_ai, and the backfill stamps 'ai'.
"""

import hashlib
import io
import secrets
import uuid as uuid_mod

import pytest
import pytest_asyncio
from helpers import make_token, pin_stt_url
from password import hash_secret

from db import create_record

WEBM_MAGIC = b"\x1aE\xdf\xa3" + b"\x00" * 96


async def _make_user(test_db, uid: str, tier: str, role: str = "user") -> str:
    """Create a user at `tier`; returns a session token (role overlays via JWT)."""
    await test_db.query("DELETE type::record('users', $id)", {"id": uid})
    await create_record("users", uid, {
        "name": uid,
        "email": f"{uid}@test.com",
        "password_hash": hash_secret("tierpass"),
        "role": role,
        "tier": tier,
    })
    return make_token(uid, uid, role, f"{uid}@test.com")


class _World:
    """Per-test context: project, tier users, and lazily-minted rows the
    gated routes address (audio ref, chat session, schedule)."""

    def __init__(self, client, pid, doc_id, admin_token, tokens):
        self.client, self.pid, self.doc_id = client, pid, doc_id
        self.admin_token = admin_token
        self.tokens = tokens  # tier -> session token
        self._refs = {}
        self._sessions = {}
        self._schedule = None
        self._keys = {}
        self._digests = {}
        self._ext = None
        self._ext_refs = {}

    async def agent_key(self, uid: str) -> str:
        """A project-scoped agent key owned by `uid` — the Tool-API principal."""
        if uid not in self._keys:
            token = "lore_" + secrets.token_hex(32)
            await create_record("api_keys", f"tier-key-{secrets.token_hex(4)}", {
                "user_id": uid, "project_id": self.pid, "document_id": "",
                "token_hash": hashlib.sha256(token.encode()).hexdigest(),
                "label": "agent", "capabilities": ["agent"], "auto_apply": False,
            })
            self._keys[uid] = token
        return self._keys[uid]

    async def _plain_doc(self, doc_id: str, title: str) -> str:
        await create_record("documents", doc_id, {
            "project_id": self.pid, "parent_id": None, "title": title,
            "content": "", "path": f"{doc_id}.md",
            "is_index": False, "is_reference": False,
        })
        return doc_id

    async def digest_id(self, uid: str, token: str) -> str:
        """A digest binding CREATED by `uid` (a full member): the run's gate is
        the tier, so the digest-editor check must not be the one that refuses."""
        if uid not in self._digests:
            stem = f"tier-dg-{uid}"
            theme = await self._plain_doc(f"{stem}-theme", "theme")
            cfg = await self._plain_doc(f"{stem}-cfg", "cfg")
            tgt = await self._plain_doc(f"{stem}-tgt", "tgt")
            resp = await self.client.put(
                "/api/agent-config",
                json={"document_id": theme, "config_doc_id": cfg, "target_doc_id": tgt,
                      "kind": "digest"},
                cookies={"lore_session": token},
            )
            assert resp.status_code == 200, resp.text
            self._digests[uid] = resp.json()["config_id"]
        return self._digests[uid]

    async def extractor_id(self) -> str:
        """An extractor binding on a source document references can hang under."""
        if self._ext is None:
            stem = "tier-ext"
            src = await self._plain_doc(f"{stem}-src", "src")
            cfg = await self._plain_doc(f"{stem}-cfg", "cfg")
            tgt = await self._plain_doc(f"{stem}-tgt", "tgt")
            resp = await self.client.put(
                "/api/agent-config",
                json={"document_id": src, "config_doc_id": cfg, "target_doc_id": tgt},
                cookies={"lore_session": self.admin_token},
            )
            assert resp.status_code == 200, resp.text
            self._ext = (resp.json()["config_id"], src)
        return self._ext[0]

    async def extractor_ref(self, uid: str) -> str:
        """A reference under the extractor binding's source document."""
        if uid not in self._ext_refs:
            rid = f"tier-ext-ref-{uid}"
            await create_record("documents", rid, {
                "project_id": self.pid, "parent_id": self._ext[1],
                "title": "md ref", "content": "text", "path": f"_ref/{rid}.md",
                "is_reference": True, "media_type": "markdown",
            })
            self._ext_refs[uid] = rid
        return self._ext_refs[uid]

    async def audio_ref(self, uid: str) -> str:
        if uid not in self._refs:
            rid = f"tier-ref-{uid}-{uuid_mod.uuid4().hex[:8]}"
            await create_record("documents", rid, {
                "project_id": self.pid, "parent_id": self.doc_id,
                "title": "audio ref", "content": "", "path": rid,
                "is_reference": True, "media_type": "audio",
                "processing_status": "error",
            })
            self._refs[uid] = rid
        return self._refs[uid]

    async def chat_session(self, uid: str) -> str:
        if uid not in self._sessions:
            sid = f"tier-sess-{uid}-{uuid_mod.uuid4().hex[:8]}"
            await create_record("chat_sessions", sid, {
                "project_id": self.pid, "user_id": uid,
            })
            self._sessions[uid] = sid
        return self._sessions[uid]

    async def schedule_id(self) -> str:
        if self._schedule is None:
            sid = f"tier-sched-{uuid_mod.uuid4().hex[:8]}"
            await create_record("pipeline_schedules", sid, {
                "project_id": self.pid, "pipeline": "extractor",
                "interval_s": 3600, "enabled": False, "params_json": "{}",
                "created_by": "test-admin-001",
            })
            self._schedule = sid
        return self._schedule


@pytest_asyncio.fixture
async def tier_world(client, project_with_doc, admin_user, test_db, enqueue_recorder):
    """Project + one full member per tier (base/voice/ai). The recorder is LAST:
    the pipeline run routes' pass-side posts real arq jobs, captured not sent."""
    pid, doc_id, _ = project_with_doc
    _, admin_token = admin_user
    tokens = {}
    for tier in ("base", "voice", "ai"):
        uid = f"tier-{tier}"
        tokens[tier] = await _make_user(test_db, uid, tier)
        await client.post(
            f"/api/admin/projects/{pid}/members",
            json={"user_id": uid, "access_level": "full"},
            cookies={"lore_session": admin_token},
        )
    return _World(client, pid, doc_id, admin_token, tokens)


def _audio_files(name="rec.webm"):
    return {"file": (name, io.BytesIO(WEBM_MAGIC), "audio/webm")}


async def _call_route(route: str, w: _World, token: str, uid: str):
    """Fire one gated route; returns the httpx response."""
    c, pid = w.client, w.pid
    if route == "transcribe":
        return await c.post("/api/chat/transcribe", files=_audio_files(),
                            cookies={"lore_session": token})
    if route == "upload-audio":
        return await c.post("/api/references/upload", files=_audio_files(),
                            data={"project_id": pid},
                            cookies={"lore_session": token})
    if route == "upload-and-transcribe":
        return await c.post("/api/references/upload-and-transcribe",
                            files=_audio_files(), data={"project_id": pid},
                            cookies={"lore_session": token})
    if route == "retry-audio":
        return await c.post(f"/api/references/{await w.audio_ref(uid)}/retry",
                            cookies={"lore_session": token})
    if route == "tool-reprocess-audio":
        # A key may call the Tool-API directly — no ai-gated turn in front.
        return await c.post(
            "/api/tool/reprocess_reference",
            json={"reference_id": await w.audio_ref(uid), "apply": "confirm"},
            headers={"Authorization": f"Bearer {await w.agent_key(uid)}"})
    if route == "session-ai":
        return await c.post("/api/chat/sessions",
                            json={"project_id": pid, "document_id": w.doc_id},
                            cookies={"lore_session": token})
    if route == "completion":
        return await c.post(
            f"/api/chat/sessions/{await w.chat_session(uid)}/completions",
            json={"user_msg_id": str(uuid_mod.uuid4()),
                  "messages": [{"role": "user", "content": "Q?"}]},
            cookies={"lore_session": token})
    if route == "agent-run":
        return await c.post("/api/agent-config/run",
                            json={"document_id": w.doc_id},
                            cookies={"lore_session": token})
    if route == "schedule-create":
        return await c.post("/api/pipeline-schedules",
                            json={"project_id": pid, "pipeline": "nope",
                                  "interval_s": 3600, "enabled": True,
                                  "params": {}},
                            cookies={"lore_session": token})
    if route == "schedule-enable":
        return await c.patch(f"/api/pipeline-schedules/{await w.schedule_id()}",
                             json={"enabled": True},
                             cookies={"lore_session": token})
    if route == "tool-run-pipeline-digest":
        # A key may call the Tool-API directly — no ai-gated turn in front — and
        # `apply: auto` is the body cell that resolves to auto with no verdict.
        return await c.post(
            "/api/tool/run_pipeline",
            json={"config_id": await w.digest_id(uid, token), "apply": "auto"},
            headers={"Authorization": f"Bearer {await w.agent_key(uid)}"})
    if route == "tool-run-pipeline-extractor":
        await w.extractor_id()
        return await c.post(
            "/api/tool/run_pipeline",
            json={"config_id": await w.extractor_id(),
                  "reference_id": await w.extractor_ref(uid), "apply": "auto"},
            headers={"Authorization": f"Bearer {await w.agent_key(uid)}"})
    raise AssertionError(f"unknown route {route}")


# (route, the tier its gate demands)
GATED_ROUTES = [
    ("transcribe", "voice"),
    ("upload-audio", "voice"),
    ("upload-and-transcribe", "voice"),
    ("retry-audio", "voice"),
    ("tool-reprocess-audio", "voice"),
    ("session-ai", "ai"),
    ("completion", "ai"),
    ("agent-run", "ai"),
    ("schedule-create", "ai"),
    ("schedule-enable", "ai"),
    # The agent's run_pipeline tool reaches the service directly, with no
    # ai-gated chat turn in front — each kind's service function carries its own gate.
    ("tool-run-pipeline-digest", "ai"),
    ("tool-run-pipeline-extractor", "ai"),
]


def _tier_403(resp) -> str | None:
    if resp.status_code != 403:
        return None
    detail = str(resp.json().get("detail", ""))
    return detail if detail.startswith("tier_required:") else None


@pytest.mark.parametrize("route,needed", GATED_ROUTES)
@pytest.mark.asyncio
async def test_gated_route_table(route, needed, tier_world, monkeypatch):
    """base ⇒ 403 `tier_required:<needed>`; voice passes voice routes and
    reads `tier_required:ai` on ai routes; ai passes every gate (never a
    tier 403).

    The pass-side asserts the ABSENCE of the tier refusal, not the route's
    own success: STT-dependent routes answer their honest downstream status
    (an error, STT is pinned to an empty URL) — this table measures the GATE;
    each route's own behavior has its dedicated tests."""
    # WHY: a dev .env points STT at the live service. Why: unpinned, every run
    # posted this file's 100-byte WebM stub to the production STT host.
    pin_stt_url(monkeypatch, "")
    w = tier_world
    # base: refused with the EXACT tier detail.
    resp = await _call_route(route, w, w.tokens["base"], "tier-base")
    assert resp.status_code == 403, (route, resp.status_code, resp.text)
    assert resp.json()["detail"] == f"tier_required:{needed}", route

    # voice / ai: what each tier may start.
    resp = await _call_route(route, w, w.tokens["voice"], "tier-voice")
    if needed == "voice":
        assert resp.status_code != 403, (route, resp.text)
    else:
        assert resp.status_code == 403 and resp.json()["detail"] == "tier_required:ai", route

    resp = await _call_route(route, w, w.tokens["ai"], "tier-ai")
    assert _tier_403(resp) is None, (route, resp.text)


@pytest.mark.asyncio
async def test_downgrade_bites_on_next_request(tier_world, test_db):
    """A tier PATCH is live immediately — the same session token's next
    request reads the new tier (fresh DB read, never the auth cache)."""
    w = tier_world
    body = {"project_id": w.pid, "document_id": w.doc_id}
    resp = await w.client.post("/api/chat/sessions", json=body,
                               cookies={"lore_session": w.tokens["ai"]})
    assert resp.status_code == 201, resp.text

    await test_db.query(
        "UPDATE type::record('users', $id) SET tier = 'base'", {"id": "tier-ai"},
    )
    resp = await w.client.post("/api/chat/sessions", json=body,
                               cookies={"lore_session": w.tokens["ai"]})
    assert resp.status_code == 403
    assert resp.json()["detail"] == "tier_required:ai"


@pytest.mark.asyncio
async def test_soft_deleted_and_missing_user_hold_nothing(test_db):
    """user_has_tier: a soft-deleted row and a missing row are both False —
    same rule as user_subjects."""
    from tiers import user_has_tier

    await _make_user(test_db, "tier-gone", "ai")
    assert await user_has_tier("tier-gone", "user", "ai") is True
    await test_db.query(
        "UPDATE type::record('users', $id) SET deleted_at = time::now()",
        {"id": "tier-gone"},
    )
    assert await user_has_tier("tier-gone", "user", "base") is False
    assert await user_has_tier("tier-nobody", "user", "base") is False


# TEST-WHY: refused-principal — an admin's external key and a demoted admin's internal key are refused the admin role.
@pytest.mark.asyncio
async def test_only_the_internal_agent_key_carries_the_live_role(client, project_with_doc, test_db, admin_user):
    """An admin's WIDGET KEY stays bounded by the admin's stored tier (external
    keys resolve as 'user'), while the admin's INTERNAL agent key carries the
    live admin role — and loses it on the next call after a demotion."""
    from agent.keys import create_agent_key_row
    from api_key_auth import resolve_api_key

    pid, doc_id, admin_uid = project_with_doc
    _, admin_token = admin_user
    await test_db.query(
        "UPDATE type::record('users', $id) SET tier = 'base'", {"id": admin_uid},
    )
    resp = await client.post(
        "/api/api-keys",
        json={"document_id": doc_id, "label": "tier-key",
              "capabilities": ["widget"]},
        cookies={"lore_session": admin_token},
    )
    assert resp.status_code == 200, resp.text
    headers = {"Authorization": f"Bearer {resp.json()['token']}"}
    resp = await client.post("/api/widget/upload", files=_audio_files(), headers=headers)
    assert resp.status_code == 403 and resp.json()["detail"] == "tier_required:voice", resp.text

    internal_token, _, _ = await create_agent_key_row(admin_uid, pid)
    ctx = await resolve_api_key(internal_token, require="agent")
    assert ctx["user"]["role"] == "admin"
    await test_db.query(
        "UPDATE type::record('users', $id) SET role = 'user'", {"id": admin_uid},
    )
    ctx = await resolve_api_key(internal_token, require="agent")
    assert ctx["user"]["role"] == "user"


@pytest.mark.asyncio
async def test_mcp_preview_extractor_gates_key_owner(tier_world, test_db):
    """MCP preview_extractor refuses a below-tier key owner before any
    resolution — the gateway handler reads ctx['user'] (role-pinned)."""
    from fastapi import HTTPException
    from mcp_gateway.gateway_tools import _dispatch_preview_extractor

    ctx = {
        "user": {"user_id": "tier-base", "name": "b", "role": "user"},
        "project_id": tier_world.pid, "scope_root": "",
    }
    with pytest.raises(HTTPException) as exc:
        await _dispatch_preview_extractor({}, ctx)
    assert exc.value.status_code == 403
    assert exc.value.detail == "tier_required:ai"


@pytest.mark.asyncio
async def test_mcp_reprocess_file_gates_audio_for_key_owner(tier_world):
    """MCP reprocess_file on an audio ref refuses a base key owner with the
    exact voice detail (the same arm-gate as REST /retry)."""
    from fastapi import HTTPException
    from mcp_gateway.gateway_tools import _dispatch_reprocess_file

    ref_id = await tier_world.audio_ref("tier-base")
    ctx = {
        "user": {"user_id": "tier-base", "name": "b", "role": "user"},
        "user_id": "tier-base", "project_id": tier_world.pid, "scope_root": "",
        "auto_apply": True,  # a read-write key — the read-only refusal comes first
    }
    with pytest.raises(HTTPException) as exc:
        await _dispatch_reprocess_file({"document_id": ref_id}, ctx)
    assert exc.value.status_code == 403
    assert exc.value.detail == "tier_required:voice"


@pytest.mark.asyncio
async def test_mcp_upload_redeem_gates_audio_for_minting_user(tier_world):
    """An audio upload URL minted for a base key owner is refused at redeem
    (tier_required:voice); a voice owner's redeem is not a tier refusal."""
    from mcp_gateway.upload import MCP_UPLOAD_ROUTE_PREFIX, mint_upload_token

    for uid, refused in (("tier-base", True), ("tier-voice", False)):
        token, _exp, _jti = await mint_upload_token(
            project_id=tier_world.pid, document_id=tier_world.doc_id,
            filename="take.webm", title="take", mime="audio/webm", user_id=uid,
        )
        resp = await tier_world.client.post(
            f"{MCP_UPLOAD_ROUTE_PREFIX}{token}", files=_audio_files("take.webm"),
        )
        if refused:
            assert resp.status_code == 403, resp.text
            assert resp.json()["detail"] == "tier_required:voice"
        else:
            assert _tier_403(resp) is None, resp.text


@pytest.mark.asyncio
async def test_import_file_audio_arm_gates_key_owner(tier_world):
    """import_file's binary audio arm (shared by the Tool-API and the widget)
    refuses a base principal before any byte is saved or STT queued."""
    from fastapi import HTTPException
    from routes.tool_api.imports import _create_binary_reference

    with pytest.raises(HTTPException) as exc:
        await _create_binary_reference(
            WEBM_MAGIC, "take.webm", "take", tier_world.doc_id, tier_world.pid,
            {"user_id": "tier-base", "name": "b", "role": "user"},
        )
    assert exc.value.status_code == 403
    assert exc.value.detail == "tier_required:voice"


@pytest.mark.asyncio
async def test_generate_image_gates_ai_for_key_owner(tier_world):
    """tool_generate_image carries its own ai gate — a voice key owner calling
    the Tool-API directly is refused before ComfyUI is even consulted."""
    from fastapi import HTTPException
    from routes.tool_api.image_gen.tool import tool_generate_image

    from models import ToolGenerateImage

    ctx = {
        "user": {"user_id": "tier-voice", "name": "v", "role": "user"},
        "user_id": "tier-voice", "project_id": tier_world.pid, "scope_root": "",
    }
    with pytest.raises(HTTPException) as exc:
        await tool_generate_image(
            ToolGenerateImage(prompt="a cat", document_id=tier_world.doc_id), ctx,
        )
    assert exc.value.status_code == 403
    assert exc.value.detail == "tier_required:ai"


# ─── User-admin write paths ──────────────────────────────────────────────────


@pytest_asyncio.fixture
async def moderator_and_group(test_db):
    """A moderator with one own-group member + a foreign user."""
    mod_token = await _make_user(test_db, "tier-mod", "ai", role="moderator")
    await _make_user(test_db, "tier-member", "ai")
    await _make_user(test_db, "tier-foreign", "ai")
    await test_db.query(
        "UPDATE type::record('users', $id) SET moderator_id = 'tier-mod'",
        {"id": "tier-member"},
    )
    return mod_token


@pytest.mark.asyncio
async def test_moderator_sets_tier_on_own_group_member(client, moderator_and_group):
    """MANAGER_FIELDS includes tier: a moderator's PATCH on an own-group user
    writes it; the response row carries it."""
    resp = await client.patch(
        "/api/admin/users/tier-member", json={"tier": "voice"},
        cookies={"lore_session": moderator_and_group},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["tier"] == "voice"
