/** The chat store's initial data: what it is created with and what `reset()` returns it to. */
import type { ChatState } from './types';

// INVARIANT(security): every data field of ChatState is declared here and nowhere else, and
// reset() returns ALL of them, the model list included.
// Why: the tab survives a sign-out; a field missing from the reset shows the next user the
// previous one's chats, draft or models (model access is per user).
export const INITIAL_CHAT_STATE = {
  sessions: [],
  activeSessionId: null,
  documentId: null,

  messages: [],
  messagesLoading: false,
  messagesError: false,
  chatScopeLoading: false,
  // The ACTIVE session's switcher projection (branches-slice); cleared on
  // every session switch and reset.
  forks: [],
  pendingScroll: null,

  streaming: null,
  // The dsh assembler's published timeline (SYSTEM: dsh-conversation) — see
  // ChatState.conversation. Empty until a session's window is fed.
  conversation: [],
  turnRows: {},
  sessionRows: {},
  turnStartSeq: null,
  todos: null,
  // The subagent catalog fold ([] — the chat ran no child yet) and the child
  // run view (null — the parent chat is shown); see ChatState.
  subagentCatalog: [],
  childView: null,

  models: [],
  visionModels: [],
  toolModels: [],
  structuredOutputModels: [],
  // Per-model real context window (gateway context_length); populated by loadModels.
  // {} until /models resolves (effectiveCap falls back).
  contextWindows: {},
  // The instance's context-length nudge dial (GET /chat/models `context_nudge`);
  // null until /models resolves → no banner.
  contextNudge: null,
  // Per-model reasoning capability (plan reasoning-effort-selector); {} until
  // /models resolves → no effort dropdown.
  reasoning: {},
  modelsLoaded: false,
  defaultModel: '',
  // maxAttachmentMb lives in app-store now (single-source, L1).
  // WHY default false: pessimistic until loadModels confirms the agent service is up
  // — keeps the Agent option disabled until a positive signal arrives.
  agentAvailable: false,
  agentUnavailableReason: null,

  pendingInputFocus: false,
  modelPickerOpen: false,
  memoryPersonaIds: new Set(),
  memoryPersonasProject: null,
  pendingImages: [],
  pendingImageMeta: {},
  pressingImages: 0,
  pendingFiles: [],
  // SYSTEM: chat-draft — composer text held in-store (survives tab-switch unmount).
  draft: '',

  // The active chat's dsh inbox + status (inbox-slice).
  inboxQueue: [],
  queueStripHeight: 0,
  dshRunning: false,
  // Per-session working set (the chat list's running mark) — inbox-slice.ts.
  runningSessions: new Set<string>(),
  liveSend: null,

  // Ghost overrides: defaults match createSession's no-opts path.
  // There is no ghost mode: every AI chat is an agent chat.
  ghostAgentAuto: false,
  ghostUnindexed: false,
  ghostSystemPromptId: null,
  ghostModel: '',
  ghostReasoningEffort: null,
} satisfies Partial<ChatState>;
