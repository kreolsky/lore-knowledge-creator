/** ChatState interface and Set/Get aliases for slice creators. */
import type { PressedImageMeta } from '../../chat/attach-image';
import type { ChatUIMode, ChatSession, ChatMessage, ChatFile, Reference, ReasoningCapability } from '../../types';
import type { ConversationVM, SubagentCatalogEntry, TodoItem, TurnRange } from './conversation-feed';
import type { QueuedMessage } from '../../chat/inbox-queue';

/** A composer file chip: a dropped file on its way into the sandbox
 * workspace (`uploading`), there (`done`, with the server's record), or
 * refused (`error` — shown, never sent). */
export interface PendingFile {
  /** Client-local id (the server's id exists only once uploaded). */
  key: string;
  projectId: string;
  name: string;
  size: number;
  mime: string;
  status: 'uploading' | 'done' | 'error';
  /** 0..1 while uploading. */
  progress: number;
  uploaded?: ChatFile;
}

/** One switcher option: one DISTINCT continuation after the fork origin and
 * the session that opens it (server-shaped, GET /sessions/{id}/forks). The
 * server lists the active session's own continuation too (`current`) and
 * orders the options identically for every branch of the thread. */
export interface ForkOption {
  session_id: string;
  next_origin: string | null;
  created_at: string | null;
  current: boolean;
}

/** One fork point of the active branch: the origin P the options fork after
 * (null = the virtual "before the first message" of a migrated legacy
 * chat with several first messages). */
export interface ForkEntry {
  after_origin: string | null;
  options: ForkOption[];
}

/** The read-only view of a subagent child's own run (plan
 * subagent-conversation-view): the SECOND feed's publication over the child's
 * replayed log, plus the view's own load state. The child's seq space
 * overlaps its parent's, so nothing of it ever enters the parent's
 * `conversation` — the view renders this slot alone. */
export interface ChildViewState {
  childId: string;
  /** The catalog name the plate showed (the view's title). */
  name: string;
  status: ChildViewStatus;
  /** The child's last replayed turn is still open in its log: the view shows
   * what the log held at load time and reloads when the child's settle notice
   * reaches the parent (ChildRunView). */
  running: boolean;
  conversation: ConversationVM[];
  /** `[seq, time]` of every replayed frame that carries a `time` (dsh's
   * epoch ms per log event), ascending by seq — a task row's date. */
  frameTimes: Array<[number, number]>;
  /** The child's own standing task list (its `todo/write` fold). */
  todos: TodoItem[] | null;
  /** The failed load's reason (status `error`), shown under the sentence. */
  error: string | null;
}

/** `loading` — the run is being read; `ready` — the run is on screen;
 * `unavailable` — the child ran but its log is gone (dsh retention), a
 * distinct answer from an empty run and from a failed load; `error` — the
 * read failed (driver down, network), retryable. */
export type ChildViewStatus = 'loading' | 'ready' | 'unavailable' | 'error';

/**
 * The single streaming state machine object.
 *
 * It stands in for the former flat fields (isStreaming/streamingContent/
 * streamingMessageId/abortController). `ChatState.streaming`
 * is this object while a turn is in flight, or `null` when idle.
 * `streaming === null` ⟺ the former `isStreaming === false`.
 */
export interface StreamingState {
  // The chat whose turn this slot shows. The slot belongs to the ACTIVE
  // chat only: a turn running in a chat that is not shown holds NO slot (its
  // facts live on the harness registration), so leaving a streaming chat
  // drops the slot and never the turn.
  sessionId: string;
  /** The assistant message id deltas accumulate onto (former streamingMessageId). */
  messageId: string | null;
  /** Accumulated assistant text (former streamingContent). */
  content: string;
  /** The in-flight AbortController (former abortController). */
  controller: AbortController | null;
}

/**
 * Single options object for createSession (every entry point: ChatInput
 * lazy-create, setSessionMode agent branch, "+"). Replaces the
 * prior 7-positional-arg signature.
 *
 * INVARIANT (explicit-null-vs-omitted): systemPromptId / parentSessionId use
 * `string | null | undefined` — `undefined` (omitted) means "inherit" (backend
 * resolver walks Reference → parent Document → defaults), while an explicit
 * `null` means "use default" (no prompt / no parent). The POST body is built
 * off `systemPromptId !== undefined` so the backend keeps distinguishing the two.
 */
export interface CreateSessionParams {
  projectId: string;
  documentId?: string;
  model?: string;
  systemPromptId?: string | null;
  referenceId?: string;
  parentSessionId?: string | null;
  focus?: boolean;
  agentAuto?: boolean;
  // Created already out of the chat-recall search index.
  unindexed?: boolean;
  targetDocId?: string;
  // The ghost's explicit reasoning effort.
  // Only a REAL value is ever passed; omitted = Default (the POST leaves the
  // column absent). Unlike systemPromptId there is no null-vs-undefined
  // distinction to carry — both mean Default here.
  reasoningEffort?: string;
}

export interface ChatState {
  // Sessions
  sessions: ChatSession[];
  // INVARIANT: activeSessionId must reference an entry in sessions or be null  Why: a dangling id makes every sessions.find(...) return undefined; the chat UI resolves the active session off this pointer, so it must always resolve or be null (ghost state).
  activeSessionId: string | null;
  // Current document whose sessions are loaded
  documentId: string | null;

  // Messages
  // WHY: should only contain messages belonging to activeSessionId  Why: messages[] is the active session's display buffer, swapped wholesale on switch; mixing another session's messages here would leak them across sessions.
  messages: ChatMessage[];
  messagesLoading: boolean;
  // WHY: true only after a loadMessages FAILURE; cleared on a successful load,
  // session switch, and load entry. Why: a load failure otherwise leaves messages=[]
  // + messagesLoading=false → MessageList falls through to the empty state, making an
  // error indistinguishable from "no messages" once the toast dismisses (empty state
  // must look distinct from error state).
  messagesError: boolean;
  // INVARIANT: a single "scope is resolving" gate spanning loadSessions entry →  Why: one spanning gate keeps MessageList on a single spinner so it never flashes the empty start-state mid-load on a document change (empty vs loading must stay distinct).
  // resolver → loadMessages, so MessageList shows ONE spinner and never flashes
  // its empty ("start conversation") state mid-load on a document change. Set
  // true synchronously in loadSessions only on a real document change; cleared at
  // every terminal point that does not reach loadMessages, and by loadMessages
  // when its fetch settles. Why: empty state (no chats) must be distinguishable
  // from loading state — deriving empty from messages.length===0 alone flashes.
  chatScopeLoading: boolean;

  // The switcher projection of the ACTIVE session (see SYSTEM:
  // chat-branch-sessions — GET /sessions/{id}/forks): for every origin P on
  // this branch, the thread's OTHER branches continuing differently after P.
  // Empty for a session with no forks; cleared on every session switch.
  forks: ForkEntry[];

  // One-shot scroll target set by opening a chat search hit: MessageList
  // scrolls `messageId` into view once `sessionId` is the shown chat and its
  // messages have landed, then clears it. A target for any other chat is
  // dropped, never applied to the one shown. `snippet` (the hit's raw text)
  // narrows the landing to the passage inside the message.
  pendingScroll: { sessionId: string; messageId: string; snippet?: string } | null;

  // Streaming: the tightly-coupled streaming state machine lives in ONE object so
  // it is manipulated as a unit — split across flat fields, a reset could clear
  // `streamingMessageId` but leave `streamingContent`, etc.
  // `streaming === null` means "not streaming".
  // WHY: streaming.messageId + content + controller
  // are set together and cleared together; never partially.  Why: a partial clear leaves zombie streaming state (controller dropped while content lingers, or a stuck streaming flag), so they are set/cleared as one atomic unit.
  // INVARIANT(corruption): streaming === null || streaming.sessionId === activeSessionId.
  // Why: the slot renders the ACTIVE chat's turn; a slot owned by another chat
  // would make the composer/Stop of the shown chat drive a turn it cannot see,
  // and a turn left behind would clobber the next chat's slot at its terminal.
  // Every write of activeSessionId clears the slot or seats one for the new id.
  streaming: StreamingState | null;

  // The dsh assembler's published nodes (SYSTEM: dsh-conversation) — the ONE
  // timeline the AI chat renders over. Plain-data projection of the engine's
  // node list; the engine itself is module-level (conversation-feed.ts), never
  // Zustand state. Published per the assembler's own cadence (animation-frame
  // batches streaming chunks; immediate on boundaries).
  conversation: ConversationVM[];
  // Assistant message id → the [min, max] seq window of that turn's fed
  // frames. Ownership is inclusive on both ends (turn windows are disjoint);
  // rebuilt wholesale by replaceWindowFromRows on every reload.
  turnRanges: Record<string, TurnRange>;
  // The live turn's boundary: the engine tail when the turn was seated (ids).
  // Nodes anchored above it render in the streaming message; null between
  // turns.
  turnStartSeq: number | null;
  // The driving session's standing task list — dsh's `todos` projection
  // restated in the feed (foldTodos); null when the agent wrote none this turn.
  todos: TodoItem[] | null;
  // The session's subagent catalog facts in feed order (the feed's
  // foldCatalog over the fed `subagent/catalog` facts, inherited ones
  // included) — what a settled `subagent` plate resolves its "open run"
  // action through (catalogChildFor). Rebuilt with the window; [] when the
  // chat ran no child.
  subagentCatalog: SubagentCatalogEntry[];
  // The read-only view of a subagent child's own run (child-view-slice.ts):
  // the second feed's publication + its load state. null = the parent chat
  // is shown. In-memory only — a reload drops it (the plate reopens it).
  childView: ChildViewState | null;

  // Models
  models: string[];
  // ARCH: vision-capable model ids (subset of `models`), sourced from GET
  // /chat/models `vision_models` (backend projects the gateway's per-model
  // metadata; the send-time image gate asks the driver — the same roster).
  // Drives the Eye badge in the model picker. Capability flag, not session
  // state → NOT cleared by reset() (mirrors models/agentAvailable).
  visionModels: string[];
  // Utility-picker roster (GET /chat/models `tool_models`): `models` plus the
  // tools-tier models every user may pick for utilities but never in chat.
  // Capability list → NOT cleared by reset() (mirrors visionModels).
  toolModels: string[];
  // Model ids whose gateway entry declares `structured_outputs` (GET /chat/models
  // `structured_output_models`) — the extractor sends json_schema strict, so its
  // model picker offers only these. NOT cleared by reset().
  structuredOutputModels: string[];
  // Per-model real context window (sourced from GET /chat/models `context_windows`,
  // the gateway's `context_length`). The PRIMARY cap source for the gauge
  // (effectiveCap). Capability map, not session state → NOT cleared by reset()
  // (mirrors models/agentAvailable). Only models the gateway reported a window for
  // are present; others fall back.
  contextWindows: Record<string, number>;
  // GET /chat/models `context_nudge` ({floor_tokens, percents}) — the instance's
  // new-chat suggestion dial. The thresholds are
  // computed CLIENT-side against the live window (utils/context-nudge.ts): the
  // window exists only in the turn's stream and the backend derives nothing.
  // null until /models resolves or when the body omits it → no banner.
  // Instance config, not session state → NOT cleared by reset() (mirrors
  // contextWindows).
  contextNudge: { floor_tokens: number; percents: number[] } | null;
  // ARCH: per-model reasoning capability map
  // (GET /chat/models `reasoning`, the backend's projection of the gateway's
  // /v1/capabilities). The effort dropdown's single source — {} when the
  // gateway has no such endpoint (feature absence: no dropdown, no banner).
  // Capability map, not session state → NOT cleared by reset() (mirrors
  // models/visionModels).
  reasoning: Record<string, ReasoningCapability>;
  modelsLoaded: boolean;
  defaultModel: string;
  // NOTE: maxAttachmentMb lives in app-store (single-source).
  // loadModels writes it via useAppStore.setMaxAttachmentMb.
  // SYSTEM: chat-agent-availability. Sourced from GET /chat/models
  // so the composer proactively disables the Agent option when the agent service is
  // unavailable (instead of erroring at send time). Defaults to agentAvailable=false
  // (pessimistic) until loadModels resolves — the Agent option stays disabled until
  // a positive signal arrives, matching the "no silent degradation" rule.
  agentAvailable: boolean;
  agentUnavailableReason: string | null;

  // UI signals
  pendingInputFocus: boolean;
  // The composer's model picker, opened by a turn refused with 403
  // `model_forbidden` so the user picks an available model (ChatInput
  // controls the Dropdown with it).
  modelPickerOpen: boolean;
  // The project's memory-ON persona ids ('' = Default) — the ONE client copy,
  // read by the persona picker and the chat list's Brain marks.
  memoryPersonaIds: ReadonlySet<string>;
  memoryPersonasProject: string | null;
  pendingImages: string[];
  // Sizes of the pressed images for the chip label, keyed by data URL. Absent for
  // an image returned from the queue: only the size label goes missing.
  pendingImageMeta: Record<string, PressedImageMeta>;
  // Presses in flight; send waits for them (attach-image.ts).
  pressingImages: number;
  // Files dropped on the AI chat (full access only), uploaded on drop. The
  // send carries the `done` ones; in-memory like pendingImages.
  pendingFiles: PendingFile[];
  // SYSTEM: chat-draft — the composer text held in the store (ONE shared string,
  // session-agnostic) so it survives ChatPanel unmount on right-panel tab switches.
  // Mirrors the prior in-mount useState semantics (text already crossed session
  // switches). In-memory only: cleared on send and on reset() — F5 drops it (the
  // user's call, consistent with pendingImages). Contrast note-chat's
  // PER-SESSION drafts (a note draft is thread-scoped).
  draft: string;

  // The ACTIVE chat's queue — dsh's next-turn inbox as the browser folds it
  // (see SYSTEM: chat-message-queue, inbox-slice.ts). Survives a reload (the
  // messages GET seeds it) and shows in every tab of the owner.
  inboxQueue: QueuedMessage[];
  // The ACTIVE chat's dsh agent is running a turn (relayed `dsh_status`). A
  // send while it is — or while the queue is non-empty — queues in dsh with
  // no optimistic row; Stop and the busy composer read it beside `streaming`.
  dshRunning: boolean;
  // ARCH: sessions whose dsh agent is running a turn — folded from
  // `dsh_status` frames of ANY chat (streaming.ts), not just the active one,
  // so the chat list rows can carry a "working" mark. Unlike `dshRunning`
  // (the active chat's gate, reset on every switch), the set survives
  // session switches; reset() and a project-WS resync clear it (a socket gap
  // may have swallowed the terminal status — no mark beats a permanent
  // false one).
  runningSessions: ReadonlySet<string>;
  // The idle send whose turn this tab is opening: its chip is hidden (dsh
  // inserts the message into the inbox and claims it at once, and the
  // optimistic bubble already shows it). `messageId` = dsh's id from the
  // POST reply; until then the chip is matched by text. Null otherwise.
  liveSend: { userMsgId: string; text: string; messageId: string | null } | null;

  // SYSTEM: ghost-chat overrides. A ghost
  // (activeSessionId === null) is fully configurable pre-send: the agent_auto
  // toggle + system-prompt + model are held client-side and applied at
  // materialization (createSession). agent target resolves to the open entity.
  // WHY: a fresh ghost VISIBLY  Why: pre-fills model + agent_auto + system_prompt_id from the last active AI chat so a new ghost inherits the user's settings instead of silently resetting to defaults (agent_auto is client-side only — the backend walk doesn't cover it).
  // pre-fills model + agent_auto + system_prompt_id from the LAST ACTIVE
  // AI chat in the current scope. The source is `get().sessions` (current scope,
  // ORDER BY updated_at DESC server-side): the active session if present in
  // scope, else the latest-by-updated_at session; bare defaults when the scope is
  // empty. agent_auto is CLIENT-SIDE ONLY — the backend never inherits it
  // (its latest-of-scope walk covers only model + system_prompt_id). So
  // initGhostFromScope is the single place that bridges the gap; without it a
  // "+" / discard / openChatWithReference ghost would silently drop agent_auto.
  // There is no ghost mode axis; ghostAgentAuto is the only pre-send apply-mode
  // override.
  ghostAgentAuto: boolean;
  // The ghost's pre-send "unindexed" choice. Never inherited from a donor chat:
  // every new chat starts searchable unless the user opts it out.
  ghostUnindexed: boolean;
  ghostSystemPromptId: string | null;
  ghostModel: string;
  // ARCH: the pre-send reasoning-effort
  // override (mirrors ghostModel). null = Default. Cleared TOGETHER with
  // ghostModel on a ghost model change — a stale level under a non-reasoning
  // model would pass the router untouched and die upstream. Inherited
  // client-side from the scope donor at initGhostFromScope (the backend
  // create-walk inherits model + prompt but NOT reasoning_effort, so this is
  // the bridge — same rationale as agent_auto).
  ghostReasoningEffort: string | null;

  // ARCH (agent_auto persistence): the 2-option apply-mode selector
  // (agent_confirm / agent_auto) is DERIVED from the persisted session row's
  // agent_auto via deriveUIMode() — not held in an in-memory map. The per-session
  // choice survives reload because it is a backend column (mirrors
  // model/system_prompt_id).
  setSessionUIMode: (mode: ChatUIMode) => void;
  // Toggle the active chat (or the ghost) in/out of the chat-recall index;
  // optimistic, rolled back with an error toast on a failed PATCH.
  setChatUnindexed: (value: boolean) => Promise<void>;

  // Actions — images (pending attachments before send)
  addPendingImage: (dataUrl: string, meta?: PressedImageMeta) => void;
  removePendingImage: (index: number) => void;
  clearPendingImages: () => void;
  // Actions — files (uploaded into the sender's sandbox workspace on drop)
  addPendingFile: (projectId: string, file: File) => void;
  // Removing a chip before the send takes the file back out of the workspace.
  removePendingFile: (key: string) => void;
  // After a send: the files stay in the workspace (the agent's material).
  clearPendingFiles: () => void;
  // Already-uploaded files back as chips (a Stop's returned queue).
  restorePendingFiles: (projectId: string, files: ChatFile[]) => void;

  // Actions — draft (see the `draft` field by pendingImages)
  setDraft: (v: string) => void;

  // Actions — sessions
  loadSessions: (projectId: string, documentId?: string) => Promise<void>;
  // ARCH: open a fresh client-only ghost (activeSessionId = null) for the open
  // entity. Single entry point for "Add chat", post-delete ghost, discard/reset.
  // Sync-attaches the open entity, resets ghost overrides to defaults. No POST.
  startGhostChat: () => void;
  // Ghost overrides (pre-send config held client-side). Applied at materialization.
  setGhostSystemPrompt: (id: string | null) => void;
  // ARCH: set the ghost overrides
  // (model/mode/agent_auto/system_prompt_id) from the last active AI chat in the
  // current scope. Called at EVERY ghost entry point (startGhostChat, loadSessions
  // none-branch, deleteSession last-session, openChatWithReference) so a fresh
  // ghost visibly carries the inherited values. Reads activeSessionId BEFORE it is
  // cleared so a "+" from an active chat inherits from the chat being left.
  initGhostFromScope: () => void;
  // ARCH: Composite action — serializes the entire "Chat with Reference" flow
  // into a single awaitable sequence. No second useEffect races with it
  // because the action owns the full order: set ref → load sessions →
  // add ref to context → open panel.
  openChatWithReference: (ref: Reference) => Promise<void>;
  createSession: (params: CreateSessionParams) => Promise<ChatSession | null>;
  // preloadedMessages: when the sessions list piggybacked this session's
  // messages, commit them directly and skip the loadMessages round-trip.
  setActiveSession: (sessionId: string | null, preloadedMessages?: ChatMessage[]) => void;
  updateSession: (sessionId: string, data: { title?: string; model?: string; system_prompt_id?: string | null; agent_auto?: boolean; reasoning_effort?: string | null; document_id?: string | null }) => Promise<void>;
  // WHY: answer the context-length banner for the ACTIVE chat:
  // PATCH context_nudge_level = k (the thresholds
  // crossed at the moment of the answer). Optimistic, rolled back with an error
  // toast on a failed PATCH. No-op in a ghost (no row).
  answerContextNudge: (level: number) => Promise<void>;
  deleteSession: (sessionId: string) => Promise<void>;

  // Actions — messages
  loadMessages: (sessionId: string) => Promise<void>;
  // The browser-WS-gap resync — a
  // project-WS reconnect reloads the ACTIVE session's messages when a harness
  // turn is open in this tab (the adoption path re-seats the window; frames
  // lost in the socket gap recover through the reload's replay).
  resyncOpenHarnessTurn: () => Promise<void>;
  sendMessage: (content: string, images?: string[], files?: ChatFile[]) => Promise<void>;
  editMessage: (messageId: string, content: string) => Promise<void>;
  forkAndResend: (messageId: string, content: string, images?: string[]) => Promise<void>;
  regenerate: (messageId: string) => Promise<void>;
  stopGeneration: () => void;

  // Actions — forks (see SYSTEM: chat-branch-sessions): a branch is its own
  // session; the switcher ("1/N ◄►") opens sessions instead of picking
  // in-tree siblings.
  /** Fetch + seat the active session's switcher projection (staleness-guarded). */
  loadForks: (sessionId: string) => Promise<void>;
  /** Open a branch: PATCH the thread root's active_branch_id (the chat list
   * previews the last-opened branch) + setActiveSession on it. `rootId`, when
   * the caller knows it (a chat search hit), wins over every lookup. */
  openBranch: (sessionId: string, rootId?: string) => void;
  /** Arm / consume the one-shot scroll target (see `pendingScroll`). */
  setPendingScroll: (sessionId: string, messageId: string, snippet?: string) => void;
  clearPendingScroll: () => void;
  // Rewind-to-message (agent chats): fork a branch after the message's
  // PARENT and open it — the new branch's transcript ends right before the
  // rewound message and the composer owns the next turn. The old branch
  // stays in history (the switcher offers it at that fork point). Refused
  // while streaming; a no-op on the first message (immutable).
  rewindTo: (messageId: string) => Promise<void>;

  // Actions — the child run view (child-view-slice.ts): open a cataloged
  // child's own run read-only over the parent chat, close it ("back"), and
  // reload it (the child's settle notice, a failed load's retry).
  openChildView: (childId: string, name: string) => void;
  closeChildView: () => void;
  refreshChildView: () => Promise<void>;

  // Actions — queue. ✕ on a queued message of the active chat; the chip
  // leaves with the splice frame (inbox-slice.ts).
  discardQueued: (messageId: string) => Promise<void>;

  // Actions — models
  loadModels: () => Promise<void>;
  setModelPickerOpen: (v: boolean) => void;
  loadMemoryPersonas: (projectId: string, key: string) => Promise<void>;

  // Actions — agent mode
  // (proposal apply actions were deleted with the proposal cluster —
  // confirmation is the mid-turn approval hold.)

  // Mid-turn approval: publish the user's verdict for a held mutating call
  // (allow once / allow for the session / reject with text).
  decideVerdict: (
    callId: string,
    action: 'allow_once' | 'allow_session' | 'reject',
    toolName: string,
    reason?: string,
  ) => Promise<VerdictOutcome>;
  // Set the active session's system prompt in place (PATCH system_prompt_id).
  // There is no ask↔agent boundary (one AI line), so this PATCHes only
  // system_prompt_id. The agent_auto toggle is a separate action
  // (setSessionUIMode); a named prompt (systemPromptId != null) implies no mode
  // switch.
  setSessionMode: (systemPromptId?: string | null) => Promise<void>;
  // Actions — utility
  reset: () => void;
}

/** How a verdict POST ended: `sent` — the driver resolved the hold, the turn
 * continues; `stale` — the hold was already gone (404/409), nothing continues;
 * `failed` — not delivered (toasted), the card stays answerable. */
export type VerdictOutcome = 'sent' | 'stale' | 'failed';

export type Set = (
  partial: Partial<ChatState> | ((s: ChatState) => Partial<ChatState>),
) => void;
export type Get = () => ChatState;
