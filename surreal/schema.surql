-- Lore — SurrealDB Schema
-- Applied on backend startup (DEFINE ... IF NOT EXISTS is idempotent)
--
-- ARCH: every store runs at SurrealDB compatibility level 4. There a DEFINE FIELD
-- on a populated SCHEMAFULL table whose TYPE does not accept every existing value
-- — a new non-option field, option→non-option, a retype — is REFUSED unless it
-- says what existing rows hold:
--   DEFINE FIELD IF NOT EXISTS <f> ON <t> TYPE <T> DEFAULT <v>
--     MIGRATE EXISTING ROWS AS <t>_<f> USING $value ?? <v> FALLBACK <v>;
-- The same clause (a new <name>) carries a narrowing or a retype, with USING
-- converting $value. It re-runs cleanly on every boot, OVERWRITE fields included.
-- A bare DEFAULT + backfill `UPDATE` is not a substitute: the DEFINE itself fails,
-- apply_schema (backend/db_schema.py) logs `statement failed` and the deploy goes
-- red. Test-side twin: migrate_existing_rows() in tests/backend/helpers.py.

-- ─── Analyzers ────────────────────────────────────────────────────────────────
-- FTS analyzers (SurrealDB v3 FULLTEXT). snowball(russian) ONLY: a single analyzer
-- cannot chain two snowball filters (snowball(english), snowball(russian) double-stems
-- and corrupts both). Project is RU-primary; EN matches on surface form (the lowercased
-- token — snowball lowercases, so no separate `lowercase` filter). Title also gets
-- edgengram(3,10) for 3-char prefix matching; body omits it to avoid index bloat over
-- full document bodies. Consumed by search_documents (see search_documents in backend/routes/projects.py).
DEFINE ANALYZER IF NOT EXISTS lore_text_title
  TOKENIZERS class FILTERS snowball(russian), edgengram(3,10);
DEFINE ANALYZER IF NOT EXISTS lore_text_body
  TOKENIZERS class FILTERS snowball(russian);

-- ─── Users ────────────────────────────────────────────────────────────────────

DEFINE TABLE IF NOT EXISTS users SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS name          ON users TYPE string;
DEFINE FIELD IF NOT EXISTS email         ON users TYPE option<string>;
DEFINE FIELD OVERWRITE role          ON users TYPE string ASSERT $value IN ['admin', 'moderator', 'user'];
DEFINE FIELD IF NOT EXISTS password_hash ON users TYPE option<string>;
DEFINE FIELD IF NOT EXISTS pin_hash      ON users TYPE option<string>;
-- locked_doc_ids: the user's PERSONAL page-PIN-lock set (SYSTEM: page-lock,
-- backend/page_lock.py). Ids of documents THIS user locked behind their account
-- PIN; other members are unaffected (hiding from them is RBAC's job, not this
-- field). option<array<string>>, no default, deliberately NOT backfilled —
-- same SCHEMAFULL-UPDATE trap as `archived` on documents (:356-365): every
-- consumer reads NONE as "no locks".
DEFINE FIELD IF NOT EXISTS locked_doc_ids ON users TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS locked_doc_ids[*] ON users TYPE string;
DEFINE FIELD IF NOT EXISTS timezone      ON users TYPE option<string>;
-- agent_defaults: the user's PROFILE layer of the agent settings cascade (see
-- ARCH in backend/persona_settings.py) — one for all of the user's projects.
-- Each subfield is optional: NONE = inherit the admin default. Written only by
-- PATCH /api/cabinet/agent-defaults, validated against AGENT_KEYS + the ceilings.
DEFINE FIELD IF NOT EXISTS agent_defaults ON users TYPE option<object>;
DEFINE FIELD IF NOT EXISTS agent_defaults.chat_memory_budget ON users TYPE option<int>;
DEFINE FIELD IF NOT EXISTS agent_defaults.chat_recall_budget ON users TYPE option<int>;
DEFINE FIELD IF NOT EXISTS agent_defaults.chat_recall_turns  ON users TYPE option<int>;
DEFINE FIELD IF NOT EXISTS agent_defaults.chat_recall_query  ON users TYPE option<string>;
DEFINE FIELD IF NOT EXISTS agent_defaults.chat_memory_order  ON users TYPE option<string>;
DEFINE FIELD IF NOT EXISTS agent_defaults.keep_tool_trace    ON users TYPE option<bool>;
DEFINE FIELD IF NOT EXISTS agent_defaults.preload_defaults   ON users TYPE option<bool>;
-- created_by: which admin created the account (the moderator's group is the
-- closure over "who created whom"). option<string>, no default — a user created
-- outside create_user_admin (self-registered / seed / migrations) carries NONE.
-- Named created_by, NOT invited_by: pending_invites.invited_by already means
-- "the project owner who invited this email" — a different relation.
DEFINE FIELD IF NOT EXISTS created_by    ON users TYPE option<string>;
-- moderator_id: the user's group — the uid of the role='moderator' row that manages
-- them. Mutable by admin only (PATCH splits MANAGER_FIELDS/ADMIN_FIELDS in
-- routes/users.py). Legal ONLY on role='user' rows and only pointing at a
-- role='moderator' row — enforced in the handler (422), not here: a cross-row
-- ASSERT is not expressible on a field. Promotion clears it (flat groups, no
-- nesting); demote/delete of a moderator with members is refused with 409.
-- tier: the per-account capability ladder (see SYSTEM: capability-tiers,
-- backend/tiers.py) — base | voice | ai. One field on the user, NOT a grant:
-- grants are an additive allow-list; the tier is the restricting axis that
-- decides which costly features (voice → STT, ai → chat/agent/pipelines/image
-- gen) the account may START in ANY project. Instance role and project access
-- are two further, never-merged axes. OVERWRITE like `role` (carries an
-- ASSERT).
DEFINE FIELD OVERWRITE tier ON users TYPE string ASSERT $value IN ['base', 'voice', 'ai'] DEFAULT 'ai';
DEFINE FIELD IF NOT EXISTS moderator_id ON users TYPE option<string>;
DEFINE FIELD IF NOT EXISTS created_at    ON users TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS token_version ON users TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS updated_at    ON users TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS deleted_at    ON users TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS idx_users_email ON users FIELDS email UNIQUE;

-- ─── Model access (see SYSTEM: model-access, backend/model_access.py) ─────────
-- model_grants: ONE table carries all model access. `subject` is 'public',
-- 'mod:<moderator uid>' (the virtual moderator group, derived from
-- users.moderator_id — never stored), 'group:<groups id>' (an admin group),
-- 'tools' (every user's utility pickers, never the chat picker; grants nothing) or
-- 'hidden' (in no picker, for anyone; grants nothing; the turn gate ignores it).
-- Keyed by the gateway model id string; a model gone from the gateway keeps its rows.
DEFINE TABLE IF NOT EXISTS model_grants SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS model_id   ON model_grants TYPE string;
DEFINE FIELD IF NOT EXISTS subject    ON model_grants TYPE string;
DEFINE FIELD IF NOT EXISTS created_at ON model_grants TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS idx_model_grants_unique ON model_grants FIELDS model_id, subject UNIQUE;
DEFINE INDEX IF NOT EXISTS idx_model_grants_subject ON model_grants FIELDS subject;

-- model_order: the admin-set display order of models in the admin list and every
-- picker. Full-replaced by PUT /api/admin/model-order; a model with no row lists
-- after the placed ones, alphabetically.
DEFINE TABLE IF NOT EXISTS model_order SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS model_id ON model_order TYPE string;
DEFINE FIELD IF NOT EXISTS position ON model_order TYPE int;
DEFINE INDEX IF NOT EXISTS idx_model_order_model ON model_order FIELDS model_id UNIQUE;

-- model_parked_grants: the group subjects ('mod:' / 'group:') a model carried when it
-- went Hidden or Tools, kept for the admin to restore on the way back. Never a grant —
-- nothing outside the admin routes reads it. Deleted once the model leaves Hidden/Tools,
-- and with its subject (group delete, moderator demotion).
DEFINE TABLE IF NOT EXISTS model_parked_grants SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS model_id ON model_parked_grants TYPE string;
DEFINE FIELD IF NOT EXISTS subject  ON model_parked_grants TYPE string;
DEFINE INDEX IF NOT EXISTS idx_model_parked_unique ON model_parked_grants FIELDS model_id, subject UNIQUE;
DEFINE INDEX IF NOT EXISTS idx_model_parked_subject ON model_parked_grants FIELDS subject;

-- group_order: the admin-set display order of groups (admin and moderator alike, keyed
-- by subject) in the admin lists. Purely visual. Full-replaced by
-- PUT /api/admin/group-order; an unplaced group lists after the placed ones.
DEFINE TABLE IF NOT EXISTS group_order SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS subject  ON group_order TYPE string;
DEFINE FIELD IF NOT EXISTS position ON group_order TYPE int;
DEFINE INDEX IF NOT EXISTS idx_group_order_subject ON group_order FIELDS subject UNIQUE;

-- groups: ADMIN groups only (moderator groups are virtual). Hard-deleted together
-- with their group_members rows and their 'group:<id>' grants.
DEFINE TABLE IF NOT EXISTS groups SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS name       ON groups TYPE string;
DEFINE FIELD IF NOT EXISTS created_at ON groups TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS updated_at ON groups TYPE option<datetime>;

DEFINE TABLE IF NOT EXISTS group_members SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS group_id   ON group_members TYPE string;
DEFINE FIELD IF NOT EXISTS user_id    ON group_members TYPE string;
DEFINE FIELD IF NOT EXISTS created_at ON group_members TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS idx_group_members_unique ON group_members FIELDS group_id, user_id UNIQUE;
DEFINE INDEX IF NOT EXISTS idx_group_members_user ON group_members FIELDS user_id;

-- ─── App Meta (migration runner markers) ──────────────────────────────────────
-- WHY: created lazily by startup migrations (main.py); must be declared so a SELECT
-- against it on a fresh DB doesn't fail. surrealdb 2.0.0 raises NotFoundError on a query
-- to an undefined table (1.0.4 silently returned empty), which broke startup backfill.
DEFINE TABLE IF NOT EXISTS app_meta SCHEMALESS;

-- ─── User Preferences (per-user-per-project UI state) ────────────────────────

-- ARCH: the mode is set with ALTER, not with the DEFINE below. Why: `DEFINE TABLE IF NOT
-- EXISTS` is a no-op on an existing table, so it freezes whatever mode the table had when
-- its DATABASE was first created — and environments drifted apart on exactly that.
-- Until 2026-07-28 prod and the main dev DB were SCHEMALESS (created before this file said
-- SCHEMAFULL) while every test DB was SCHEMAFULL (created after). The DDL text was
-- therefore true in one environment and false in the other, and the `FLEXIBLE` line below
-- failed on EVERY prod boot because FLEXIBLE is legal only on a SCHEMAFULL table.
-- ALTER is idempotent and unconditional, so the file is authoritative again.
DEFINE TABLE IF NOT EXISTS user_preferences SCHEMAFULL;
ALTER TABLE user_preferences SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id     ON user_preferences TYPE string;
DEFINE FIELD IF NOT EXISTS project_id  ON user_preferences TYPE string;
-- INVARIANT: FLEXIBLE must survive any future edit to this line, and the line stays
-- OVERWRITE. Why: on a SCHEMAFULL table a plain `TYPE object` rejects every child it does
-- not declare, so a preferences save fails with "Found field 'preferences.<key>'" the
-- moment the UI adds a key. OVERWRITE rather than IF NOT EXISTS for the same reason the
-- table mode uses ALTER — an existing definition makes IF NOT EXISTS a no-op, so a field
-- once created without FLEXIBLE could never be repaired by this file.
DEFINE FIELD OVERWRITE preferences ON user_preferences TYPE object FLEXIBLE;
DEFINE FIELD IF NOT EXISTS updated_at  ON user_preferences TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS idx_uprefs_unique ON user_preferences FIELDS user_id, project_id UNIQUE;

-- ─── Telemetry Events (append-only diagnostics from live clients) ────────────
-- ARCH: generic queryable telemetry channel. Producers: collab reconnects,
-- perf/lag metrics, agent turn errors, and agent-tool usage (the @track_agent_tool
-- decorator on the Tool-API). `detail` is FLEXIBLE so the channel stays reusable
-- without schema churn per event type. Append-only — NO soft-delete; bounded by
-- retention (see telemetry_retention_task, 90d), not by `deleted_at`.

DEFINE TABLE IF NOT EXISTS telemetry_event SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS category   ON telemetry_event TYPE string;          -- 'collab' | 'perf' | 'agent' | 'agent_tool'
DEFINE FIELD IF NOT EXISTS kind       ON telemetry_event TYPE string;          -- e.g. 'close','reconnect','lag','sync-slow'
DEFINE FIELD IF NOT EXISTS user_id    ON telemetry_event TYPE string;
DEFINE FIELD IF NOT EXISTS project_id ON telemetry_event TYPE option<string>;
DEFINE FIELD IF NOT EXISTS entity_id  ON telemetry_event TYPE option<string>;
DEFINE FIELD IF NOT EXISTS detail     ON telemetry_event TYPE object FLEXIBLE; -- code, reason, attempt, delay, ms, conn, ua, …
DEFINE FIELD IF NOT EXISTS client_ts  ON telemetry_event TYPE option<datetime>;-- browser Date (optional — server events omit it)
DEFINE FIELD IF NOT EXISTS created_at ON telemetry_event TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS idx_telemetry_cat_time ON telemetry_event FIELDS category, created_at;
DEFINE INDEX IF NOT EXISTS idx_telemetry_user ON telemetry_event FIELDS user_id;

-- ─── Object access rollup (durable significance counters) ───────────────────
-- ARCH: one counter per (project_id, object_ref, day, actor, kind, user_id); the
-- record id IS that array, so a count is one UPSERT … SET count += 1 (see
-- backend/access_counts.py). Never purged — unlike telemetry_event.
-- object_ref: 'doc:<id>' (documents AND references), 'chat:<id>', 'mem:<id>'.
-- A reader of chat: rows MUST apply the chats wall (owner only).

DEFINE TABLE IF NOT EXISTS object_access_daily SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS project_id ON object_access_daily TYPE string;
DEFINE FIELD IF NOT EXISTS object_ref ON object_access_daily TYPE string;
DEFINE FIELD IF NOT EXISTS day        ON object_access_daily TYPE string;      -- YYYY-MM-DD, UTC
DEFINE FIELD IF NOT EXISTS actor      ON object_access_daily TYPE string ASSERT $value IN ['human','agent'];
DEFINE FIELD IF NOT EXISTS kind       ON object_access_daily TYPE string ASSERT $value IN ['open','read','exposure','edit'];
DEFINE FIELD IF NOT EXISTS user_id    ON object_access_daily TYPE string;
DEFINE FIELD IF NOT EXISTS count      ON object_access_daily TYPE int DEFAULT 0;
DEFINE INDEX IF NOT EXISTS idx_oad_project_day ON object_access_daily FIELDS project_id, day;

-- ─── Token usage ledger (one row per LLM call) ────────────────────────────────
-- see SYSTEM: token-usage (backend/token_usage.py). Chat rows are keyed
-- [dsh_session_id, turn, step] so a replayed frame overwrites; purged after 365d.
DEFINE TABLE IF NOT EXISTS token_usage SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id            ON token_usage TYPE option<string>;  -- NONE = system (digest)
DEFINE FIELD IF NOT EXISTS project_id         ON token_usage TYPE option<string>;
DEFINE FIELD IF NOT EXISTS session_id         ON token_usage TYPE option<string>;
DEFINE FIELD IF NOT EXISTS model              ON token_usage TYPE string;
DEFINE FIELD IF NOT EXISTS source             ON token_usage TYPE string;          -- 'chat' | 'extractor' | 'chat_topics' | 'image_refine' | 'digest' | 'unknown'
DEFINE FIELD IF NOT EXISTS day                ON token_usage TYPE string;          -- YYYY-MM-DD, UTC
DEFINE FIELD IF NOT EXISTS at                 ON token_usage TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS input_tokens       ON token_usage TYPE int;             -- uncached input only (disjoint counts)
DEFINE FIELD IF NOT EXISTS output_tokens      ON token_usage TYPE int;
DEFINE FIELD IF NOT EXISTS cache_read_tokens  ON token_usage TYPE int;
DEFINE FIELD IF NOT EXISTS cache_write_tokens ON token_usage TYPE int;
DEFINE INDEX IF NOT EXISTS idx_token_usage_day ON token_usage FIELDS day;
DEFINE INDEX IF NOT EXISTS idx_token_usage_day_user ON token_usage FIELDS day, user_id;

-- ─── Projects ─────────────────────────────────────────────────────────────────

DEFINE TABLE IF NOT EXISTS projects SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS name                 ON projects TYPE string;
-- User-facing description for the dashboard card. NOT project_context — that one
-- mirrors the index doc for the agent and is deliberately not a description.
DEFINE FIELD IF NOT EXISTS description          ON projects TYPE option<string>;
DEFINE FIELD IF NOT EXISTS status               ON projects TYPE string DEFAULT 'active' ASSERT $value IN ['active', 'paused', 'done'];
DEFINE FIELD IF NOT EXISTS project_context      ON projects TYPE option<string>;
DEFINE FIELD IF NOT EXISTS index_doc_id         ON projects TYPE option<string>;
DEFINE FIELD IF NOT EXISTS created_at           ON projects TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS last_accessed_doc_id ON projects TYPE option<string>;
DEFINE FIELD IF NOT EXISTS owner_id             ON projects TYPE option<string>;
-- Unified audiences: every grant the project makes beyond its member rows —
-- one {subject, access_level} per row. 'public' = every logged-in user
-- (readonly|commentator only; admin-only write — routes/projects.py
-- _guard_audiences), 'mod:<uid>' a moderator group, 'group:<id>' an admin
-- group.
DEFINE FIELD IF NOT EXISTS audiences ON projects TYPE array<object> DEFAULT [];
-- array<object> materializes `audiences.*` at the parent DEFINE — the children
-- need OVERWRITE to carry their type and ASSERT (gen_steps.* precedent below).
DEFINE FIELD OVERWRITE audiences.* ON projects TYPE object;
DEFINE FIELD OVERWRITE audiences.*.subject ON projects TYPE string;
DEFINE FIELD OVERWRITE audiences.*.access_level ON projects TYPE string ASSERT $value IN ['readonly', 'commentator', 'full'];
DEFINE FIELD IF NOT EXISTS voice_recording_doc_id ON projects TYPE option<string>;
-- Project-wide: references panel renders image refs as a gallery (true) or as plain cards.
DEFINE FIELD IF NOT EXISTS ref_image_preview     ON projects TYPE bool DEFAULT true;
-- Project-wide: links panel lists notes & chats (true) or documents only.
DEFINE FIELD IF NOT EXISTS links_show_sessions   ON projects TYPE bool DEFAULT false;
-- Project-wide: the formatting toolbar is docked above the editor (true) or floats on a selection.
DEFINE FIELD IF NOT EXISTS editor_toolbar        ON projects TYPE bool DEFAULT true
  MIGRATE EXISTING ROWS AS projects_editor_toolbar USING $value ?? true FALLBACK true;
DEFINE FIELD IF NOT EXISTS deleted_at            ON projects TYPE option<datetime>;

-- ─── Project Members ──────────────────────────────────────────────────────────

DEFINE TABLE IF NOT EXISTS project_members SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS project_id   ON project_members TYPE string;
DEFINE FIELD IF NOT EXISTS user_id      ON project_members TYPE string;
DEFINE FIELD OVERWRITE access_level ON project_members TYPE string ASSERT $value IN ['full', 'commentator', 'readonly'];
DEFINE FIELD IF NOT EXISTS last_accessed_doc_id ON project_members TYPE option<string>;
DEFINE INDEX IF NOT EXISTS idx_pm_project ON project_members FIELDS project_id;
DEFINE INDEX IF NOT EXISTS idx_pm_user    ON project_members FIELDS user_id;
DEFINE INDEX IF NOT EXISTS idx_pm_unique  ON project_members FIELDS project_id, user_id UNIQUE;

-- ─── Document shares — anonymous read-only public links ─────────────────────
-- A share publishes ONE document (scope='doc') or its whole subtree
-- (scope='subtree') as an anonymous, read-only link. The plaintext token IS
-- the URL segment (/s/:token) and is stored verbatim so the owner can re-copy /
-- re-send the link at any time. The public-share router resolves the token →
-- (project_id, root, scope) and derives the readable doc set via
-- scope.subtree_doc_ids (depth-capped 50 — see db.py).
--
-- INVARIANT(security): the public router is READ-ONLY by construction — no
-- write surface exists on /api/public/*. "Доступ для всех только чтение".
--
-- DECISION-PIN (plan "iridescent-wibbling-heron", override): the plaintext
-- token is stored, NOT hashed. The original plan stored only sha256(token) with
-- a "shown once" UX (mirroring api_keys). That model is security theater for a
-- PUBLIC link: the content is by design readable by ANYONE holding the URL, so
-- the URL is inherently leaky (browser history, proxy logs, Referer); and a DB
-- leak exposes the content directly — hashing the link protects nothing real
-- while breaking the legitimate "re-send the link anytime" UX. Contrast with
-- api_keys, where the token IS a secret credential (identity-bound, grants
-- writes) and "shown once + hash-only" is load-bearing. Why pinned: prevent a
-- future reflexive "hash it for safety" revert that would re-break the UX
-- without adding meaningful protection.

DEFINE TABLE IF NOT EXISTS document_shares SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS project_id  ON document_shares TYPE string;
DEFINE FIELD IF NOT EXISTS document_id ON document_shares TYPE string;
-- token: the plaintext public-link token (URL segment /s/:token). Stored
-- verbatim — see DECISION-PIN above for why hashing is not applied here.
DEFINE FIELD IF NOT EXISTS token       ON document_shares TYPE string;
DEFINE FIELD OVERWRITE     scope       ON document_shares TYPE string ASSERT $value IN ['doc','subtree'];
DEFINE FIELD IF NOT EXISTS created_at  ON document_shares TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS created_by  ON document_shares TYPE option<string>;
DEFINE FIELD IF NOT EXISTS deleted_at  ON document_shares TYPE option<datetime>;
-- Comments on the public link: anyone holding it may leave notes (never edit the
-- text). A subtree share's flag covers every document under it.
DEFINE FIELD IF NOT EXISTS allow_comments ON document_shares TYPE bool DEFAULT false;
-- The link's end date; both NONE = no end. Always written and cleared together
-- (routes/document_shares.py update_share).
-- expires_on: the day the owner picked (YYYY-MM-DD), shown back unchanged in any timezone.
-- expires_at: the start of the NEXT day in the picking user's timezone — the only
-- one compared with the clock (LIVE_SHARE_SQL in backend/share_guard.py).
DEFINE FIELD IF NOT EXISTS expires_on     ON document_shares TYPE option<string>;
DEFINE FIELD IF NOT EXISTS expires_at     ON document_shares TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS idx_dshare_doc     ON document_shares FIELDS document_id;
DEFINE INDEX IF NOT EXISTS idx_dshare_token   ON document_shares FIELDS token;
DEFINE INDEX IF NOT EXISTS idx_dshare_project ON document_shares FIELDS project_id;

-- ─── Pending invites (silent-invite queue) ───────────────────────────────────
-- Email-keyed project grant queued before user registration. Flushed at user
-- creation (see routes/users.py create_user_admin).

DEFINE TABLE IF NOT EXISTS pending_invites SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS email        ON pending_invites TYPE string;
DEFINE FIELD IF NOT EXISTS project_id   ON pending_invites TYPE string;
DEFINE FIELD OVERWRITE access_level ON pending_invites TYPE string ASSERT $value IN ['full', 'commentator', 'readonly'];
DEFINE FIELD IF NOT EXISTS invited_by   ON pending_invites TYPE string;
DEFINE FIELD IF NOT EXISTS created_at   ON pending_invites TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS idx_pi_email  ON pending_invites FIELDS email;
DEFINE INDEX IF NOT EXISTS idx_pi_unique ON pending_invites FIELDS email, project_id UNIQUE;

-- ─── Registration invites (invite-link tokens) ────────────────────────────────
-- Single-use, TTL-bounded tokens minted by admin|moderator for the /register/<token>
-- page (routes/invites.py). token_hash is
-- sha256 (never plaintext — same posture as api_keys); moderator_id pre-binds the
-- registered account to the minting moderator's group. Distinct from
-- pending_invites (email → project grant, flushed at user creation).

DEFINE TABLE IF NOT EXISTS registration_invites SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS token_hash    ON registration_invites TYPE string;
DEFINE FIELD IF NOT EXISTS invited_by    ON registration_invites TYPE string;
DEFINE FIELD IF NOT EXISTS moderator_id  ON registration_invites TYPE option<string>;
-- The tier the registered account starts at (see SYSTEM: capability-tiers).
-- option<string>: a mint that omits it registers at 'ai' (the historical
-- behaviour — invites predate tiers). The Literal on CreateInvite is
-- load-bearing BEFORE this ASSERT: register claims the invite before creating
-- the user, so a bad tier must 422 at MINT, not burn the invite at register.
DEFINE FIELD OVERWRITE tier ON registration_invites TYPE option<string> ASSERT $value IS NONE OR $value IN ['base', 'voice', 'ai'];
DEFINE FIELD IF NOT EXISTS created_at    ON registration_invites TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS expires_at    ON registration_invites TYPE datetime;
DEFINE FIELD IF NOT EXISTS used_at       ON registration_invites TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS used_by       ON registration_invites TYPE option<string>;
DEFINE INDEX IF NOT EXISTS idx_reginv_token ON registration_invites FIELDS token_hash UNIQUE;

-- ─── Documents ────────────────────────────────────────────────────────────────

-- ARCH: mode set with ALTER — same drift and same reasoning as `user_preferences` above
-- (prod was SCHEMALESS, every test DB SCHEMAFULL, and `IF NOT EXISTS` could never
-- reconcile them). See that block.
DEFINE TABLE IF NOT EXISTS documents SCHEMAFULL;
ALTER TABLE documents SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS project_id ON documents TYPE string;
DEFINE FIELD IF NOT EXISTS parent_id  ON documents TYPE option<string>;
DEFINE FIELD IF NOT EXISTS title      ON documents TYPE string;
DEFINE FIELD IF NOT EXISTS content    ON documents TYPE option<string>;
DEFINE FIELD IF NOT EXISTS path       ON documents TYPE string;
DEFINE FIELD IF NOT EXISTS is_index   ON documents TYPE bool DEFAULT false;
DEFINE FIELD IF NOT EXISTS created_at ON documents TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS updated_at  ON documents TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS last_editor_id   ON documents TYPE option<string>;
DEFINE FIELD IF NOT EXISTS last_editor_name ON documents TYPE option<string>;
-- Reference author attribution: the identity + denormalized nickname of the user who
-- CREATED a reference, so the RefCard meta row can show the creator's nick for someone
-- else's reference. Distinct from last_editor_*
-- (which flips to whoever edited last). Written ONLY by the reference creation chokepoint
-- (documents_service.create_reference_row); non-reference documents leave it unset.
-- WHY denormalized name (not a join on users): the reference panel lists tens of rows and
-- resolving each created_by against `users` would be an N+1 on every LIST. A later user
-- rename leaves a stale nickname on old references — the same accepted tradeoff as
-- last_editor_name. option<string> with NO non-option DEFAULT, so a row predating it reads
-- NONE = "no author" (impersonal/legacy paths) — the UI renders nothing for it
-- (no "System"/"Unknown" label). Deliberately NOT backfilled: a table-wide
-- `UPDATE documents` re-validates each record against SCHEMAFULL and dies on legacy rows
-- carrying pre-SCHEMAFULL fields (see the archived comment at :209-225).
DEFINE FIELD IF NOT EXISTS created_by      ON documents TYPE option<string>;
DEFINE FIELD IF NOT EXISTS created_by_name ON documents TYPE option<string>;
DEFINE FIELD IF NOT EXISTS deleted_at       ON documents TYPE option<datetime>;
-- INVARIANT: sort_key is option<string> (NOT a non-option DEFAULT). Why: a
-- non-option DEFAULT only applies on CREATE; pre-existing rows keep NONE and
-- every later UPDATE coerce-fails silently (flush_to_db swallows it). option<>
-- avoids that trap.
DEFINE FIELD IF NOT EXISTS sort_key   ON documents TYPE option<string>;
-- ─── Phase-3: config & knowledge as documents (plan stage-1 §3.4) ───────────
-- is_system marks the reserved agent-brain subtree. option<bool> DEFAULT false:
-- option-typed (NOT a non-option DEFAULT) to avoid the silent-write trap noted
-- for sort_key above.
DEFINE FIELD IF NOT EXISTS is_system   ON documents TYPE option<bool> DEFAULT false;
-- system_role names the doc's place in the reserved subtree: the always-injected
-- skeleton (system_root | system_prompt (Personas folder) | rules_folder |
-- skills_folder) plus the seeded-but-never-injected Memory
-- folder (memory_folder). The legacy leaf roles
-- (persona/rules/skill/knowledge) were cleared to NONE by a one-time migration
-- (since retired with the applied past) — personas are positional (direct children
-- of the Personas folder) and folder children are plain docs (system_role = NONE).
-- `memory_persona` is the one legacy value still present in the data: a one-time
-- retirement migration TOMBSTONED those rows and KEPT the tag (it was that
-- migration's WHERE key, and the row had to stay recoverable — see its
-- INVARIANT(tombstone-not-drop)). So it is never LIVE, but a `system_role NOT IN
-- <vocabulary>` sweep would still hit it. The Tools/Comfy roles (tools_folder |
-- comfy | comfy_prompt | comfy_workflow | comfy_settings) sit in the same state:
-- the Comfy config became instance admin settings and a one-time migration
-- tombstoned those rows with the tag kept. `knowledge_folder` too: a Knowledge
-- folder holding user content became a plain child of Rules, an empty one was
-- tombstoned with the tag kept. Only meaningful on is_system docs.
DEFINE FIELD IF NOT EXISTS system_role ON documents TYPE option<string>;
-- ARCH (plan reference-archive-v2): `archived` is the staged-delete (archive) flag for
-- references. option<bool> DEFAULT false (NOT a non-option DEFAULT) to avoid the
-- NONE-coerce-on-UPDATE silent-write trap noted for sort_key above (:192-201) and the
-- is_system pattern (:201). Rows predating the field keep NONE and are NOT backfilled:
-- every consumer reads NONE as "live" (`archived != true` in the LIST filter,
-- `_archived_sink_key` in the sort), so a sweep buys nothing. A backfill migration was
-- written and removed — a table-wide `UPDATE documents` re-validates each record against
-- SCHEMAFULL and dies on legacy rows carrying pre-SCHEMAFULL fields ("Found field
-- 'position', but no such field exists"), which crash-looped the backend at startup.
DEFINE FIELD IF NOT EXISTS archived     ON documents TYPE option<bool> DEFAULT false;
-- ARCH: `chats_unindexed` hides this
-- document's subtree's chats from chat recall called OUTSIDE the subtree, and
-- from the chat LIST while the open document is outside it (a client projection,
-- useSortedSessions: the list is fetched once per project) —
-- read-time, subtree-wide, viewer-relative (the flag is NEVER copied onto
-- chats, so moving a chat or a subtree across the boundary changes visibility
-- with no write). Digest opts out and keeps reading; the indexer ignores it
-- (inside-subtree viewers still search the index). option<bool> DEFAULT false
-- and deliberately NOT backfilled — same SCHEMAFULL UPDATE trap as `archived`
-- above; the reader asks `chats_unindexed = true`, so NONE counts as false.
DEFINE FIELD IF NOT EXISTS chats_unindexed ON documents TYPE option<bool> DEFAULT false;
-- DEBT: `chats_unlisted` is dead: no code reads or writes it, `chats_unindexed`
-- governs the chat list too. Why deferred: DEFAULT false stored it on rows, and
-- with the field removed SCHEMAFULL refuses every UPDATE of such a row ("Found
-- field 'chats_unlisted', but no such field exists"), while the table-wide
-- UNSET that would clear them dies on legacy rows (see `archived` above).
DEFINE FIELD IF NOT EXISTS chats_unlisted ON documents TYPE option<bool> DEFAULT false;
-- Document inbox (SYSTEM: inbox): the unread
-- flag on a reference that arrived from OUTSIDE (a widget key or an MCP key over
-- the gateway). `unread_for` = the RECIPIENT user id (the key owner). Written
-- ONLY by backend/inbox.py::mark_arrived, and ONLY on is_reference=true rows
-- (see the chat_sessions twin for the note half). option<string> with NO
-- non-option DEFAULT — NONE = "not unread"; deliberately NOT backfilled.
DEFINE FIELD IF NOT EXISTS unread_for   ON documents TYPE option<string>;
DEFINE INDEX IF NOT EXISTS idx_documents_unread
    ON documents FIELDS project_id, unread_for;
DEFINE INDEX IF NOT EXISTS idx_documents_chats_unindexed
    ON documents FIELDS project_id, chats_unindexed;

-- ─── Project memory (plan project-memory-mvp §1 / design record P8, P12) ────
-- A FACT doc: one document per distilled fact (Order 2 — the entity level was
-- deleted; there is one identity level, not two). A fact lives in the project's
-- single reserved `Memory` folder. Its `content` IS the fact (authored prose, never
-- a projection), and `mem` carries the fact's metadata (provenance, retirement,
-- version history). Both memory flags are option<...> with NO non-option DEFAULT —
-- a row predating them reads NONE, which every consumer reads as "not a memory
-- doc". Deliberately NOT backfilled: a table-wide `UPDATE documents` re-validates
-- each row against SCHEMAFULL and dies on legacy rows carrying pre-SCHEMAFULL
-- fields, which crash-looped the backend at startup (see the `archived` comment
-- above — that backfill was written and removed).
DEFINE FIELD IF NOT EXISTS is_memory       ON documents TYPE option<bool> DEFAULT false;
-- `mem_active` labels a LIVE fact vs a RETIRED one. Top-level (not inside `mem`)
-- because memory/stats.py reads it as the label and idx_documents_memory indexes it
-- as the "retired facts still in this project" sweep axis.
-- INVARIANT: retirement SOFT-DELETES (`_retire_fact` sets `deleted_at` in the same
-- UPDATE as `mem_active = false`) — `deleted_at` is the ONE invisibility axis every
-- reader filters on; `mem_active` never hides a fact, it only tells a merge-retirement
-- apart from a user deletion.
-- Why: two invisibility axes on one table are a defect class — readers filtered
-- `deleted_at` project-wide and kept forgetting the memory-only `mem_active` clause,
-- which leaked retired facts into search_materials AND _allowed_fact_ids.
-- INVARIANT: `mem_active` has THREE states and therefore NO `DEFAULT false` — unlike
-- `is_memory` one line above. NONE = "not a memory doc at all"; true = a live fact;
-- false = a retired fact (superseded or merged-away, kept for link stability).
-- Why: the asymmetry with `is_memory` reads as an oversight, and "fixing" it to
-- `DEFAULT false` would stamp every ordinary document in the project as a retired
-- memory fact — they would all enter idx_documents_memory, and the "retired facts
-- still in this project" sweep this index exists for would return the whole
-- document table. A fact is born `true` at apply time (`_create_fact`); retirement
-- is the only thing that sets it `false`.
DEFINE FIELD IF NOT EXISTS mem_active      ON documents TYPE option<bool>;
-- The fact's metadata: provenance (the references it came from — D8 recoverability),
-- survivor-selection fields, the retirement triple, and the version history the
-- on-request `get_claim_history` channel serves. FLEXIBLE (like file_meta) because a
-- SCHEMAFULL object requires every nested field declared and the whole UPDATE fails
-- on an undeclared one, and the history chain is a list of objects whose shape this
-- module owns and the schema should not freeze.
-- INVARIANT: a fact's body (`content`) IS the fact — there is no second content
-- model inside `mem`. Order 2 deleted `mem.claims[]` (the entity-level source of
-- truth) and the render projection that turned it into a body; the body is now
-- authored prose, so an apply never re-derives it.
DEFINE FIELD IF NOT EXISTS mem             ON documents TYPE option<object> FLEXIBLE;
-- The consolidation cursor (plan 1784300000000-memory-incremental-runs): the stamp
-- that makes a run incremental WITHOUT run state (ARCH P11 — deliberately NO runs
-- table). `mem_consolidated_at` = when a run consumed the reference;
-- `mem_consolidated_run` = which run consumed it (provenance symmetry with
-- `claim.run_id`). Both are option<...> with NO non-option DEFAULT, so a row
-- predating them reads NONE = "not yet consumed" (exactly like is_memory/archived
-- above — a backfill re-validates every row against SCHEMAFULL and crash-loops the
-- backend, see the archived comment at :209-217).
-- INVARIANT: a stamp is written ONLY on reference rows (is_reference=true); a stamp
-- on a non-reference is meaningless and is never written (enforced at
-- backend/memory/task_builder.py `next_reference`).
-- Why: the cursor is what keeps "resume is the absence of a feature" true — a run
-- that dies mid-way leaves its references unstamped, so the next
-- `consolidate_memory` simply continues; and an upload added next month is the only
-- thing a later run reads. Writing the stamp when the AGENT says it is done with a
-- reference (next_reference), not on apply, is the accepted crash window: a stamp
-- never precedes the apply that justifies it.
DEFINE FIELD IF NOT EXISTS mem_consolidated_at  ON documents TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS mem_consolidated_run ON documents TYPE option<string>;
-- The cursor that walks INSIDE a reference: how many WINDOWS of it the current run has
-- consumed. `content` is sliced on the way OUT (backend/memory/_window.slice_windows),
-- and this field records progress so a multi-window reference is served one window per
-- portion.
-- `mem_consolidated_at` is written only when the LAST window completes; until then each
-- `next_reference` advances `mem_window_done` and serves the next window of the SAME row.
-- option<int>, NO default ⇒ a row predating it reads NONE = "no windows consumed yet"
-- (exactly like the two fields above — a backfill re-validates against SCHEMAFULL and
-- crash-loops the backend the same way, see the archived comment at :209-217).
-- INVARIANT: cleared to NONE TOGETHER with the two stamp fields by EVERY writer of the
-- run cursor — _clear_consumed_stamps, reopen_consolidation, and files_service's
-- reprocess (which also replaces `content`). Why: a window cursor that survives a
-- clear silently drops material — the reference resumes at window 3 and never re-reads
-- windows 1-2 — so all three cursor fields clear as one (tested as the FIELD, not a
-- "looks fine" re-run). Written ONLY on reference rows (is_reference=true), alongside
-- the stamp; a value on a non-reference is meaningless. Resumed by absence: NONE means
-- window 0 is next, identical to a freshly-seeded reference.
DEFINE FIELD IF NOT EXISTS mem_window_done    ON documents TYPE option<int>;
-- A digest report names the binding that wrote it and the instant its material ends.
-- The next run's lower bound is the max `digest_covered_until` over live children of
-- the binding's target with that `digest_config_id` — no separate cursor state, so
-- deleting a report re-covers its window. NONE on every non-report document.
DEFINE FIELD IF NOT EXISTS digest_config_id     ON documents TYPE option<string>;
DEFINE FIELD IF NOT EXISTS digest_covered_until ON documents TYPE option<datetime>;

-- ─── Document properties ─────────────────────────────────────────────────────
-- The YAML header projection: a document's `content` MAY open with a `---`
-- frontmatter block (the persona grammar, backend/doc_properties.py); `props`
-- is that block parsed, `props_error` names a parse failure so a typo'd header
-- is visible, not dropped. INVARIANT: the header in `content` is the ONLY
-- source of truth — these two fields are its projection with exactly ONE
-- writer (the content_flushed subscriber), because a second writer of one fact
-- drifts silently (see the edges.py header argument). `props` is FLEXIBLE like
-- `mem` above: the header's nested shape is the authors', not the schema's.
-- option<...> with NO non-option DEFAULT and NO backfill: a row predating the
-- field, or one of the skipped kinds (references, the agent brain, help pages,
-- html artifacts), reads NONE = "no projection" — a table-wide UPDATE
-- re-validates legacy rows against SCHEMAFULL and crash-loops the backend
-- (same class as the `archived` backfill removed above).
DEFINE FIELD IF NOT EXISTS props       ON documents TYPE option<object> FLEXIBLE;
DEFINE FIELD IF NOT EXISTS props_error ON documents TYPE option<string>;

DEFINE INDEX IF NOT EXISTS idx_documents_path ON documents FIELDS project_id, path UNIQUE;
DEFINE INDEX IF NOT EXISTS idx_documents_project_deleted ON documents FIELDS project_id, deleted_at;
DEFINE INDEX IF NOT EXISTS idx_documents_sibling_order ON documents FIELDS project_id, parent_id, sort_key;
DEFINE INDEX IF NOT EXISTS idx_documents_system ON documents FIELDS project_id, is_system, system_role;
-- "retired facts still in this project" — the sweep axis. There is ONE memory space
-- per project (design P12), so no scope column participates.
DEFINE INDEX IF NOT EXISTS idx_documents_memory ON documents FIELDS project_id, is_memory, mem_active;
-- FTS: one index per field (a FULLTEXT index is strictly ONE field). The cross-index
-- OR in search_documents pairs each field to its index via the numbered match operator
-- (title @0@ $q OR content @1@ $q). No BM25/HIGHLIGHTS: ranking stays Python match_count
-- (see search_documents in backend/routes/projects.py), so these stay lean.
DEFINE INDEX IF NOT EXISTS idx_documents_fts_title
  ON documents FIELDS title   FULLTEXT ANALYZER lore_text_title CONCURRENTLY;
DEFINE INDEX IF NOT EXISTS idx_documents_fts_content
  ON documents FIELDS content FULLTEXT ANALYZER lore_text_body  CONCURRENTLY;


-- ─── Checkpoints ──────────────────────────────────────────────────────────────

DEFINE TABLE IF NOT EXISTS checkpoints SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS document_id  ON checkpoints TYPE string;
-- option<string> is correct for fresh DBs; existing DBs created with `TYPE string`
-- need DEFINE FIELD OVERWRITE (IF NOT EXISTS won't redefine) — see
-- migrations/migrate_cp_content_nullout.py before nulling inline content.
DEFINE FIELD IF NOT EXISTS content      ON checkpoints TYPE option<string>;
DEFINE FIELD IF NOT EXISTS content_ref  ON checkpoints TYPE option<string>;
DEFINE FIELD IF NOT EXISTS label        ON checkpoints TYPE option<string>;
DEFINE FIELD IF NOT EXISTS comment      ON checkpoints TYPE option<string>;
DEFINE FIELD IF NOT EXISTS content_hash ON checkpoints TYPE option<string>;
-- INVARIANT: tables_json + tables_hash capture the FULL table state (getMap('tables')):
-- ids, column widths and cell text, so a restore rebuilds tables identically. Stored
-- INLINE (not in a blob) — tables are small relative to document text and inline keeps
-- restore a single read. Why: snapshots previously dropped the tables Yjs subtree, so a
-- restore showed flat GFM or orphan-anchor errors instead of an editable table block.
DEFINE FIELD IF NOT EXISTS tables_json  ON checkpoints TYPE option<string>;
DEFINE FIELD IF NOT EXISTS tables_hash  ON checkpoints TYPE option<string>;
DEFINE FIELD IF NOT EXISTS created_by   ON checkpoints TYPE option<string>;
DEFINE FIELD IF NOT EXISTS created_at   ON checkpoints TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS deleted_at   ON checkpoints TYPE option<datetime>;

DEFINE INDEX IF NOT EXISTS idx_checkpoints_doc ON checkpoints FIELDS document_id;
DEFINE INDEX IF NOT EXISTS idx_checkpoints_doc_deleted ON checkpoints FIELDS document_id, deleted_at;
-- Index-serves the backfill/nullout predicates `content_ref IS NONE` and
-- `content IS NOT NONE AND content_ref IS NONE` (jobs/tasks.backfill_cp_blobs_task,
-- nullout_inline_content_task, migrate_cp_content_nullout). Why: those run on recurring
-- crons against an unboundedly-growing table; without this index each pass full-scans
-- checkpoints even after convergence (0 matching rows).
DEFINE INDEX IF NOT EXISTS idx_checkpoints_content_ref ON checkpoints FIELDS content_ref;

-- ─── Document History (creation + first-edit-per-user log) ──────────────────
-- INVARIANT: one `edited` row per (document_id, user_id), enforced by the unique
-- index, not application code. Why: a SELECT-then-INSERT check is a check-then-act
-- race across replicas/multiplexed sessions; the DB-level unique constraint is the
-- only correct gate. log_first_edit attempts the insert and treats a unique-index
-- violation as a no-op (idempotent).

DEFINE TABLE IF NOT EXISTS document_history SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS document_id ON document_history TYPE string;
DEFINE FIELD IF NOT EXISTS user_id      ON document_history TYPE option<string>;
DEFINE FIELD IF NOT EXISTS user_name    ON document_history TYPE string;
DEFINE FIELD IF NOT EXISTS action       ON document_history TYPE string
    ASSERT $value IN ['created', 'edited'];
DEFINE FIELD IF NOT EXISTS created_at   ON document_history TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS idx_dh_doc ON document_history FIELDS document_id;
DEFINE INDEX IF NOT EXISTS idx_dh_doc_user_action ON document_history FIELDS document_id, user_id, action UNIQUE;

-- ─── Checkpoint Blobs (content-addressable, immutable, NEVER deleted) ──────────
-- ARCH: Two-layer storage — thin checkpoint rows reference immutable compressed
-- blobs. Dedup is global (id = sha256 of the original content). Blobs are never
-- deleted; only AUTO checkpoint rows may be thinned (soft-delete). Phase 0
-- diagnostic showed dedup+zstd alone achieves 82.9% reduction (3.8MB→668KB) —
-- delta chains are not needed (kill criterion met).
-- INVARIANT: blobs are immutable and never deleted; identical content is stored
-- once (id = sha256 of the full content, never of a diff). Why: data layer must
-- preserve every version forever (user rule); dedup keyed on full-content hash
-- bounds growth.

DEFINE TABLE IF NOT EXISTS cp_blobs SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS kind       ON cp_blobs TYPE string DEFAULT 'full'
    ASSERT $value IN ['full', 'delta'];
DEFINE FIELD IF NOT EXISTS base_ref   ON cp_blobs TYPE option<string>;
DEFINE FIELD IF NOT EXISTS depth      ON cp_blobs TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS data       ON cp_blobs TYPE bytes;
DEFINE FIELD IF NOT EXISTS size       ON cp_blobs TYPE int;
DEFINE FIELD IF NOT EXISTS created_at ON cp_blobs TYPE datetime DEFAULT time::now();

-- Edge: document links to a document (content reference, including ref-docs)
-- WHY: TYPE RELATION required for RELATE statements in SurrealDB v3+. Without
-- it RELATE fails with "Found record: ... which is a relation, but expected a
-- NORMAL". Existing legacy DBs created this as a NORMAL SCHEMALESS table and
-- silently accepted RELATE — fresh DBs (CI) reject it.
DEFINE TABLE IF NOT EXISTS doc_mentions TYPE RELATION SCHEMAFULL;
DEFINE FIELD OVERWRITE in  ON doc_mentions TYPE record<documents>;
DEFINE FIELD IF NOT EXISTS out ON doc_mentions TYPE record<documents>;
-- Typed edges: content-derived kind on the stored edge —
-- 'mention' ([t](target)) vs 'transclusion' (![t](target), incl. ref: embeds).
-- DEFAULT 'mention' keeps pre-backfill rows READABLE, not retro-filled (SurrealDB
-- DEFAULT never touches existing rows) — the /edges read coalesces NONE →
-- 'mention' and the runner entry edge_kinds_backfill re-runs the rebuild.
-- Field-backed kinds (attachment/note) are PROJECTED at read time
-- from their indexed fields, never stored here — see backend/edges.py.
DEFINE FIELD OVERWRITE kind ON doc_mentions TYPE string DEFAULT 'mention'
    ASSERT $value IN ['mention', 'transclusion'];

-- ─── API Keys ────────────────────────────────────────────────────────────────

DEFINE TABLE IF NOT EXISTS api_keys SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id      ON api_keys TYPE string;
DEFINE FIELD IF NOT EXISTS project_id   ON api_keys TYPE string;
-- document_id is the universal scope root (one field, three cases):
--   - widget capability: the single document the key is bound to (always set);
--   - agent capability, user-issued: the subtree root the key is sandboxed to
--     (= the doc it was issued from; plan "glimmering-knitting-pebble");
--   - agent capability, internal (Pi driver): '' = whole project.
DEFINE FIELD IF NOT EXISTS document_id  ON api_keys TYPE string;
DEFINE FIELD IF NOT EXISTS token_hash   ON api_keys TYPE string;
DEFINE FIELD IF NOT EXISTS label        ON api_keys TYPE string;
DEFINE FIELD IF NOT EXISTS created_at   ON api_keys TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS last_used_at ON api_keys TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS expires_at   ON api_keys TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS deleted_at   ON api_keys TYPE option<datetime>;
-- capabilities (plan "glimmering-knitting-pebble"): ONE key row carries a
-- non-empty subset of {widget, agent} — which auth surfaces accept the token.
-- Replaces key_kind (removed by migration api_keys_drop_key_kind; pre-release,
-- no legacy rows to backfill). ALLINSIDE, not IN — IN has
-- different (membership) semantics for array operands.
DEFINE FIELD OVERWRITE capabilities ON api_keys TYPE array<string>
	ASSERT array::len($value) > 0 AND $value ALLINSIDE ['widget', 'agent'];
-- internal (same plan): marks keys minted by the Pi-driver path — excluded from
-- every user-facing list and from the doc-tree indicator. Explicit flag, NOT a
-- label heuristic: label is pure display.
DEFINE FIELD IF NOT EXISTS internal ON api_keys TYPE bool DEFAULT false;
-- auto_apply (plan mcp-gateway-ergonomics-v2 Slice 3): a per-key grant that lets
-- the MCP gateway auto-apply writes (loop-closing autonomy). `bool DEFAULT false`
-- (NOT option<bool>): the field MUST always be a defined bool — the grant is a real
-- per-key decision read on every mutating call. A migration failure that left a
-- granted key's row reading None would silently neutralize its grant (the gateway
-- treats only an explicit True as granted) and that is hard to diagnose. crash-on-
-- missing-config: do NOT null-coalesce over an option in code — that hides a
-- migration that did not take. Live-verified: a pre-migration key reads `false`.
DEFINE FIELD IF NOT EXISTS auto_apply   ON api_keys TYPE bool DEFAULT false;
-- project_skills: the key's holder is served the project's own skills over MCP
-- (mcp_gateway/skills.py). Only an explicit true grants.
DEFINE FIELD IF NOT EXISTS project_skills ON api_keys TYPE bool DEFAULT false
  MIGRATE EXISTING ROWS AS api_keys_project_skills USING $value ?? false FALLBACK false;
-- chat_session_id: the discriminator of the per-chat-session STANDING agent
-- key (the driver's tool credential) — one api_keys row per chat session,
-- minted on first use, revoked on session delete and on access-level change.
-- NONE on every other key kind (run keys, user-issued keys); label is pure
-- display and NEVER a discriminator, so no other key kind can adopt a
-- session row and the session lookup can adopt no other kind.
DEFINE FIELD IF NOT EXISTS chat_session_id ON api_keys TYPE option<string>;

DEFINE INDEX IF NOT EXISTS idx_apikeys_user ON api_keys FIELDS user_id;
DEFINE INDEX IF NOT EXISTS idx_apikeys_doc  ON api_keys FIELDS document_id;
DEFINE INDEX IF NOT EXISTS idx_apikeys_token_hash ON api_keys FIELDS token_hash;
DEFINE INDEX IF NOT EXISTS idx_apikeys_chat_session ON api_keys FIELDS chat_session_id;

-- ─── Chat Sessions ────────────────────────────────────────────────────────────

DEFINE TABLE IF NOT EXISTS chat_sessions SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS project_id       ON chat_sessions TYPE string;
DEFINE FIELD IF NOT EXISTS document_id      ON chat_sessions TYPE option<string>;
DEFINE FIELD IF NOT EXISTS user_id          ON chat_sessions TYPE string;
DEFINE FIELD IF NOT EXISTS title            ON chat_sessions TYPE string DEFAULT '';
DEFINE FIELD IF NOT EXISTS model            ON chat_sessions TYPE string DEFAULT '';
DEFINE FIELD IF NOT EXISTS system_prompt_id    ON chat_sessions TYPE option<string>;
-- Per-session reasoning effort (plan reasoning-effort-selector): option<string>,
-- NOT string DEFAULT '' like `model` — null must be representable (null = Default,
-- the harness materializes the adapter default). Validated at PATCH time against
-- the target model's advertised list (models_catalog.advertised_effort_levels).
DEFINE FIELD IF NOT EXISTS reasoning_effort    ON chat_sessions TYPE option<string>;
-- (API param reference_id is preserved — see models.py AliasChoices.)
DEFINE FIELD IF NOT EXISTS created_at       ON chat_sessions TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS updated_at       ON chat_sessions TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS deleted_at       ON chat_sessions TYPE option<datetime>;

DEFINE INDEX IF NOT EXISTS idx_chatsessions_user_project ON chat_sessions FIELDS user_id, project_id;
DEFINE INDEX IF NOT EXISTS idx_chatsessions_user_document ON chat_sessions FIELDS user_id, project_id, document_id;
-- INVARIANT: document_id-leading index for the cascade-delete scan
-- (`chat_sessions WHERE document_id = $did`). Why: the two indexes above lead with
-- user_id, so a document_id-only predicate can't use them → full-table TableScan on
-- document delete. See cascade.py phase-1 reads.
DEFINE INDEX IF NOT EXISTS idx_chatsessions_document ON chat_sessions FIELDS document_id, deleted_at;

-- ARCH: an AI chat is ONE linear chain per
-- session — turns only append (parent_id = the live tail; a non-tail parent
-- is refused 409), and a fork is its OWN chat_sessions row holding a COPY of
-- the shared prefix (origin_id keeps row identity across copies; the switcher
-- reads it). Note chats keep their reply tree (parent_id = the replied-to
-- note), which nothing forks.
DEFINE TABLE IF NOT EXISTS messages SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS chat_id    ON messages TYPE string;
DEFINE FIELD IF NOT EXISTS parent_id  ON messages TYPE option<string>;
DEFINE FIELD IF NOT EXISTS role       ON messages TYPE string ASSERT $value IN ['user', 'assistant'];
DEFINE FIELD IF NOT EXISTS content    ON messages TYPE string DEFAULT '';
DEFINE FIELD IF NOT EXISTS images     ON messages TYPE option<array>;
-- Files the person dropped on the AI chat: a RECORD that they were attached
-- (they live in the sender's sandbox workspace, never in Lore storage).
-- WHY array<object>: a bare `array` makes `files[*]` type any, and SurrealDB v4
-- refuses sub-fields under it ("only an object holds a field").
DEFINE FIELD IF NOT EXISTS files      ON messages TYPE option<array<object>>;
DEFINE FIELD IF NOT EXISTS files[*].id   ON messages TYPE string;
DEFINE FIELD IF NOT EXISTS files[*].name ON messages TYPE string;
DEFINE FIELD IF NOT EXISTS files[*].size ON messages TYPE int;
DEFINE FIELD IF NOT EXISTS files[*].mime ON messages TYPE string;
DEFINE FIELD IF NOT EXISTS files[*].path ON messages TYPE string;
DEFINE FIELD IF NOT EXISTS model      ON messages TYPE option<string>;
DEFINE FIELD IF NOT EXISTS created_at ON messages TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS deleted_at ON messages TYPE option<datetime>;
-- Stamped by the user-facing edit (PATCH /messages); content is rewritten in place, so
-- this is the only trace an edit leaves. Read by last_activity_at (chat-topics window).
DEFINE FIELD IF NOT EXISTS edited_at  ON messages TYPE option<datetime>;
-- The display name an ANONYMOUS note author typed (author_id = anon_<hash>, never
-- a users row); NONE for members, whose name is read from users.
DEFINE FIELD IF NOT EXISTS author_name ON messages TYPE option<string>;
DEFINE INDEX IF NOT EXISTS idx_messages_chat ON messages FIELDS chat_id;
DEFINE INDEX IF NOT EXISTS idx_messages_chat_deleted ON messages FIELDS chat_id, deleted_at;
-- The non-owner leaf-delete guard scans parent_id (has-live-reply check in
-- _soft_delete_leaf_guarded, backend/routes/chat/messages.py); the owner
-- cascade walks a pre-loaded map, not this query.
DEFINE INDEX IF NOT EXISTS idx_messages_parent ON messages FIELDS parent_id, deleted_at CONCURRENTLY;

-- ─── Agent Configs ──────────────────────────────────────────────────────────

DEFINE TABLE IF NOT EXISTS agent_configs SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS document_id    ON agent_configs TYPE string;
DEFINE FIELD IF NOT EXISTS config_doc_id  ON agent_configs TYPE string;
DEFINE FIELD IF NOT EXISTS target_doc_id  ON agent_configs TYPE string;
DEFINE FIELD IF NOT EXISTS project_id     ON agent_configs TYPE string;
-- option<string> + OVERWRITE (not bare string): legacy rows — soft-deleted
-- ones especially — carry NONE here, and a non-option string traps them in the
-- row-wide coerce on any UPDATE (e.g. _migrate_agent_configs_kind_backfill).
-- Same trap as agent_auto.
DEFINE FIELD OVERWRITE trigger_event  ON agent_configs TYPE option<string> DEFAULT "transcription_complete";
-- kind discriminates the coexisting config families: "extractor" (event-driven
-- extractor jobs, the original use), "digest" (theme delta reports) and
-- "conversational" (the home agent). Defaults to extractor so existing rows are
-- never repurposed; a row predating the field reads NONE and counts as extractor.
DEFINE FIELD IF NOT EXISTS kind          ON agent_configs TYPE option<string> DEFAULT "extractor";
-- The user who created the binding, stamped server-side at create and never changed
-- by an update. NONE on rows predating it. A digest reads only this user's chats
-- unless they are a project root (see access.resolve_digest_subjects).
DEFINE FIELD IF NOT EXISTS created_by       ON agent_configs TYPE option<string>;
-- Whose chats a digest reads. NONE on every non-digest row.
DEFINE FIELD IF NOT EXISTS subject_user_ids ON agent_configs TYPE option<array<string>>;
-- role names a conversational config's doc role (e.g. system_prompt/rules/skill).
DEFINE FIELD IF NOT EXISTS role          ON agent_configs TYPE option<string>;
DEFINE FIELD IF NOT EXISTS title_template ON agent_configs TYPE option<string>;
DEFINE FIELD IF NOT EXISTS model          ON agent_configs TYPE option<string>;
DEFINE FIELD IF NOT EXISTS created_at     ON agent_configs TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS deleted_at     ON agent_configs TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS idx_agent_configs_doc_trigger ON agent_configs FIELDS document_id, trigger_event;
DEFINE INDEX IF NOT EXISTS idx_agent_configs_project  ON agent_configs FIELDS project_id;

-- ─── Pipeline schedules ──────────────────────────────────────────────────────
-- A user-configurable schedule is PROJECT DATA: the worker keeps ONE cron
-- tick (pipeline_schedule_tick_task) that claims and runs due entries, so adding
-- a scheduled pipeline never touches WorkerSettings. The four hardcoded
-- maintenance cron_jobs are deliberately untouched.
DEFINE TABLE IF NOT EXISTS pipeline_schedules SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS project_id   ON pipeline_schedules TYPE string;
-- `pipeline` is a REGISTRY KEY (pipeline/core/registry.py), validated against
-- pipeline_names() at create time; the tick re-resolves it and records
-- last_status='error' if the registry dropped it since.
DEFINE FIELD IF NOT EXISTS pipeline     ON pipeline_schedules TYPE string;
-- Minimum seconds between runs. int (not a cron expression): v1 covers
-- every-N-minutes/hours/days; the tick's own cadence is the resolution floor.
DEFINE FIELD IF NOT EXISTS interval_s   ON pipeline_schedules TYPE int;
DEFINE FIELD IF NOT EXISTS enabled      ON pipeline_schedules TYPE bool DEFAULT true;
-- params_json: the frozen TASK KWARGS (JSON string —
-- SCHEMAFULL would otherwise demand per-key FIELDs for free-form task args).
-- Dispatched verbatim as **kwargs onto the registry row's arq task.
DEFINE FIELD IF NOT EXISTS params_json  ON pipeline_schedules TYPE string;
DEFINE FIELD IF NOT EXISTS created_by   ON pipeline_schedules TYPE string;
-- Tick bookkeeping: last_run_at is set AT CLAIM (the CAS-by-predicate UPDATE that
-- makes two concurrent ticks dispatch exactly once); last_status is the DISPATCH
-- outcome ('ok' = enqueued; 'error' + last_error = claim/lookup/enqueue failure;
-- 'source_deleted' = skipped, no job, because a document the run reads is in the
-- trash — the tick resumes by itself after a restore, see PipelineSpec.trashed_source).
-- The pipeline's own run outcome is per-pipeline territory (the extractor
-- dead-letters its own error notes).
DEFINE FIELD IF NOT EXISTS last_run_at  ON pipeline_schedules TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS last_status  ON pipeline_schedules TYPE option<string>;
DEFINE FIELD IF NOT EXISTS last_error   ON pipeline_schedules TYPE option<string>;
DEFINE FIELD IF NOT EXISTS created_at   ON pipeline_schedules TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS updated_at   ON pipeline_schedules TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS deleted_at   ON pipeline_schedules TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS idx_psched_project ON pipeline_schedules FIELDS project_id;
DEFINE INDEX IF NOT EXISTS idx_psched_enabled ON pipeline_schedules FIELDS enabled, deleted_at;

-- ─── Pipeline runs ───────────────────────────────────────────────────────────
-- The run log of the extractor/digest pipelines: ONE row per dispatched run,
-- written by pipeline/core/runs.py from every enqueue site (queued) and the two
-- arq tasks (running/finished). arq keeps no results (keep_result = 0) and
-- pipeline_schedules.last_status is the ENQUEUE outcome only — this table is the
-- only place a run's outcome (ok/error/skipped + output document) is recorded.
-- Retention: purged after 90 days by telemetry_retention_task (operator ruling).
-- `config_id` is option because a REST-era extractor schedule's frozen params
-- name config/target DOCUMENTS, not a binding row (see pipeline/core/registry.py)
-- — its runs are recorded with config_id NONE, never mis-attributed.
DEFINE TABLE IF NOT EXISTS pipeline_runs SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS project_id    ON pipeline_runs TYPE string;
DEFINE FIELD IF NOT EXISTS config_id     ON pipeline_runs TYPE option<string>;
-- kind: the pipeline registry key — 'extractor' | 'digest'.
DEFINE FIELD IF NOT EXISTS kind          ON pipeline_runs TYPE string;
DEFINE FIELD IF NOT EXISTS reference_id  ON pipeline_runs TYPE option<string>;
-- trigger: what posted the run — 'manual' (a person/agent asked now) |
-- 'event' (transcription_complete) | 'schedule' (the tick).
DEFINE FIELD IF NOT EXISTS trigger       ON pipeline_runs TYPE string;
-- status: 'queued' | 'running' | 'ok' | 'error' | 'skipped' (skipped = the
-- pipeline ran and deliberately produced nothing, e.g. an empty digest window).
DEFINE FIELD IF NOT EXISTS status        ON pipeline_runs TYPE string;
DEFINE FIELD IF NOT EXISTS error         ON pipeline_runs TYPE option<string>;
DEFINE FIELD IF NOT EXISTS output_doc_id ON pipeline_runs TYPE option<string>;
DEFINE FIELD IF NOT EXISTS queued_at     ON pipeline_runs TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS started_at    ON pipeline_runs TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS finished_at   ON pipeline_runs TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS idx_pruns_config  ON pipeline_runs FIELDS config_id, queued_at;
DEFINE INDEX IF NOT EXISTS idx_pruns_project ON pipeline_runs FIELDS project_id, queued_at;

-- ─── Embedding tables (RAG context for AI chat) ────────────────────────────────

DEFINE TABLE IF NOT EXISTS doc_chunks SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS document_id     ON doc_chunks TYPE string;
DEFINE FIELD IF NOT EXISTS project_id      ON doc_chunks TYPE string;
DEFINE FIELD IF NOT EXISTS ord             ON doc_chunks TYPE int;
DEFINE FIELD IF NOT EXISTS heading         ON doc_chunks TYPE option<string>;
DEFINE FIELD IF NOT EXISTS content         ON doc_chunks TYPE string;
DEFINE FIELD IF NOT EXISTS offset_start    ON doc_chunks TYPE int;
DEFINE FIELD IF NOT EXISTS offset_end      ON doc_chunks TYPE int;
DEFINE FIELD IF NOT EXISTS content_version ON doc_chunks TYPE int;
DEFINE FIELD IF NOT EXISTS content_hash    ON doc_chunks TYPE option<string>;
DEFINE FIELD IF NOT EXISTS embedding       ON doc_chunks TYPE array<float>;
-- kind: which retrieval corpus a chunk belongs to — 'memory' when the parent is
-- a fact (is_memory), else 'reference' (is_reference), else 'document'; the same
-- label rule the direct-hit layer applies (agent/search_exec.py). Stamped at
-- EVERY chunk write (embeddings._chunk_write_stmts, the UPDATE-reuse AND the
-- CREATE arm) so per-kind retrieval can filter BEFORE its LIMIT instead of
-- discarding wrong kinds after it. option<string>: rows predating the column
-- read NONE until the WEB's boot backfill fills them from the parent flags
-- (embedding_coverage.backfill_doc_chunk_kind) — the worker never backfills.
-- INVARIANT: kind is fixed at write (no code path flips is_reference/is_memory
-- after creation); a future reclassification path must emit content_flushed so
-- the re-embed restamps it. Why: retrieval filters on kind server-side, so a
-- chunk whose label no longer matches its parent silently vanishes from that
-- corpus's results.
DEFINE FIELD IF NOT EXISTS kind            ON doc_chunks TYPE option<string>;
-- model: the EMBEDDING_MODEL name that produced `embedding`. Deliberately NOT
-- backfilled: the stored vector's provenance cannot be proven for pre-column
-- rows (a matching content_hash only recomputes under the CURRENT model), so
-- NONE means "unknown, pre-column" and stays NONE until the document's next
-- re-embed stamps it; retrieval includes NONE-model rows, coverage counts them
-- stale (embedding_coverage).
DEFINE FIELD IF NOT EXISTS model           ON doc_chunks TYPE option<string>;
DEFINE FIELD IF NOT EXISTS updated_at      ON doc_chunks TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS doc_chunks_doc_idx  ON doc_chunks FIELDS document_id;
-- WHY (project_id, kind) and no index on project_id alone: the prefix serves every read
-- by project, and the pair lets retrieval count one kind and read its few rows directly.
DEFINE INDEX IF NOT EXISTS doc_chunks_proj_kind_idx ON doc_chunks FIELDS project_id, kind;
-- Vector index for retrieval's per-kind KNN (retrieval._kind_chunk_query): the
-- KNN operator shares the WHERE with project_id/kind/model, and v4's KnnScan
-- pre-filters through doc_chunks_proj_kind_idx. A kind with few rows skips this index:
-- the walk would visit most of the project before finding them.
-- WHY no CONCURRENTLY (unlike the FULLTEXT indexes): a KNN against a `building`
-- HNSW index silently returns wrong rows (surrealdb#7543). Built blocking inside
-- apply_schema, before the app serves, no query can meet a half-built index; the
-- cost is a one-time wait on the first boot after this line lands (IF NOT EXISTS),
-- measured on gray at prod scale against the deploy's 180 s health budget.
-- WHY EFC 300 M 24 spelled out: at M 12 near-duplicate clusters left near-top
-- rows unreachable even unfiltered; written out so a new image's defaults can't move it.
-- WHY DIMENSION 1024 = EMBEDDING_MODEL's output: a write of another length raises
-- (an embedding failure in Admin → Embeddings). ONE stored vector of another length
-- makes this DEFINE fail: apply_schema logs the ERROR and boots without the index,
-- and every KNN then raises "needs an HNSW or DiskANN index" until the row is gone.
-- A model swap that changes the dimension needs REMOVE INDEX + DEFINE ... DIMENSION n
-- on both tables.
DEFINE INDEX IF NOT EXISTS doc_chunks_embedding_hnsw ON doc_chunks
  FIELDS embedding HNSW DIMENSION 1024 DIST COSINE TYPE F32 EFC 300 M 24;

-- messages: add sources field (denormalized retrieval results)
-- WHY array<object>: see `files` above — v4 refuses sub-fields under a bare array.
DEFINE FIELD IF NOT EXISTS sources ON messages TYPE option<array<object>>;
DEFINE FIELD IF NOT EXISTS sources[*].kind         ON messages TYPE string;
DEFINE FIELD IF NOT EXISTS sources[*].id           ON messages TYPE string;
DEFINE FIELD IF NOT EXISTS sources[*].title        ON messages TYPE string;
DEFINE FIELD IF NOT EXISTS sources[*].heading      ON messages TYPE option<string>;
DEFINE FIELD IF NOT EXISTS sources[*].snippet      ON messages TYPE option<string>;
DEFINE FIELD IF NOT EXISTS sources[*].offset_start ON messages TYPE option<int>;
DEFINE FIELD IF NOT EXISTS sources[*].offset_end   ON messages TYPE option<int>;
DEFINE FIELD IF NOT EXISTS sources[*].score        ON messages TYPE option<float>;
-- WHY declared: stored manual source rows carry it (the field is kept, unread);
-- v3 stored the undeclared key silently, v4 rejects a write of an undeclared key.
DEFINE FIELD IF NOT EXISTS sources[*].retrieved    ON messages TYPE option<bool>;

-- documents: content_version for CAS-based embedding updates
DEFINE FIELD IF NOT EXISTS content_version ON documents TYPE int DEFAULT 0;

-- documents: embedding retry tracking
DEFINE FIELD IF NOT EXISTS embedding_status ON documents TYPE string DEFAULT 'ok';
-- WHY option<string> (was option<datetime>) + OVERWRITE (not IF NOT EXISTS): the
-- field's NAME says error — the load-bearing half for an operator is the READABLE
-- REASON ("partial: 2 chunks rejected"), which tells whether a partial embed is
-- content the provider will never accept; a timestamp duplicates updated_at. Two
-- writers disagreed (embeddings.py wrote reason strings, tasks.py time::now()) and
-- the string writes coerce-FAILED against the datetime type — flipping partial
-- embeds to 'failed' via the terminal branch. Precedent: schema.surql:334-336
-- (checkpoints content). The null-out below MUST precede the redefine: a row
-- carrying a datetime will not coerce to string (same failure mode the `archived`
-- backfill comment records).
-- INVARIANT: the null-out clears ONLY a legacy datetime value, never a recorded
-- reason string. Why: schema.surql is re-applied on EVERY backend boot
-- (db_schema.apply_schema), so an unguarded null-out erased last_embed_error at
-- each restart — 35 dead-lettered prod docs all read NONE and the operator was
-- blind to WHY they failed for two months. The type guard keeps the pre-redefine
-- coercion fix (a datetime will not coerce to string) without destroying evidence.
UPDATE documents SET last_embed_error = NONE
  WHERE last_embed_error IS NOT NONE AND !type::is_string(last_embed_error);
DEFINE FIELD OVERWRITE last_embed_error ON documents TYPE option<string>;

-- documents: derived outline for the structure map's enumeration calls
-- (plan document-outline-in-structure-map). Raw headings, ALREADY rendered and
-- already degraded — the walk reads two plain columns instead of pulling
-- content per visible row. Scalars, not a nested object, partly for the
-- SCHEMAFULL trap (nested fields need explicit DEFINE FIELD to exist at all).
-- Written by doc_outline.refresh_outline from the embed job ABOVE _reembed, so
-- a project without embeddings still gets outlines. option-typed with no
-- non-option DEFAULT (the silent-write trap noted for sort_key above): a row
-- predating them reads NONE = "no outline".
DEFINE FIELD IF NOT EXISTS outline        ON documents TYPE option<string>;
DEFINE FIELD IF NOT EXISTS outline_hidden ON documents TYPE option<int>;

-- ─── 2026-05 Refactor: References unified onto documents ────────────────────
-- ARCH: References are documents with is_reference=true. The legacy tables
-- (notes, refs, parent_doc, parent_ref, mentions, ref_embeddings) and the
-- chat_sessions.reference_id / context_reference_ids COLUMNS are declared nowhere
-- in this file, and nothing reads or writes them: a reference-scoped chat stores
-- the reference id in chat_sessions.document_id (routes/chat/sessions.py).
-- Do not be misled by `reference_id` in chat_sessions/serialize.py — that is a
-- RESPONSE field computed per request from document_id, unrelated to the column.
-- The columns and tables are NOT necessarily gone from a given database: dropping
-- them is a separate irreversible cutover, run by hand with
-- surreal/migrate_2026_05_refactor.surql, and it has not been run on every
-- environment — prod still carried them (INFO FOR DB, 2026-11-13). Check INFO FOR
-- DB per environment before assuming; do not restate "were dropped" here.
-- INVARIANT: documents.parent_id of any document points to a non-reference,
-- non-html-artifact document (or NONE); a REFERENCE may be hosted by an html artifact.
-- Why: a voice note / attachment recorded on an open artifact belongs to it, while the
-- page itself stays a tree leaf (no child documents). Enforced by route handlers AND by the
-- documents_parent_check event below (defense in depth — the event THROW does
-- abort the CREATE/UPDATE in SurrealDB v3.0.2, verified empirically).

-- documents: reference flag + media fields
DEFINE FIELD IF NOT EXISTS is_reference      ON documents TYPE bool DEFAULT false;
-- WHY: OVERWRITE rather than IF NOT EXISTS — the ASSERT list gained 'file'
-- (agent-shared .zip archives land as media_type 'file' via the import_file
-- sandbox_path bridge) and later 'html' (agent-written interactive pages,
-- a documents row with media_type='html' is an artifact
-- leaf rendered from a separate cookieless origin). OVERWRITE re-applies the
-- widened vocabulary on every boot; IF NOT EXISTS would leave older DBs on the
-- 3-value list and 500 every file-ref create. Same precedent as
-- processing_status below.
DEFINE FIELD OVERWRITE media_type        ON documents TYPE option<string>
    ASSERT $value = NONE OR $value IN ['markdown', 'audio', 'image', 'file', 'html'];
DEFINE FIELD IF NOT EXISTS source_url        ON documents TYPE option<string>;
DEFINE FIELD IF NOT EXISTS file_path         ON documents TYPE option<string>;
-- WHY: FLEXIBLE — file_meta sub-fields vary by media_type (image has width/
-- height, audio has duration, markdown has none). Declaring each sub-field
-- statically is fragile; FLEXIBLE lets the schema accept arbitrary children
-- without losing SCHEMAFULL strictness on other columns.
-- INVARIANT: FLEXIBLE must survive any future edit to this line. Why: without it a
-- SCHEMAFULL `documents` rejects every file_meta child it does not declare — an upload
-- fails with "Found field 'file_meta.duration'" (verified on 3.1.5, 2026-07-28).
DEFINE FIELD OVERWRITE file_meta             ON documents TYPE option<object> FLEXIBLE;
-- WHY: OVERWRITE rather than IF NOT EXISTS — Stage 1 defined the ASSERT list
-- without 'error', which is the canonical value used by the transcription
-- pipeline. Refs had no ASSERT; documents now must accept the same vocabulary.
DEFINE FIELD OVERWRITE processing_status ON documents TYPE option<string>
    ASSERT $value = NONE OR $value IN ['queued', 'processing', 'ready', 'error', 'failed', 'needs_reindex'];
-- Upload idempotency (SYSTEM: recording-cache): the recording cache's session
-- id, sent as idempotency_key by the upload routes — a replay of the same key
-- is served the EXISTING reference instead of a duplicate row. option: keyless
-- legacy uploads carry NONE. Verified on gray 2026-09-07 (surreal 3.x): two
-- keyless creates under the UNIQUE index both succeed (NONEs do not collide);
-- a second same-key create fails with "Database index … already contains '<key>'".
DEFINE FIELD IF NOT EXISTS idempotency_key ON documents TYPE option<string>;
DEFINE INDEX IF NOT EXISTS idx_documents_idem
    ON documents FIELDS idempotency_key UNIQUE;

DEFINE INDEX IF NOT EXISTS idx_documents_is_reference
    ON documents FIELDS project_id, is_reference, deleted_at;
DEFINE INDEX IF NOT EXISTS idx_documents_parent
    ON documents FIELDS project_id, parent_id, is_reference, deleted_at;
-- INVARIANT: parent_id-leading index for lookups that filter by parent_id WITHOUT a
-- project_id (right-panel reference list `parent_id IN $ancestors`, cascade-delete's
-- child scan, extractor's fetch_child_rows). Why: idx_documents_parent leads with
-- project_id, so a parent_id-only predicate can't use it and the planner falls back to
-- a full-table TableScan (~84ms on prod at 3098 docs). This index turns each parent_id
-- into an index point-seek (UnionIndexScan for the IN form). See references.py::list_references.
DEFINE INDEX IF NOT EXISTS idx_documents_parent_only
    ON documents FIELDS parent_id, is_reference, deleted_at;

-- Parent-check event: a document's parent must not itself be a reference,
-- and must not be an html artifact leaf (only markdown/NONE rows may have
-- children — an artifact is a terminal page).
-- SurrealDB v3 cannot express cross-record conditions in ASSERT, so we use a
-- table-level event that THROWs on violation. Verified: THROW inside the event
-- aborts the CREATE/UPDATE — the record is not persisted, and the driver
-- surfaces the error as a string return that create_record() raises.
-- WHY OVERWRITE rather than IF NOT EXISTS: existing DBs already carry the
-- pre-html event, and IF NOT EXISTS never redefines it — the html-parent THROW
-- would simply never fire there. OVERWRITE replaces the definition in place
-- (verified on gray, surreal v3.3.5, 2026-10-30: one event before, one after,
-- body swapped — no REMOVE EVENT fallback needed). Same precedent as the
-- media_type ASSERT above.
-- WHY $parent_doc, not $parent: SurrealDB v4 reserves $parent ("'parent' is a
-- protected variable and cannot be set") and refuses the whole definition.
DEFINE EVENT OVERWRITE documents_parent_check ON documents
    WHEN $event = 'CREATE' OR $event = 'UPDATE'
    THEN {
        IF $after.parent_id != NONE {
            LET $parent_doc = (SELECT is_reference, media_type FROM type::record('documents', $after.parent_id))[0];
            IF $parent_doc.is_reference = true {
                THROW 'Reference documents cannot be parents';
            };
            IF $parent_doc.media_type = 'html' AND $after.is_reference != true {
                THROW 'HTML artifacts cannot be parents';
            };
        };
    };

-- Reference-host invariant event: a reference (is_reference = true) MUST carry a real
-- host id in parent_id. The three no-host forms — NONE (what Python None serializes to
-- via CREATE ... CONTENT), NULL (raw inserts), and '' (legacy sentinel) — are all
-- rejected. Verified: THROW inside the event aborts the CREATE/UPDATE exactly like
-- documents_parent_check above.
-- INVARIANT (reference-host): is_reference = true ⇒ parent_id is a real, non-empty host
-- document id. Why: a no-host reference is invisible in EVERY document's reference panel
-- (the listing's `parent_id IN $ids` matches none of NONE/NULL/'', and get_ancestor_ids
-- never yields them) — a silent-data-loss defect, not a normal state. There is no single
-- code-layer chokepoint (REST, agent, Tool-API, move, migrations all write documents
-- directly), so the guarantee lives here at the one universal funnel — the table itself.
-- "Project level" is the ONE legitimate no-explicit-host intent and has exactly one
-- representation: parent_id = the project's index_doc_id (normalized at the writers that
-- mean it — references.py POST/PATCH, files_util.save_upload, files.py upload-markdown).
-- All other writers that produce a no-host reference are bugs and correctly abort here.
-- Cost: fires on every CREATE/UPDATE of every documents row, but short-circuits on the
-- common case (is_reference = false); the reference-row branch is three self-field
-- comparisons with no cross-record SELECT — cheaper than documents_parent_check above.
DEFINE EVENT IF NOT EXISTS documents_reference_parent_check ON documents
    WHEN $event = 'CREATE' OR $event = 'UPDATE'
    THEN {
        IF $after.is_reference = true AND ($after.parent_id IS NONE OR $after.parent_id IS NULL OR $after.parent_id = '') {
            THROW 'A reference must have a host document (parent_id)';
        };
    };

-- chat_sessions: note marker (the anchor is anchor_rel_* below).
DEFINE FIELD IF NOT EXISTS is_note             ON chat_sessions TYPE bool DEFAULT false;

DEFINE INDEX IF NOT EXISTS idx_chatsessions_is_note
    ON chat_sessions FIELDS project_id, is_note;

-- Document inbox (SYSTEM: inbox): ONE unread
-- flag per externally arrived object. `unread_for` is the RECIPIENT user id —
-- the key owner of the surface the object arrived from (widget key, MCP key).
-- Written ONLY by backend/inbox.py::mark_arrived, and ONLY on is_note=true
-- chat_sessions rows / is_reference=true documents rows; the dsh chat agent's
-- internal key never flags. `option<string>` with NO non-option DEFAULT, so a
-- row predating the field reads NONE = "not unread" — deliberately NOT
-- backfilled (NONE is the correct resting state for every existing row).
DEFINE FIELD IF NOT EXISTS unread_for ON chat_sessions TYPE option<string>;
DEFINE INDEX IF NOT EXISTS idx_chatsessions_unread
    ON chat_sessions FIELDS project_id, unread_for;

-- messages: per-message author (nullable; NONE ⇒ resolves to session.user_id).
-- INVARIANT: every code path that needs message authorship calls
-- resolve_message_author(message, session) — see backend/models.py.
DEFINE FIELD IF NOT EXISTS author_id ON messages TYPE option<string>;
DEFINE INDEX IF NOT EXISTS idx_messages_author ON messages FIELDS author_id;

-- ─── Chat session agent fields ──────────────────────────────────────────────
-- ARCH (plan: remove-ask-line-mode-axis): the `mode` column is VESTIGIAL — it
-- stays in the schema (dropping a column on 660+ live rows buys nothing and is
-- irreversible) but NO code writes or reads it. Stage 9 deleted the Ask/read-only
-- line; every AI chat is an agent chat, so the column selects nothing. New rows
-- take the DEFAULT 'chat'; historical rows keep their old value; neither is read.
-- The surviving selector is `agent_auto` (confirm <-> auto-apply).
--
DEFINE FIELD IF NOT EXISTS mode          ON chat_sessions TYPE string DEFAULT 'chat'
    ASSERT $value IN ['chat', 'agent'];
DEFINE FIELD IF NOT EXISTS target_doc_id ON chat_sessions TYPE option<string>;
-- ARCH (Issue 3 — agent_auto persistence): the agent-role dropdown's "Full auto"
-- state is persisted as a backend column (mirrors model/system_prompt_id), NOT an
-- in-memory UI map — so it survives reload. The UI mode is DERIVED:
-- mode==='agent' ? (agent_auto ? 'agent_auto' : 'agent_confirm') : 'readonly'.
-- INVARIANT: switching away from agent forces agent_auto=false so re-entering
-- agent mode always starts in confirm mode (no stale auto-apply grant).
DEFINE FIELD OVERWRITE agent_auto ON chat_sessions TYPE option<bool> DEFAULT false;
-- ARCH (plan: session-title-from-the-harness): the session title is minted by
-- the harness titler and relayed as session/title; the backend's relay write
-- lands ONLY while this flag is falsy. A PATCH title is a USER rename and sets
-- it — dsh never learns of our renames (no ctx.sessionTitle.rename() on the
-- PATCH path), so without the pin the next automatic revision would overwrite
-- the user's title. The guard lives at the WRITE (turn_persistence.
-- _persist_session_title), not in the plugin. option<bool> + OVERWRITE avoids
-- the NONE-coerce-on-UPDATE trap (mirror of agent_auto).
DEFINE FIELD OVERWRITE title_user_set ON chat_sessions TYPE option<bool> DEFAULT false;
-- ARCH: last-known context occupation for the token-usage gauge.
-- `context_tokens_used` = tokens the active session's discussion occupies. Updated
-- once per NORMAL turn from the driver's context_usage signal (NOT on
-- error/disconnect — an abnormal turn has no honest final state). option<int> so
-- pre-existing rows back-fill to NONE; the serializer emits null and the client
-- resolves the live cap from /models (context_windows).
DEFINE FIELD IF NOT EXISTS context_tokens_used ON chat_sessions TYPE option<int>;
-- WHY: how many of the context-nudge thresholds
-- the person already answered for this chat (NONE = 0) — a plain per-row
-- counter the client PATCHes when a banner is answered; never derived here,
-- since the live window exists only in the turn's stream. option<int> like
-- context_tokens_used: pre-existing rows read NONE and the serializer emits
-- null, which the client reads as 0.
DEFINE FIELD IF NOT EXISTS context_nudge_level ON chat_sessions TYPE option<int>;
-- The continuation chat_sessions row minted after compaction:
-- `compacted_from` records the source chat_session id (idempotency +
-- traceability).
DEFINE FIELD IF NOT EXISTS compacted_from ON chat_sessions TYPE option<string>;
-- The compaction WINDOW the row was minted for: the source session's leaf
-- after compaction (the CompactionEntry).
-- INVARIANT: the continuation idempotency guard keys on
-- (source, leaf), never on the source id alone. Why: a long chat compacts more
-- than once and the mint is retried on failure — id alone cannot tell
-- the two apart, and swallowing a second compaction as a retry minted a second
-- continuation (duplicated history).
DEFINE FIELD IF NOT EXISTS compacted_at_leaf ON chat_sessions TYPE option<string>;

-- ARCH: a branch is its OWN chat_sessions row
-- bound for life to ONE dsh session whose id EQUALS the Lore session id (no
-- SessionMap entry, no repoint — sessions only ever append). Branches of one
-- conversation share thread_id (= the ROOT session's id); the root row is the
-- permanent holder of active_branch_id (what the chat list previews).
-- forked_from_session/forked_after_origin name the branch's provenance: the
-- source session and the ORIGIN (messages.origin_id, never a row id — copies
-- keep the source's origin) it diverged after. option<> keeps older rows
-- reading NONE, which the list and /forks read as "own thread".
DEFINE FIELD IF NOT EXISTS thread_id           ON chat_sessions TYPE option<string>;
DEFINE FIELD IF NOT EXISTS forked_from_session ON chat_sessions TYPE option<string>;
DEFINE FIELD IF NOT EXISTS forked_after_origin ON chat_sessions TYPE option<string>;
DEFINE FIELD IF NOT EXISTS active_branch_id    ON chat_sessions TYPE option<string>;
-- The lazy-seed stamp (option pair, written ONLY by POST /sessions/{id}/branches):
-- the (dsh session, dsh log seq) the branch's prefix rows
-- came from. The branch's first completion calls the plugin's /session-fork
-- with this pair BEFORE the turn and clears both fields — a branch minted by
-- POST /branches has rows but no dsh log under its new id, and its first turn
-- without the seed would start with an EMPTY model history. NONE = no seed
-- owed (a fresh chat, a root branch with no completed turns, or already
-- seeded). INVARIANT(corruption): the pair is written off ONE row — the seq
-- and the session id come from the same stamped ancestor (a seq resolves only
-- inside its own session's log).
DEFINE FIELD IF NOT EXISTS seed_source_session ON chat_sessions TYPE option<string>;
DEFINE FIELD IF NOT EXISTS seed_source_seq     ON chat_sessions TYPE option<int>;
DEFINE INDEX IF NOT EXISTS idx_chatsessions_thread ON chat_sessions FIELDS thread_id, deleted_at;

-- ARCH: the per-chat opt-out from the chat-recall search index. It ONLY means
-- "not in the search index": the chat lists, titles and deletes as usual. One
-- value per conversation — the PATCH writes every row of the conversation and
-- every minting site of a derived row (branch, compaction continuation)
-- copies it from its source. Non-option bool so a read predicate
-- `unindexed = false` never meets NONE.
DEFINE FIELD IF NOT EXISTS unindexed ON chat_sessions TYPE bool DEFAULT false;

-- ARCH: the persona whose chat memory holds this chat — one value per
-- conversation, stamped at the first turn, then follows every persona change of
-- the conversation (operator ruling: persona and memory are one choice).
-- NONE = not stamped yet, '' = Default (never in any memory: only persona
-- documents turn memory on), else the persona document id. Stamped at the
-- chat's first turn on an unbound row (_stamp_origin_persona,
-- routes/chat/completions_harness.py); a system_prompt_id PATCH
-- (chat_sessions/update.py) writes the whole conversation and is never NONE, so
-- the stamp cannot overwrite it; copied by every minting site of a derived row
-- (branch, compaction continuation); rows older than the field are backfilled by
-- migrations/migrate_origin_persona_backfill.py, and re-aligned to their current
-- persona by migrations/migrate_origin_persona_follow_persona.py.
-- option<string>, so the field needs no MIGRATE clause.
DEFINE FIELD IF NOT EXISTS origin_persona_id ON chat_sessions TYPE option<string>;

-- ARCH: what conversation memory this chat received —
-- {message_id: the user message of the turn that carried it, chats: [{sid, date}],
-- error: why the persona's memory is off | NONE,
-- quoted: [user message ids of the exchanges the block quotes — never quoted again
-- by a later recall; emptied by a compaction, which takes the block out of view],
-- persona_id: the persona the block was built for; a different current persona
-- rebuilds and overwrites}. NONE = nothing decided yet.
-- Written after a send is accepted (_record_chat_block,
-- routes/chat/completions_harness.py), only while NONE, errored, chats = [] or
-- built for another persona — those are exactly the states that rebuild the
-- block; a branch inherits it when
-- its copied prefix holds the memory turn (routes/chat/branches.py). Titles are
-- resolved at read (GET /chat/sessions/{id}/memory), never stored: rows ride
-- every chat-list read and a title goes stale on rename.
-- WHY nested DEFINEs, not FLEXIBLE: a SCHEMAFULL table strips undeclared nested
-- keys, and FLEXIBLE is refused on the installations whose chat_sessions is
-- still SCHEMALESS (gray's dev-copy DB) — declared keys hold on both.
DEFINE FIELD IF NOT EXISTS memory ON chat_sessions TYPE option<object>;
-- WHY option on every nested field, not MIGRATE EXISTING ROWS: on a SCHEMAFULL
-- table at compatibility level 4 with rows a non-option nested field is refused,
-- and a backfill would materialise `memory` on every row — an absent record is
-- what says "this chat never received memory". The writer sets them all.
-- WHY IF NOT EXISTS, not OVERWRITE: a store holding the old non-option types is
-- widened by the chat_memory_fields_optional migration — a retype done here
-- would reach the schema-fingerprint check as `removed` drift with no migration
-- run, and boot is refused.
DEFINE FIELD IF NOT EXISTS memory.message_id ON chat_sessions TYPE option<string>;
DEFINE FIELD IF NOT EXISTS memory.persona_id ON chat_sessions TYPE option<string>;
DEFINE FIELD IF NOT EXISTS memory.chats ON chat_sessions TYPE option<array<object>>;
DEFINE FIELD IF NOT EXISTS memory.chats[*].sid ON chat_sessions TYPE option<string>;
DEFINE FIELD IF NOT EXISTS memory.chats[*].date ON chat_sessions TYPE option<string>;
DEFINE FIELD IF NOT EXISTS memory.quoted ON chat_sessions TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS memory.error ON chat_sessions TYPE option<string>;
-- How many «In effect now» regime lines the block carried; > 0 marks it final like chats.
DEFINE FIELD IF NOT EXISTS memory.regimes ON chat_sessions TYPE option<int>;

-- ARCH: what earlier conversations this chat was reminded of on its own AFTER its
-- start — the persona auto-recall (backend/chat_auto_recall.py); the turn that builds
-- the memory block recalls into that block and lands nothing here:
-- {message_id, chats: the LATEST landing (the chip shows it), persona_id: the
-- persona it was built for, landings: [{message_id: the user message of the
-- turn that carried a recall, quoted: [user message ids it quoted], tokens: its size}],
-- seen: [user message ids the agent's own chat-recall reads returned]}.
-- The landings' tokens add up to at most chat_recall_budget (plus one exchange; a
-- landing without `tokens` counts as 0); quoted ∪ seen ∪ memory.quoted is never quoted
-- again (already in the model's context). A record without landings/seen
-- (written before them) reads as one landing that quoted nothing known.
-- NONE = nothing recalled yet. Written after a send is accepted by the same
-- guarded write as `memory` (_record_chat_block, routes/chat/
-- completions_harness.py); a landing ONLY with hits: an empty, gated or failed attempt
-- leaves the row alone, so the next turn tries again; a same-persona landing
-- is a compare-and-set on the landings count; a persona switch drops only the
-- newest landing (the plugin replaces only the newest node), written on every
-- switched turn, recall on or off; `off_at` = the user message of the turn whose
-- off note is now the newest node — the next switch replaces that note, no landing. `seen` is written
-- only by the Tool-API chat-recall route. A branch keeps the landings whose
-- turn its copied prefix holds, and `seen` whole (routes/chat/branches.py).
-- Titles are resolved at read (GET /chat/sessions/{id}/memory), never stored.
-- WHY beside `memory`, not inside it: `memory` is replaced WHOLE on a persona
-- switch and on every rebuild of an empty block, which would drop a recall
-- nested in it.
-- WHY option on every field: the same as `memory`'s — an absent record is what
-- says "nothing recalled yet", and no row is backfilled into carrying one.
DEFINE FIELD IF NOT EXISTS recall ON chat_sessions TYPE option<object>;
DEFINE FIELD IF NOT EXISTS recall.message_id ON chat_sessions TYPE option<string>;
DEFINE FIELD IF NOT EXISTS recall.persona_id ON chat_sessions TYPE option<string>;
DEFINE FIELD IF NOT EXISTS recall.chats ON chat_sessions TYPE option<array<object>>;
DEFINE FIELD IF NOT EXISTS recall.chats[*].sid ON chat_sessions TYPE option<string>;
DEFINE FIELD IF NOT EXISTS recall.chats[*].date ON chat_sessions TYPE option<string>;
DEFINE FIELD IF NOT EXISTS recall.landings ON chat_sessions TYPE option<array<object>>;
DEFINE FIELD IF NOT EXISTS recall.landings[*].message_id ON chat_sessions TYPE option<string>;
DEFINE FIELD IF NOT EXISTS recall.landings[*].quoted ON chat_sessions TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS recall.landings[*].tokens ON chat_sessions TYPE option<int>;
DEFINE FIELD IF NOT EXISTS recall.seen ON chat_sessions TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS recall.off_at ON chat_sessions TYPE option<string>;

-- ARCH: the chat-recall search index — a disposable cache rebuilt from
-- `messages` by reconciliation (jobs/tasks/chat_index.py), never written by a
-- message writer. A table of its own, NOT doc_chunks: doc_chunks is searched
-- project-wide by search_materials, and one forgotten filter there would leak
-- private chats into it. Visibility is decided at READ time against the live
-- messages / chat_sessions rows; a row here proves nothing about visibility.
-- content_hash = sha256 of the WHOLE message content (every chunk of a message
-- carries it), so "this message is indexed under the current model" is one
-- equality; vector reuse keys on (content_hash, model), never the hash alone.
DEFINE TABLE IF NOT EXISTS chat_chunks SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id      ON chat_chunks TYPE string;
DEFINE FIELD IF NOT EXISTS project_id   ON chat_chunks TYPE string;
DEFINE FIELD IF NOT EXISTS chat_id      ON chat_chunks TYPE string;
DEFINE FIELD IF NOT EXISTS message_id   ON chat_chunks TYPE string;
DEFINE FIELD IF NOT EXISTS origin_key   ON chat_chunks TYPE string;
DEFINE FIELD IF NOT EXISTS role         ON chat_chunks TYPE string;
DEFINE FIELD IF NOT EXISTS created_at   ON chat_chunks TYPE datetime;
DEFINE FIELD IF NOT EXISTS ord          ON chat_chunks TYPE int;
DEFINE FIELD IF NOT EXISTS content      ON chat_chunks TYPE string;
DEFINE FIELD IF NOT EXISTS content_hash ON chat_chunks TYPE string;
DEFINE FIELD IF NOT EXISTS model        ON chat_chunks TYPE string;
DEFINE FIELD IF NOT EXISTS embedding    ON chat_chunks TYPE array<float>;
DEFINE INDEX IF NOT EXISTS idx_chat_chunks_user_project ON chat_chunks FIELDS user_id, project_id;
DEFINE INDEX IF NOT EXISTS idx_chat_chunks_message ON chat_chunks FIELDS message_id;
DEFINE INDEX IF NOT EXISTS idx_chat_chunks_hash_model ON chat_chunks FIELDS content_hash, model;
-- Vector index for chat recall (recall_search._score_chunks); same build and
-- dimension contract as doc_chunks_embedding_hnsw above.
DEFINE INDEX IF NOT EXISTS chat_chunks_embedding_hnsw ON chat_chunks
  FIELDS embedding HNSW DIMENSION 1024 DIST COSINE TYPE F32 EFC 300 M 24;

-- ARCH: chat tables of contents — one row per labelled chat (id = the chat
-- session id), written by the chat-topics reconcile
-- (jobs/tasks/chat_topics.py) from `messages`. A row lives as long as its
-- chat; an edited labelled exchange drops the topics that cover it and
-- re-labels those exchanges. Exchanges are keyed by the USER message id,
-- never by position. frozen_ids ⊆ labelled_ids; labelled_hashes is aligned
-- to labelled_ids, each the exchange's content-only hash (exchange_hash) —
-- a changed hash or a missing id drops every topic covering that id, and
-- the row when none is left. `version` absent = 1: topics without kind
-- and marks; 2 adds kind, marks; 3 adds facts (each tied to
-- the exchange it came from) — an older version is re-labelled by the
-- reconcile. Visibility is decided at READ time through
-- recall_search.visible_sessions; a row here proves nothing about
-- visibility.
DEFINE TABLE IF NOT EXISTS chat_tocs SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id       ON chat_tocs TYPE string;
DEFINE FIELD IF NOT EXISTS project_id    ON chat_tocs TYPE string;
DEFINE FIELD IF NOT EXISTS chat_id       ON chat_tocs TYPE string;
DEFINE FIELD IF NOT EXISTS model         ON chat_tocs TYPE string;
DEFINE FIELD IF NOT EXISTS frozen_ids    ON chat_tocs TYPE array<string>;
DEFINE FIELD IF NOT EXISTS labelled_ids  ON chat_tocs TYPE array<string>;
DEFINE FIELD IF NOT EXISTS labelled_hashes ON chat_tocs TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS topics        ON chat_tocs TYPE array<object>;
DEFINE FIELD IF NOT EXISTS topics[*].title       ON chat_tocs TYPE string;
DEFINE FIELD IF NOT EXISTS topics[*].synopsis    ON chat_tocs TYPE string;
DEFINE FIELD IF NOT EXISTS topics[*].message_ids ON chat_tocs TYPE array<string>;
DEFINE FIELD IF NOT EXISTS topics[*].frozen      ON chat_tocs TYPE bool;
DEFINE FIELD IF NOT EXISTS topics[*].kind        ON chat_tocs TYPE option<string>;
DEFINE FIELD IF NOT EXISTS topics[*].marks       ON chat_tocs TYPE option<array<object>>;
DEFINE FIELD IF NOT EXISTS topics[*].marks[*].about    ON chat_tocs TYPE option<string>;
DEFINE FIELD IF NOT EXISTS topics[*].marks[*].attitude ON chat_tocs TYPE option<string>;
DEFINE FIELD IF NOT EXISTS topics[*].marks[*].quote    ON chat_tocs TYPE option<string>;
DEFINE FIELD IF NOT EXISTS topics[*].facts       ON chat_tocs TYPE option<array<object>>;
DEFINE FIELD IF NOT EXISTS topics[*].facts[*].text       ON chat_tocs TYPE option<string>;
DEFINE FIELD IF NOT EXISTS topics[*].facts[*].message_id ON chat_tocs TYPE option<string>;
DEFINE FIELD IF NOT EXISTS version       ON chat_tocs TYPE option<int>;
DEFINE INDEX IF NOT EXISTS idx_chat_tocs_user_project ON chat_tocs FIELDS user_id, project_id;

-- ARCH: what a person decided about one memory candidate (memory/chat_candidates.py). A
-- candidate is computed from chat_tocs and never stored, so the row holds its id alone —
-- no fact text, no message, no vector: this table must not keep the words of a deleted chat.
-- An accepted fact lives on as its own memory document.
DEFINE TABLE IF NOT EXISTS memory_candidate_decisions SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id       ON memory_candidate_decisions TYPE string;
DEFINE FIELD IF NOT EXISTS project_id    ON memory_candidate_decisions TYPE string;
DEFINE FIELD IF NOT EXISTS candidate_id  ON memory_candidate_decisions TYPE string;
DEFINE FIELD IF NOT EXISTS decision      ON memory_candidate_decisions TYPE string ASSERT $value IN ['accepted', 'rejected'];
DEFINE FIELD IF NOT EXISTS created_at    ON memory_candidate_decisions TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS idx_memory_candidate_decisions_key ON memory_candidate_decisions
  FIELDS user_id, project_id, candidate_id UNIQUE;

-- ARCH: the embedded `proposal` (singular) and `proposals` (plural array)
-- fields + their nested sub-field definitions USED to live here. They are
-- GONE by design, and the `tool_proposals` rows table is DROPPED with them
-- (plan retire-the-proposal-card-render-cluster): the proposal cluster's
-- writer went first, then the render tail — current turns persist through
-- turn_persistence, and old threads render through the agent_steps chips.
-- WHY NOT HERE: apply_schema re-runs every boot BEFORE the migration
-- runner, and its `DEFINE FIELD IF NOT EXISTS`/`OVERWRITE` would RE-CREATE
-- whatever a one-time runner REMOVE FIELD dropped —
-- leaving dead field definitions resurrected on every boot forever. A field
-- removed by a runner migration must NOT also be (re)declared in schema.surql;
-- nothing destructive belongs in this idempotent DDL file.
DEFINE FIELD IF NOT EXISTS agent_trace ON messages TYPE option<object> FLEXIBLE;

-- `segments` / `agent_steps` / `reasoning` (the stored turn timeline) are
-- DELETED: the driver's log replayed as `frames` is the timeline, and `halt`
-- below keeps the one fact the log cannot produce.

-- ARCH (plan retire-the-stored-turn-timeline step 1): the abnormal-end halt
-- card moved OUT of the `segments` array into its own column. `segments` was
-- the second transcript; its one irreplaceable member — the halt card an
-- abnormally ended turn must show after a reload — is what THIS column keeps.
-- Written ONLY by _persist_projection_extras (driver/persistence.py) on an
-- abnormal end; a graceful `turn_halted` persists nothing Lore-side (the
-- driver's own log is that turn's timeline). FLEXIBLE because the writer also
-- stores `anchor_seq` and `turn` (driver/frames.py), which no halt.* field below
-- declares — without it SCHEMAFULL `messages` rejects the card.
DEFINE FIELD IF NOT EXISTS halt        ON messages TYPE option<object> FLEXIBLE;
-- OVERWRITE + option<> (not IF NOT EXISTS + string): a declared REQUIRED
-- subfield fails coercion on every row whose `halt` parent is absent
-- (`Expected string but found NONE`) — a card may carry only steps/limit.
-- OVERWRITE so an existing DB's required-string definition is retyped;
-- option<> is the data truth: nothing writes a reason-less card today, the
-- option only tolerates one.
DEFINE FIELD OVERWRITE halt.reason ON messages TYPE option<string>;
DEFINE FIELD IF NOT EXISTS halt.steps  ON messages TYPE option<int>;
DEFINE FIELD IF NOT EXISTS halt.limit  ON messages TYPE option<int>;

-- ARCH: the DETACHED generate_image run's chips (the refiner chip and the image
-- chip) ride their own column, for the same reason `halt` above does: the driver's
-- log cannot produce them. The generation finishes in an arq task long after the
-- tool call returned {status:"generating"}, so the log holds the call and nothing
-- else, and the refined SD prompt exists ONLY here and in the run's settled
-- lore/image-gen chat frame (it is never returned to the agent). Written by the background task
-- (image_gen/persist.py) before the settled chat-frame push; the client appends
-- them to the replayed turn product.
DEFINE FIELD IF NOT EXISTS gen_steps ON messages TYPE option<array<object>> FLEXIBLE;
-- INVARIANT(data-loss): the array's ELEMENTS carry their own FLEXIBLE, not just the
-- parent above. Why: on a SCHEMAFULL `messages` (prod, and every test DB) SurrealDB
-- materializes `array<object>` into `gen_steps.* TYPE object`, and the parent's FLEXIBLE
-- does not reach it — every child key of a step is then rejected, the whole append
-- throws, and the refiner chip and the image chip are absent from every reload with the
-- generation itself having succeeded. Bound by test_schema_drift_roundtrip.py.
-- OVERWRITE, not IF NOT EXISTS: the unwanted definition already exists on prod (same
-- reason halt.reason above is OVERWRITE), and IF NOT EXISTS would leave it standing.
DEFINE FIELD OVERWRITE gen_steps.* ON messages TYPE object FLEXIBLE;

-- messages: the dsh session-log seq of the row's turn/end — with
-- driver_session below, the driver id the Lore projection keeps. The fork seam
-- (seam A) resolves the branch point from the pair. NONE only when no
-- terminal frame carried a seq (a deadline breach or disconnect with no
-- turn/end, a pre-harness thread) — an abnormally ended turn whose terminal
-- frame DID carry one is stamped like any other: a fork at an unstamped row
-- walks to the nearest stamped ancestor (an abnormal row) or refuses
-- honestly (an unaccounted thread), never a silent root reset.
DEFINE FIELD IF NOT EXISTS driver_seq ON messages TYPE option<int>;
-- The dsh session whose log `driver_seq` belongs to — the other half of the
-- branch point. dsh seqs are per-session and a root fork restarts them at 0,
-- so a seq alone cannot name a boundary on an abandoned branch. NONE on rows
-- stamped before the pair existed (the leaf then resolves against the
-- current session) and when the subscribe ack carried no dsh id.
DEFINE FIELD IF NOT EXISTS driver_session ON messages TYPE option<string>;
-- ARCH: identity across branch COPIES. A branch
-- session holds a COPY of the shared prefix rows; origin_id names the row
-- every copy descends from (NONE = the row is its own origin). The switcher
-- and /forks compare ORIGINS, never row ids — two branches' copies of one
-- message share an origin, so "same message" survives the copy.
DEFINE FIELD IF NOT EXISTS origin_id ON messages TYPE option<string>;

-- ─── CRDT: Y.Doc persistence (append-only update log + compacted snapshot) ──
-- ARCH: content is now a derived read-model. The authoritative document state is the
-- Y.Doc snapshot in ydoc_state, replayed with newer ydoc_updates on load. Compaction
-- merges the log into ydoc_state + derived content, pruning the log, under a per-doc lease.

DEFINE TABLE IF NOT EXISTS ydoc_updates SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS document_id ON ydoc_updates TYPE string;
DEFINE FIELD IF NOT EXISTS payload     ON ydoc_updates TYPE bytes;
DEFINE FIELD IF NOT EXISTS created_at  ON ydoc_updates TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS idx_ydoc_updates_doc_created ON ydoc_updates FIELDS document_id, created_at;

-- documents: CRDT compacted snapshot (bytes). NONE = no CRDT state yet (pre-migration).
DEFINE FIELD IF NOT EXISTS ydoc_state ON documents TYPE option<bytes>;

-- documents: persist degraded save state so reconnecting readers are warned.
-- INVARIANT: set to time::now() when consecutive flush failures exceed threshold;
-- cleared to NONE on next successful flush. Frontend checks on collab connect.
DEFINE FIELD IF NOT EXISTS last_save_failed_at ON documents TYPE option<datetime>;

-- chat_sessions: note anchor = a v1-encoded Yjs RelativePosition pair (start bound
-- AFTER, end bound BEFORE), resolved by the browser and by backend/note_anchors.py.
DEFINE FIELD IF NOT EXISTS anchor_rel_start ON chat_sessions TYPE option<bytes>;
DEFINE FIELD IF NOT EXISTS anchor_rel_end   ON chat_sessions TYPE option<bytes>;
-- The anchored fragment as its author saw it (≤ 500 chars + «…»): what an orphaned
-- note still shows once its fragment is gone.
DEFINE FIELD IF NOT EXISTS anchor_quote     ON chat_sessions TYPE option<string>;


-- ─── Instance settings (SYSTEM: instance-settings) ──────────────────────────
-- One row per OVERRIDDEN key: row exists = override active; DELETE = reset to
-- env/default (never a null write). value is a JSON-encoded string so a single
-- option<string> column carries the per-key type (int/float/bool/str/secret);
-- settings_registry owns the decode. updated_by/updated_at serve the UI chip —
-- the audit trail is the app log, not a history table.
DEFINE TABLE IF NOT EXISTS instance_settings SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS key        ON instance_settings TYPE string;
DEFINE FIELD IF NOT EXISTS value      ON instance_settings TYPE option<string>;
DEFINE FIELD IF NOT EXISTS updated_by ON instance_settings TYPE string;
DEFINE FIELD IF NOT EXISTS updated_at ON instance_settings TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS idx_instance_settings_key ON instance_settings FIELDS key UNIQUE;

-- ─── Instance skills (overlay middle layer: project > instance > shipped) ────
-- name is the overlay identity: an instance row of a shipped skill's name
-- SHADOWS the shipped file; enabled=false is a tombstone that suppresses the
-- shipped skill of that name. content is raw markdown with the same frontmatter
-- contract the harness plugin parses (null on a pure tombstone row).
DEFINE TABLE IF NOT EXISTS instance_skills SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS name       ON instance_skills TYPE string;
DEFINE FIELD IF NOT EXISTS content    ON instance_skills TYPE option<string>;
DEFINE FIELD IF NOT EXISTS enabled    ON instance_skills TYPE bool DEFAULT true;
DEFINE FIELD IF NOT EXISTS updated_by ON instance_skills TYPE string;
DEFINE FIELD IF NOT EXISTS updated_at ON instance_skills TYPE datetime DEFAULT time::now();
-- files: the skill bundle's scripts/ and references/ (path grammar = models.tools.SKILL_FILE_PATH_RE),
-- materialized by sandbox_fetch_skill exactly like a project skill's path-titled children.
DEFINE FIELD IF NOT EXISTS files          ON instance_skills TYPE array<object> DEFAULT []
  MIGRATE EXISTING ROWS AS instance_skills_files USING $value ?? [] FALLBACK [];
-- WHY option on the nested fields: on a populated SCHEMAFULL table at compatibility
-- level 4 a non-option nested field is refused (see the chat_sessions memory.* WHY);
-- the only writer (admin_skills.import_skill_archive) always sets both.
DEFINE FIELD IF NOT EXISTS files.*.path    ON instance_skills TYPE option<string>;
DEFINE FIELD IF NOT EXISTS files.*.content ON instance_skills TYPE option<string>;
DEFINE INDEX IF NOT EXISTS idx_instance_skills_name ON instance_skills FIELDS name UNIQUE;

-- ─── User secrets (SYSTEM: user-secrets) ────────────────────────────────────
-- A user's personal API keys: name, description, the exact hosts the key is
-- bound to, and the Fernet ciphertext of the value — alone or packed with a
-- hidden base path (the packing lives in backend/user_secrets.py
-- seal_parts/open_parts; no column of its own). The key file lives under the
-- storage root, NOT derived from SECRET_KEY — rotating sessions must not
-- brick stored keys. The plaintext is read only by the http_request tool
-- handler and the MCP key renderer; the REST API is write-only (the flags
-- is_set and has_base_path, never the value or the path).
-- The `hosts` binding is the exfiltration guard — see the INVARIANT(security)
-- on the host check in backend/user_secrets.py.
DEFINE TABLE IF NOT EXISTS user_secrets SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id         ON user_secrets TYPE string;
-- name: [A-Za-z0-9_-]{1,64}, `--` refused (SurrealQL comment marker) — the
-- contract lives in user_secrets.SECRET_NAME_RE, applied at the write gate.
DEFINE FIELD IF NOT EXISTS name            ON user_secrets TYPE string;
DEFINE FIELD IF NOT EXISTS description     ON user_secrets TYPE string DEFAULT '';
DEFINE FIELD IF NOT EXISTS ciphertext      ON user_secrets TYPE string;
-- `host[:port]` or `*.domain[:port]` mask entries, port 443 stripped at save time; set by
-- backend/user_secrets.validate_hosts only.
DEFINE FIELD IF NOT EXISTS hosts           ON user_secrets TYPE array<string>;
DEFINE FIELD IF NOT EXISTS header_name     ON user_secrets TYPE string;
DEFINE FIELD IF NOT EXISTS header_template ON user_secrets TYPE string;
-- '' = header mode; a name = the key is appended as this URL query parameter
-- (backend/routes/tool_api/secrets.py). Pre-existing rows read NONE → ''.
DEFINE FIELD IF NOT EXISTS query_param     ON user_secrets TYPE string DEFAULT '';
DEFINE FIELD IF NOT EXISTS enabled         ON user_secrets TYPE bool DEFAULT true;
-- true = http_request writes with this key apply without the approval card
-- (the gate in backend/routes/tool_api/secrets.py). Pre-existing rows migrate to false.
DEFINE FIELD IF NOT EXISTS skip_approval   ON user_secrets TYPE bool DEFAULT false
  MIGRATE EXISTING ROWS AS user_secrets_skip_approval USING $value ?? false FALLBACK false;
DEFINE FIELD IF NOT EXISTS updated_at      ON user_secrets TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS idx_user_secrets_user_name ON user_secrets FIELDS user_id, name UNIQUE;
-- MCP server variables (SYSTEM: mcp-servers): a row with server_id+var_name
-- is this user's value for ONE declared variable of ONE mcp_servers row. The
-- backend mints the row's name as `{server}--{var}` — validate_name is never
-- called on it (its `--` refusal marks backend-minted names apart from
-- user-chosen ones). hosts = the server's CURRENT host at save time, so a
-- url change that moves the host makes the row count as "not set"
-- ("re-enter key") instead of silently sending the key to the new host.
-- Same NONE precedent as documents.idempotency_key: plain rows carry NONE
-- server_id/var_name and do NOT collide under the UNIQUE index (verified on
-- gray, surreal 3.x, for idempotency_key).
-- MCP server personal keys (SYSTEM: mcp-servers): a row with server_id is
-- this user's key for ONE mcp_servers row. The backend mints the row's name
-- as `mcp--{server_id}` — server_id-derived, never from the server's name,
-- so a rename cannot collide (validate_name is never called on it: its `--`
-- refusal marks backend-minted names apart from user-chosen ones). hosts =
-- the server's CURRENT host at save time, so a url change that moves the
-- host makes the row count as "not set" ("re-enter key") instead of
-- silently sending the key to the new host. Same NONE precedent as
-- documents.idempotency_key: plain rows carry NONE server_id and do NOT
-- collide under the UNIQUE index (verified on gray, surreal 3.x, for
-- idempotency_key).
DEFINE FIELD IF NOT EXISTS server_id       ON user_secrets TYPE option<string>;
DEFINE INDEX IF NOT EXISTS idx_user_secrets_server
    ON user_secrets FIELDS user_id, server_id UNIQUE;

-- ─── Page connections (SYSTEM: page-live-data) ──────────────────────────────
-- One row: this html page may ask this address for data with this user's key.
-- `address` is a url prefix (backend/page_connections.covers); a row lives until
-- its user disconnects it, deletes the key, or is deleted.
DEFINE TABLE IF NOT EXISTS page_connections SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS document_id ON page_connections TYPE string;
DEFINE FIELD IF NOT EXISTS user_id     ON page_connections TYPE string;
DEFINE FIELD IF NOT EXISTS secret_name ON page_connections TYPE string;
DEFINE FIELD IF NOT EXISTS address     ON page_connections TYPE string;
DEFINE FIELD IF NOT EXISTS created_at  ON page_connections TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS idx_page_connections_doc_address
    ON page_connections FIELDS document_id, address UNIQUE;
DEFINE INDEX IF NOT EXISTS idx_page_connections_user ON page_connections FIELDS user_id;

-- ─── Personal MCP servers (SYSTEM: mcp-servers) ─────────────────────────────
-- An admin/moderator-defined external MCP server that each user authenticates
-- to with their OWN key (stored as user_secrets rows above), so the remote
-- system sees the user, not a shared service account. `name` is the dsh
-- serverName ([A-Za-z0-9_-]{1,32}, unique — the mcp__<server>__<tool> prefix).
-- auth_mode picks who holds the key: personal (each user, one user_secrets
-- row per (user, server)), shared (one key an admin/moderator sets, stored
-- as Fernet ciphertext on the row) or none. auth_scheme prefixes the key in
-- Authorization (default Bearer, the MCP authorization spec's form for
-- static keys; '' sends the key verbatim).
-- INVARIANT(security): a decrypted MCP key — personal or shared — exists only
-- inside backend/mcp_servers.py's render/check paths and the turn payload's
-- mcp_servers entry — never a log line, a frame, a REST response or the model
-- context; shared_ciphertext is the only stored form of a shared key.
DEFINE TABLE IF NOT EXISTS mcp_servers SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS name       ON mcp_servers TYPE string;
DEFINE FIELD IF NOT EXISTS title      ON mcp_servers TYPE string;
DEFINE FIELD IF NOT EXISTS url        ON mcp_servers TYPE string;
-- 'personal' | 'shared' | 'none' — who holds the key (block comment above).
DEFINE FIELD IF NOT EXISTS auth_mode  ON mcp_servers TYPE string DEFAULT 'personal';
-- ^[A-Za-z0-9._~+/-]{0,32}$ (the save gate): the scheme prefixed to the key
-- in Authorization; '' sends the key verbatim.
DEFINE FIELD IF NOT EXISTS auth_scheme ON mcp_servers TYPE string DEFAULT 'Bearer';
-- Where a user gets a key (http(s) only, validated at the save gate).
DEFINE FIELD IF NOT EXISTS help_url   ON mcp_servers TYPE option<string>;
-- The definer's ruling that every tool of this server runs with no approval
-- card (the driver's ask gate, harness-driver/plugin/src/mcp-servers.ts).
DEFINE FIELD IF NOT EXISTS auto_approve ON mcp_servers TYPE bool DEFAULT false
  MIGRATE EXISTING ROWS AS mcp_servers_auto_approve USING $value ?? false FALLBACK false;
-- The definer's ruling that the server rides a chat only after the agent loads
-- its `mcp-<name>` skill (the driver's lazy mount, harness-driver/plugin/src/
-- mcp-servers.ts). The name must then fit dsh's skill grammar.
DEFINE FIELD IF NOT EXISTS on_demand ON mcp_servers TYPE bool DEFAULT false
  MIGRATE EXISTING ROWS AS mcp_servers_on_demand USING $value ?? false FALLBACK false;
-- The server's own MCP `instructions` and tool names, captured by the last
-- successful connection check: the on-demand skill's description must be
-- known before any connection.
DEFINE FIELD IF NOT EXISTS server_instructions ON mcp_servers TYPE option<string>;
DEFINE FIELD IF NOT EXISTS server_tools ON mcp_servers TYPE array<string> DEFAULT []
  MIGRATE EXISTING ROWS AS mcp_servers_server_tools USING $value ?? [] FALLBACK [];
-- The shared key's Fernet ciphertext and the host_key of the url it was
-- saved against: a url move to another host strands it exactly like a
-- personal key ("re-enter key"). Write-only for everyone incl. the admin.
DEFINE FIELD IF NOT EXISTS shared_ciphertext ON mcp_servers TYPE option<string>;
DEFINE FIELD IF NOT EXISTS shared_host ON mcp_servers TYPE option<string>;
-- users who declined this server (the per-user toggle, all auth modes).
DEFINE FIELD IF NOT EXISTS disabled_by ON mcp_servers TYPE array<string> DEFAULT [];
-- 'public' | 'mod:<moderator uid>' | 'group:<admin group id>' — the same
-- subject vocabulary as model_grants (backend/model_access.py).
DEFINE FIELD IF NOT EXISTS subjects   ON mcp_servers TYPE array<string>;
DEFINE FIELD IF NOT EXISTS created_by ON mcp_servers TYPE string;
DEFINE FIELD IF NOT EXISTS enabled    ON mcp_servers TYPE bool DEFAULT true;
DEFINE FIELD IF NOT EXISTS created_at ON mcp_servers TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS updated_at ON mcp_servers TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS idx_mcp_servers_name ON mcp_servers FIELDS name UNIQUE;
