/**
 * Shared TypeScript interfaces mirroring backend API response shapes.
 *
 * These interfaces are hand-authored and are the ONLY API types the frontend
 * consumes. The tracked repo-root openapi.json remains the backend surface
 * contract: CI (backend-lint) regenerates it from the live route registry and
 * fails on drift, so a backend response_model / route-surface change that goes
 * un-regenerated breaks CI. Keeping these shapes in sync with that contract is
 * a manual step reviewed at the seam, not a codegen.
 */

export type AccessLevel = 'full' | 'commentator' | 'readonly';

/** One row of a project's audiences list (Project.audiences): a subject the
 * project is open to, at a level. The subject is 'public' (every logged-in
 * user; readonly|commentator only, admin-written), 'mod:<uid>' (a moderator
 * group) or 'group:<id>' (an admin group). Effective access = MAX over the
 * member row and every audience row the caller's subjects match. */
export interface Audience {
  subject: string;
  access_level: AccessLevel;
}

export type Language = 'en' | 'ru';

/** Instance role — mirrors the backend Literal (models/auth.py). */
export type Role = 'admin' | 'moderator' | 'user';

/** Account capability tier — mirrors the backend Literal (SYSTEM:
 * capability-tiers). base | voice | ai; NOT a project access level. */
export type Tier = 'base' | 'voice' | 'ai';

export interface User {
  user_id: string;
  name: string;
  email: string;
  role: Role;
  has_pin: boolean;
  /** Pages this user PIN-locked for themselves (SYSTEM: page-lock). /me always sends a
   * list; other User producers (login, admin lists) omit it — read as `?? []`. */
  locked_doc_ids?: string[];
  /** Page-lock grace window, seconds (SYSTEM: page-lock): a PIN-opened page re-locks this
   * long after the tab leaves it. /me always sends it (fresh read of PAGE_LOCK_GRACE_S);
   * login/register omit it — read as `?? null` (fail-safe PIN). 0 = re-lock on leave. */
  page_lock_grace_s?: number;
  /** Artifact Source-view byte cap (see SYSTEM: artifact-serve): the human writer's
   *  refusal ceiling from /me; login/register omit it — read as `?? null`
   *  (no client-side filter; the server cap still refuses every writer). */
  artifact_max_bytes?: number;
  /** Provenance: uid of the account creator (creating manager / invite's invited_by). */
  created_by?: string | null;
  /** Group head (a moderator's uid) — legal only on role='user' rows; null otherwise. */
  moderator_id?: string | null;
  /** Display names for created_by / moderator_id, resolved by GET /api/admin/users
   * (a moderator's scoped list never contains the referenced rows). */
  created_by_name?: string | null;
  moderator_name?: string | null;
  /** Capability flags from /api/auth/me (+ login) — the UI gates on these,
   * never on role string comparisons in TSX. */
  is_admin?: boolean;
  can_manage_users?: boolean;
  /** Admin-only decisions: writing 'public' rows and any-group audience rows
   * (the whole multi-row editor). Gates AudienceSection's admin branch; the
   * backend guard (patch_project) enforces the same line. */
  can_publish_project?: boolean;
  /** The caller's own moderator-group subject ('mod:<uid>') from /me + login;
   * null for an admin or a user without a group. Gates the own-group audience
   * control and the roster invite picker — must agree with the backend
   * require_group_scoped_invite boundary (same derivation, own_group_subject). */
  group_subject?: string | null;
  /** Account tier (see SYSTEM: capability-tiers) from /me + login. The UI hides
   * on can_voice/can_ai, never on the tier string; the server 403
   * (tier_required:*) is the guarantee — the flags only remove triggers. */
  tier?: Tier;
  /** Tier-derived flags: may this account start voice (recording / STT) or
   * AI (chat, agent, pipelines, image gen) features? Admin ⇒ both true. */
  can_voice?: boolean;
  can_ai?: boolean;
  /** Free-text biographical notes about the user (editable by user themselves). */
  user_facts: string;
  /** IANA timezone (e.g. "Europe/Moscow"), auto-detected by the client on session start. */
  timezone?: string | null;
}

/** A user currently connected to the active collab entity (presence chips). */
export interface PresenceUser {
  user_id: string;
  name: string;
  /** Server-side access level for this entity. Lets the UI distinguish editors
   * (full) from viewers/commentators — e.g. the Info-tab "editing now" header only
   * counts editors, mirroring the server's _has_pushed discriminator. */
  access_level: AccessLevel;
}

export interface Project {
  project_id: string;
  name: string;
  /** User-facing short description shown on the dashboard card. Null when unset. */
  description?: string | null;
  status: 'active' | 'paused' | 'done';
  /** Markdown text with project-wide instructions and lore context. Stored in the index document. */
  project_context: string;
  index_doc_id: string | null;
  voice_recording_doc_id: string | null;
  /** Project-wide: the references panel shows image refs as a gallery (true) or as cards. */
  ref_image_preview?: boolean;
  /** Project-wide: the links panel includes notes and the viewer's own chats. */
  links_show_sessions?: boolean;
  editor_toolbar?: boolean;
  last_accessed_doc_id: string | null;
  owner_id: string | null;
  owner_name?: string | null;
  /** The audiences list as stored — every row opens the project to a subject
   * (Audience) at a level, beyond the member rows. [] = members only. The
   * client always PATCHes the FULL list (clearing is []). */
  audiences: Audience[];
  /** Caller's access level for this project, computed server-side from project_members. Null if no access. */
  my_access: AccessLevel | null;
  /** Whether the caller is a project root (the owner, or an admin with a member
   * row) — backend-computed capability flag (backend: is_project_root). */
  is_owner_like?: boolean;
  created_at: string;
  /** Non-owner project member count (excluding owner). 0 when the project is solo. */
  members_count?: number;
}

export interface ProjectMember {
  /** Empty string when this row represents a pending invite (no user yet). */
  user_id: string;
  email: string;
  name: string;
  access_level: AccessLevel;
  pending?: boolean;
}

/** One member of the caller's moderator group — GET /api/me/group-roster
 * ({moderator} ∪ active members minus self; [] for an admin / no group). The
 * invite picker's data source for a group-bound owner. */
export interface GroupRosterEntry {
  user_id: string;
  name: string;
  email: string;
}

export interface SearchSnippet {
  before: string;
  match: string;
  after: string;
}

export interface SearchResult {
  document_id?: string;
  reference_id?: string;
  title: string;
  match_count: number;
  snippet: SearchSnippet | null;
  media_type?: string;
  created_at: string;
  updated_at: string | null;
}

export interface HeadingItem {
  level: number;
  text: string;
  line: number;
}

export interface Document {
  document_id: string;
  project_id: string;
  parent_id: string | null;
  title: string;
  content: string;
  path: string;
  is_index: boolean;
  // 'html' ⇒ an agent-written page rendered in a sandboxed frame; absent = markdown.
  media_type?: string | null;
  // Fractional sort key for sibling order within the tree (newest-first base order).
  // Optional: partial docs from WS create events may arrive before the key is known.
  sort_key?: string;
  headings?: HeadingItem[];
  created_at: string;
  updated_at: string;
  last_save_failed_at?: string | null;
  // Reserved agent-brain subtree markers. Present on
  // system docs returned by the tree payload; undefined for ordinary documents.
  // The persona picker selects direct children of the Personas folder (the doc
  // with system_role === 'system_prompt') by parent_id — not by role tag.
  is_system?: boolean;
  system_role?: string | null;
  // True ⇒ chats rooted in this document's subtree are hidden outside it: from
  // chat recall (decided server-side) and from the chat list (decided client-side
  // in useSortedSessions/SearchPanel), both at READ time, so a move across the
  // boundary just changes what sees it. Absent = false. Drives the doc-tree
  // EyeOff mark + the Access-tab checkbox.
  chats_unindexed?: boolean;
  // Caller's own non-internal key capabilities on this doc (server-derived,
  // plan "glimmering-knitting-pebble"). Omitted when no key exists. Drives the
  // doc-tree key indicator and ParentPickerPopup's reparent warning.
  key_capabilities?: string[];
  // Owner-only flag: this doc is covered by a live anonymous public link
  // (document_shares). Drives the orange doc-tree icon (plan
  // "orange-tree-icon"); absent for non-owners and unshared docs. Precedence
  // vs key_capabilities is resolved in utils/key-icon.ts (agent > public > widget).
  public_share?: boolean;
  // PUBLIC SHARE ONLY: live Yjs tables subtree (JSON) captured server-side by
  // /api/public/{token}/documents/{id}. The public Editor seeds its table widgets
  // from this (mirrors snapshot-preview seeding). Undefined on the authed surface
  // (the live editor reads tables from the collab Yjs handle).
  tables_json?: string | null;
}

export interface DocumentTreeNode extends Document {
  children: DocumentTreeNode[];
}

export interface Checkpoint {
  checkpoint_id: string;
  document_id: string;
  content?: string;
  // Lossless capture of the editable-table state paired with `content`'s anchors
  // (`![label](table:id)`). Returned by GET /api/checkpoints/{id} (full row serialize);
  // null for legacy rows that predate table capture. Drives the snapshot-preview's
  // read-only table rendering (see Editor.tsx seedPreviewTablesDoc).
  tables_json?: string | null;
  label: string;
  comment: string;
  created_by?: string | null;
  user_name?: string;
  created_at: string;
}

export interface DocumentHistoryEntry {
  id: string;
  document_id: string;
  user_id: string | null;
  user_name: string;
  action: 'created' | 'edited';
  created_at: string;
}

export interface FileMeta {
  mime_type?: string;
  file_size?: number;
  duration_sec?: number;
  width?: number;
  height?: number;
  original_name?: string;
}

export interface Reference {
  reference_id: string;
  project_id: string;
  document_id: string | null;
  title: string;
  /** 'file' = a downloadable binary shared by the agent (zip archives today). */
  media_type: 'markdown' | 'audio' | 'image' | 'file';
  source_url: string | null;
  /**
   * The reference body. Optional since the LIST endpoint is metadata-only
   * (content is lazy-fetched per reference via GET /references/{id}). Absent
   * (undefined) on list-sourced refs; present on single-GET / POST / PATCH /
   * upload / status responses and after client-side hydration.
   */
  content?: string;
  /**
   * True when the reference has a non-empty body server-side. Carried ONLY by
   * the LIST endpoint (metadata-only serializer); absent on single-GET/POST/etc.
   * Lets the UI distinguish "empty ref" (false) from "content not yet loaded"
   * (true + `content === undefined`) so a content-less ref shows a loading
   * state instead of an empty editor (no-silent-degradation).
   */
  has_content?: boolean;
  /**
   * see SYSTEM: inbox — VIEWER-relative unread flag: this reference arrived
   * from OUTSIDE (a widget key or an MCP key) for the CURRENT user and has not
   * been opened. Always present on the authed LIST (false for everyone else —
   * the raw recipient id never crosses the wire); absent on public-share rows.
   */
  unread?: boolean;
  /** Audio/image processing pipeline status. Null for markdown refs (no processing needed). */
  processing_status: 'uploading' | 'queued' | 'processing' | 'ready' | 'error' | null;
  file_path: string | null;
  file_meta: FileMeta | null;
  /** Soft-archived: hidden from the default LIST, restorable — archived refs dim
   * in place, sink below live refs when
   * "Show archived" is on, and a second trash click soft-deletes them. */
  archived?: boolean;
  /**
   * Persisted manual order within the reference's host group: `(sort_key, reference_id)` ASC inside a tier; a
   * new ref mints the TOP key of its group. A row without one reads as ''.
   */
  sort_key?: string | null;
  headings?: HeadingItem[];
  updated_at: string;
  created_at: string;
  /**
   * The reference CREATOR's identity + denormalized nickname (plan
   * reference-card-author-nickname). Surfaced so RefCard can show "<nick>" as the
   * last meta segment for someone ELSE's reference. Absent (undefined/null) for
   * impersonal/legacy creations → the UI renders no author segment.
   */
  created_by?: string | null;
  created_by_name?: string | null;
}

/** ONE key row with a capabilities set:
 * widget = audio widget on the bound doc, agent = MCP/Tool-API sandboxed to the
 * doc's subtree. The plaintext token is shown only once at mint time. */
export interface ApiKey {
  key_id: string;
  label: string;
  document_id: string;
  capabilities: string[];
  auto_apply?: boolean;
  created_at: string;
  last_used_at: string | null;
}

export interface AgentConfig {
  config_id: string;
  document_id: string;
  config_doc_id: string;
  target_doc_id: string;
  project_id: string;
  trigger_event: string;
  title_template: string | null;
  model: string | null;
  /** NONE on rows predating the field = extractor. */
  kind?: 'extractor' | 'digest' | null;
  /** Who created the binding; a digest reads this user's chats by default. */
  created_by?: string | null;
  /** Digest only: whose chats are read. */
  subject_user_ids?: string[] | null;
  created_at: string;
}

// ─── AI Chat ─────────────────────────────────────────────────────────────────

// ARCH: the agent line (harness) is the ONLY AI line — every AI chat is an agent
// chat. There is no
// Ask/read-only line and no `mode` axis on the wire, and so no `ChatMode`
// (ask|agent) Literal. The only selector is `agent_auto` (confirm <->
// auto-apply), expressed as `ChatUIMode`.

// WHY: the apply-mode selector. With the
// Ask line gone there is no 'readonly' — every AI chat is an agent chat; the only
// choice is confirm vs auto-apply. Kept as a 2-option union (the former 3-option
// name is preserved to avoid a separate rename refactor).
export type ChatUIMode = 'agent_confirm' | 'agent_auto';

// WHY (agent_auto persistence): the agent-role dropdown is DERIVED
// from the persisted `agent_auto` column, not an in-memory UI map. This is the
// single read-time helper used by the store send paths + ChatInput. The choice
// survives reload because it is a backend column (mirrors model/system_prompt_id).
//
// There is no `mode` read — every AI chat is an agent chat, so the result is
// driven solely by `agent_auto`.
export function deriveUIMode(
  session: { agent_auto?: boolean } | null | undefined,
): ChatUIMode {
  if (!session) return 'agent_confirm';
  return session.agent_auto ? 'agent_auto' : 'agent_confirm';
}

// WHY: canonical WRITE-time inverse of deriveUIMode. Maps the apply-mode
// selector back to the persisted agent_auto bool. Single source so every write
// path (setSessionUIMode ghost + session branches, ChatInput memo) stays in
// lockstep with deriveUIMode — adding a ChatUIMode value requires updating only
// these two helpers, not scattered call sites.
// There is no `mode` half (no wire field); only agentAuto is returned.
export function inverseUIMode(mode: ChatUIMode): { agentAuto: boolean } {
  return { agentAuto: mode === 'agent_auto' };
}

// One still-held mutating call (mid-turn approval): the backend is parking the
// Tool-API request until the user decides (allow once / allow for the session /
// reject). The turn's `lore/verdict-ask` node renders it, live and after a
// reload alike; the resolved call's tool result replaces the card.
export interface PendingVerdict {
  call_id: string;
  tool_name: string;
  /** Approved one call at a time (a per-call tool or a write to the agent's
   * configuration): no "allow for this chat". */
  per_call?: boolean;
}

// The abnormal-end halt vocabulary, rendered as the halt card. `steps`/`limit`
// are present only on a HISTORICAL `step_limit` halt (the deleted turn_budget's
// label — persisted rows still carry the counters; no live halt reason emits
// them). `output_token_limit` is the live model-side max-tokens halt;
// `step_limit` stays in the union so old rows keep rendering. `disconnected` is
// minted by the backend's disconnect-finalization path (the frame consumer dropped
// mid-turn) — it carries `steps` but no `limit` and no Continue button (resume
// is re-running consolidate_memory, which auto-resumes).
export type HaltReason =
  | 'tool_call_limit'
  | 'repeat_limit'
  | 'step_limit'
  | 'output_token_limit'
  | 'context_limit'
  | 'disconnected';

// ARCH (plan reasoning-effort-selector): the gateway's per-model reasoning
// capability — a GET /chat/models `reasoning` map entry, projected backend-side
// from the gateway's /v1/capabilities. effort_levels are the model's ADVERTISED
// levels, rendered verbatim by the composer dropdown (the router owns the
// spelling; the harness resolves Default).
export interface ReasoningCapability {
  supported: boolean;
  effort_levels: string[];
}

/** chat_sessions.memory: what memory the chat received, on the turn of
 * `message_id`. `error` set = the persona's memory is off and why; titles are
 * resolved at read (GET /chat/sessions/{id}/memory). */
export interface ChatMemoryRecord {
  message_id: string;
  chats: { sid: string; date: string }[];
  // The «Left open» topics the block carried; absent on records older than it.
  threads?: { sid: string; message_id: string; title: string }[];
  error: string | null;
}

/** chat_sessions.recall: the earlier conversations the persona recalled on its
 * own (a `chat_recall_budget` persona), on the turn of `message_id`. Written
 * only with hits, so it has neither an error nor an empty state; titles are
 * resolved at read (GET /chat/sessions/{id}/memory, key `recall`). */
export interface ChatRecallRecord {
  message_id: string;
  chats: { sid: string; date: string }[];
}

export interface ChatSession {
  session_id: string;
  project_id: string;
  document_id: string | null;
  reference_id: string | null;
  // ARCH: the document-session's
  // own title, served by the backend (thin client). Present on list rows; null on
  // create/update responses (the client falls back to its document tree). A
  // ref-scoped chat carries reference_title instead (document_title is null there).
  document_title?: string | null;
  // WHY: a reference-scoped chat's parent IS the reference (ref: prefix),
  // never its owning document — even when created in split view. reference_title is
  // the reference's OWN title (backend serializer). Why: the chat's identity is
  // the entity it was created on (a recurring user rule).
  reference_title?: string | null;
  // ARCH: the DOCUMENT whose subtree hosts the
  // chat — the reference's parent for a reference chat, document_id itself
  // for a doc chat, null for a doc-less chat. Server-authored from the ref
  // map; the client cannot derive it (references load per open document
  // only). Read by the chats_unindexed list projection.
  host_document_id?: string | null;
  user_id: string;
  title: string;
  model: string;
  // ARCH (line pinning): the agent line this session is pinned to ('pi' |
  // 'harness'), written once at create. There is no UI picker (the pilot is
  // operator/API-only); the client renders it, the backend routes on it.
  system_prompt_id: string | null;
  // ARCH (plan reasoning-effort-selector): the per-session reasoning effort.
  // null = Default (no reasoning_effort on the wire, the provider's default
  // applies); an explicit
  // value must be in the target model's advertised list (the PATCH guard 400s
  // outside it). Reset to null on model change. Optional like
  // context_tokens_used — wire-authored, never client-constructed.
  reasoning_effort?: string | null;
  is_note?: boolean;
  /**
   * see SYSTEM: inbox — VIEWER-relative unread flag: this NOTE arrived from
   * OUTSIDE (a widget key) for the CURRENT user and has not been opened. The
   * raw recipient id never crosses the wire; false for everyone else's view.
   */
  unread?: boolean;
  // ARCH: note display fields
  // derived live from messages by the backend (never read `title` for notes).
  // first/last preview + message_count stay note-only (is_note=true); undefined
  // for AI chats.
  first_message_preview?: string | null;
  last_message_preview?: string | null;
  message_count?: number;
  // ARCH: present on EVERY session (notes +
  // AI) — the time of the last message, derived read-time by the backend. Null
  // for a freshly-created / just-PATCHed row; the UI falls back to updated_at.
  last_message_at?: string | null;
  // base64 v1 Yjs RelativePositions (collab/note-anchor-wire.ts); null on a legacy row.
  anchor_rel_start?: string | null;
  anchor_rel_end?: string | null;
  anchor_quote?: string | null;
  // ARCH: `mode` is no longer on the wire
  // (the Ask line + its axis are deleted). The backend serializer drops the
  // column; every AI chat is an agent chat. The surviving selector is agent_auto.
  target_doc_id?: string | null;
  // WHY (agent_auto persistence): persisted "Full auto" dropdown state.
  // The UI mode is DERIVED from agent_auto via deriveUIMode(); survives reload.
  agent_auto?: boolean;
  // Kept out of the agent's chat-recall search index (server-authoritative,
  // one value per conversation).
  unindexed?: boolean;
  // The persona whose conversation memory holds this chat (one value per
  // conversation): a persona document id, '' = Default (no memory); absent
  // until the chat's first turn stamps it.
  origin_persona_id?: string | null;
  // List rows only: the selected persona (system_prompt_id) has conversation
  // memory ON (server-parsed frontmatter). Absent on create/update responses.
  persona_memory?: boolean;
  // List rows only (AI chats): dsh's agent runs a turn for this chat at read
  // time — seeds the list's 'working' mark after a reload.
  running?: boolean;
  // The conversation memory this chat received (server-authored; the send
  // reply carries it after the turn that recorded it). null/absent = none decided.
  memory?: ChatMemoryRecord | null;
  // The auto-recall this chat received (server-authored; the send reply carries
  // it after the turn that recorded it). null/absent = none recorded.
  recall?: ChatRecallRecord | null;
  // ARCH (plan session-title-from-the-harness): the title pin — a PATCH title
  // (user rename) sets it backend-side, and the harness titler's relayed
  // revision skips pinned rows. Frontend never writes it; declared because
  // `SELECT *` ships the column to the client.
  title_user_set?: boolean;
  // ARCH: thread identity — a branch is its own
  // session row sharing thread_id with its siblings (= the ROOT session's
  // id; null on pre-migration rows, each then its own thread).
  // forked_from_session/forked_after_origin name a branch's provenance; the
  // ROOT row's active_branch_id is the last-opened branch the chat list
  // previews. Server-authored; the client reads them to tell a branch from
  // its thread.
  thread_id?: string | null;
  forked_from_session?: string | null;
  forked_after_origin?: string | null;
  active_branch_id?: string | null;
  // ARCH: last-known context occupation for the token-usage gauge — the tokens
  // the active session's discussion occupies. Updated once per NORMAL turn from
  // the context_usage frame; null before the first turn / pre-migration. The
  // persisted figure is used only — the cap below is live, never persisted.
  context_tokens_used?: number | null;
  // ARCH: the gauge's live denominator, taken from the LAST context_usage
  // frame's cap (the harness projection + Lore's threaded context_window — the
  // model's real context length). Preferred over the /models
  // effectiveCap(...) fallback from the first frame on; null before it (the
  // fallback then rules — see misc-slice.ts).
  context_window?: number | null;
  // WHY: the context-length nudge level — how many of the configured
  // thresholds the person already answered for this chat (null = 0). The
  // client PATCHes k when a banner is answered; the thresholds come from
  // GET /chat/models `context_nudge` × the live window, computed client-side.
  context_nudge_level?: number | null;
  created_at: string;
  updated_at: string;
  // Emitted by serialize_record for every `*_at` field (pre-formatted for display).
  // Undeclared here until the wire-contract test found them.
  created_at_fmt?: string;
  updated_at_fmt?: string;
}

/** A file dropped on the AI chat, already in the sender's sandbox workspace —
 * the POST /projects/{id}/sandbox/attachments reply, carried on the message as
 * a record that it was attached (the workspace may since have been reset). */
export interface ChatFile {
  id: string;
  name: string;
  size: number;
  mime: string;
  path: string;
}

export interface ChatMessage {
  message_id: string;
  chat_id: string;
  parent_id: string | null;
  role: 'user' | 'assistant';
  content: string;
  // images holds base64 data URIs. list_messages OMITs them (heavy payload) and
  // sends image_count instead; the bubble lazy-fetches the URIs. Present (already
  // hydrated) on the create echo / optimistic sends.
  images?: string[];
  image_count?: number;
  files?: ChatFile[];
  model?: string;
  unsaved?: boolean;
  // WHY: this field is snake_case because it IS the wire name — the chat frame
  // and the driver's replayed frames carry it verbatim, and a camelCase name
  // here would type-check fine while every tool chip silently rendered null
  // ARCH: the abnormal-end halt
  // card, its own column (NOT a `segments` member anymore). The reason is the
  // backend's ABNORMAL-end vocabulary (`error`, `stream_failed`,
  // `turn_timeout`, `line_unreachable`, `disconnected`) — a STRING, wider than
   // the live budget-halt segment's typed `HaltReason` union (which the
   // persisted segment path already outgrew the same way — its declared
   // `HaltReason` was honest only on paper). The renderer casts to HaltCard's
   // prop; an unknown reason renders degraded-but-visible.
  halt?: { reason: string; steps?: number; limit?: number };
  // The driver's replayed frames for this turn — the reload input of the
  // assembler (see SYSTEM: dsh-conversation). Present only on the wire:
  // loadMessagesFor feeds them to replaceWindowFromRows and strips the key, so
  // nothing downstream reads it.
  frames?: unknown[];
  // The messages GET marks the row
  // whose turn is STILL OPEN (the trailing no-end_seq turn, backend
  // _mark_open_turn). Present only on the wire — adoptOpenTurn consumes it and
  // stripFrames drops it with `frames`; the store never carries it.
  open_turn?: boolean;
  // The plugin's fold of the OPEN turn's live stream (dsh's
  // SessionAssistantStreamAccumulator snapshot) — the reload's streamed-text
  // baseline. Present only on the wire, on the open row beside `open_turn`:
  // adoptOpenTurn seats the transient tail from it and stripFrames drops it;
  // the store never carries it.
  assistant_stream?: unknown;
  author_id?: string;
  author_name?: string;
  // ARCH: the row's identity ACROSS branch
  // copies — a prefix copy keeps the source row's origin (or the source's own
  // id when it had none). The fork switcher compares origins, never row ids;
  // `origin_id ?? message_id` is the row's effective origin. Absent on
  // pre-migration rows (each is its own origin).
  origin_id?: string | null;
  created_at: string;
  // Emitted by serialize_record for every `*_at` field (pre-formatted for display).
  // Undeclared here until the wire-contract test found it.
  created_at_fmt?: string;
}

export interface SemanticSearchHit {
  kind: 'document' | 'reference';
  parent_id: string;
  parent_title: string;
  heading: string | null;
  snippet: string;
  offset_start: number | null;
  offset_end: number | null;
  score: number;
}

/** The project search panel's corpus: documents by text, documents by meaning,
 * or the person's own chats by meaning. */
export type SearchMode = 'fulltext' | 'semantic' | 'chats';
export type SearchDocMode = Exclude<SearchMode, 'chats'>;

/** One hit of GET /projects/{id}/chat-search — a message of the person's own
 * chat. `thread_id` is the thread ROOT (the row carrying active_branch_id);
 * `document_id` is the root's document (null = a project-level chat);
 * `sibling` = that document lies under the anchor document. */
export interface ChatSearchHit {
  chat_id: string;
  thread_id: string;
  chat_title: string;
  document_id: string | null;
  message_id: string;
  role: 'user' | 'assistant';
  created_at: string | null;
  snippet: string;
  question?: string;
  score: number;
  sibling: boolean;
}

/** The Search panel's last COMPLETED search, kept so a return to the panel (it
 * unmounts while the chat tab shows a hit) shows the same list at the same
 * scroll instead of searching again. `key` names everything the request was
 * made from; a mismatch searches again. Fulltext hits live in `searchResults`. */
export interface SearchSnapshot {
  key: string;
  docId: string | null;
  scopeThisDoc: boolean;
  memoryOnly: boolean;
  exactMatch: boolean;
  semanticHits: SemanticSearchHit[];
  chatHits: ChatSearchHit[];
  scrollTop: number;
}

/** The entity a Search-panel hit click opens: a document, or a reference (whose owning
 * document is known only once the navigation resolves it). */
export type SearchHitTarget = { documentId: string } | { referenceId: string };

/**
 * True when a reference has a non-empty body server-side.
 *
 * List-sourced refs carry `has_content` (metadata-only LIST); hydrated / single-GET /
 * POST refs carry `content` directly but no `has_content`. This unifies both so any
 * gating UI (send-to-agent, embed availability) works regardless of how the ref was
 * loaded. INVARIANT: prefer `has_content` when present (authoritative server signal),
 * else fall back to the loaded content. Why: has_content is the server's authoritative emptiness signal; content may be stale or lazy.
 */
export function hasReferenceContent(ref: Pick<Reference, 'has_content' | 'content'>): boolean {
  if (ref.has_content !== undefined) return ref.has_content;
  return !!(ref.content && ref.content.trim());
}
