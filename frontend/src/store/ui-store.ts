/** Zustand store for UI state — panels, theme, language, preferences persistence. */
// ARCH: All UI state persisted server-side in user_preferences table (SurrealDB).
// ARCH: composed from slices (ui-store/*-slice.ts) following the chat-store pattern — the
//       store file owns only persistence + the documents map; each feature area is a slice.
// ARCH: Per-project state: PATCH /api/preferences/{projectId} (debounced, only what changed — ui-store/prefs-sync.ts).
// ARCH: Global state (theme, panel widths): PUT /api/preferences/_global (immediate).
// ARCH: Right-panel state (tab, open/closed) + per-tab entity (chat session, selected reference)
//       and main-area entity (document or reference) live PER-DOCUMENT in `documents` map,
//       so each (user × document) keeps its own UI layout. See DocumentUIState below.
// WHY: per-project channels in prefs-sync.ts prevent cross-project contamination in buildUIBlob.
// WHY: documentPositions uses char offset, not pixel scroll — decorations change line heights.
// ARCH: Uses bridge pattern (registerAppBridge) instead of direct import to avoid circular dep with app-store.
// SYSTEM: ui-store — panel state, theme, language, preferences persistence

import { create } from 'zustand';
import { trackActions } from '../telemetry/last-activity';
import { Language, SearchDocMode, SearchMode, SearchHitTarget, SearchResult, SearchSnapshot } from '../types';
import { apiClient } from '../api/client';
import { registerEditorHostReset } from '../components/editor/editor-host';
import type { EditorPosition } from '../editor/position-cache';
import { clearPrefsChannels, confirmPrefs, flushPrefs, latestPrefs, queuePrefs } from './ui-store/prefs-sync';
import { createPublicShareSlice } from './ui-store/public-share-slice';
import { createSearchSlice } from './ui-store/search-slice';
import { createSidebarSlice } from './ui-store/sidebar-slice';
import type { ColorOverrides, ThemeName } from '../theme/color-tokens';
import type { SoundChoice } from '../utils/sound-presets';
import { createThemeSlice, type GlobalPrefs, type AdminSectionTab, type CabinetSectionTab } from './ui-store/theme-slice';
export type { AdminSectionTab, CabinetSectionTab };
import { createDocumentsSlice, DEFAULT_DOC_STATE, ORPHAN_KEY, repairStoredTab } from './ui-store/documents-slice';
import type { DocumentUIState, MainEntity, RefOpenMode, RememberedTab, RightTab, TabOverlay } from './ui-store/documents-slice';

export { DEFAULT_DOC_STATE, ORPHAN_KEY };
export type { RightTab, RememberedTab, MainEntity, DocumentUIState, RefOpenMode, TabOverlay };

/** The left tab: the doc tree, the table of contents, or chat mode (the chat list). */
export type SidebarTab = 'docs' | 'toc' | 'chats';
/** Chat mode's right-panel tabs — MODE state, independent of the per-document RightTab. */
export type ChatModeTab = 'doc' | 'settings';

export interface PersistedUIState {
  lastDocId?: string;
  lastDocPosition?: EditorPosition;
  collapsedDocIds?: string[];
  // Per-document UI slice — single source of truth for right-panel state
  // and main-area entity per (user × document).
  documents?: Record<string, DocumentUIState>;
  // Project-level active AI chat. ONE chat is
  // remembered active per (user × project) and survives document navigation.
  lastActiveChatSessionId?: string | null;
  // Last target chosen in the Access tab's "move to another project" section.
  lastMoveTargetProjectId?: string | null;
  searchQuery?: string;
  searchMode?: SearchMode;
  searchDocMode?: SearchDocMode;
  // The user's own agent-sound toggle for this project (never shared with members).
  soundEnabled?: boolean;
  chatDocPinned?: boolean;
}

// WHY: phones in both orientations and portrait tablets; landscape tablets keep desktop.
export const COMPACT_LAYOUT_QUERY = '(max-width: 767px), (orientation: portrait) and (max-width: 1100px), (max-height: 500px)';

// jsdom has no matchMedia — tests that need compact set the store field directly.
const compactMql: MediaQueryList | null =
  typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia(COMPACT_LAYOUT_QUERY) : null;

export const UI_DEFAULTS: PersistedUIState = {
  collapsedDocIds: [],
  documents: {},
  lastActiveChatSessionId: null,
  soundEnabled: false,
  chatDocPinned: false,
};

// In-flight loadProjectPrefs promises so callers (e.g. setCurrentDocument on F5)
// can await prefs hydration before reading per-doc slices.
// INVARIANT: also serves as a dedup gate — loadProjectPrefs returns early when an
// entry exists. Why: StrictMode double-mount / repeated setCurrentProject otherwise
// fire duplicate GET /api/preferences/{projectId} for a single open.
const _projectPrefsPromises = new Map<string, Promise<void>>();

interface AppContext {
  currentUser: { user_id: string } | null;
  currentProject: { project_id: string } | null;
  currentDocument: { document_id: string } | null;
}

let _appBridge: {
  getAppContext: () => AppContext;
  showToast: (msg: string, type: 'info' | 'error') => void;
} | null = null;

export function registerAppBridge(bridge: {
  getAppContext: () => AppContext;
  showToast: (msg: string, type: 'info' | 'error') => void;
}) {
  _appBridge = bridge;
}

function stripOrphan(docs: Record<string, DocumentUIState>): Record<string, DocumentUIState> {
  if (!(ORPHAN_KEY in docs)) return docs;
  const next = { ...docs };
  delete next[ORPHAN_KEY];
  return next;
}

function buildUIBlob(uiState: UIState, appCtx: AppContext): PersistedUIState | null {
  const userId = appCtx.currentUser?.user_id;
  const projectId = appCtx.currentProject?.project_id;
  if (!userId || !projectId) return null;

  const cacheKey = `${userId}:${projectId}`;
  const existing = latestPrefs(cacheKey);
  const docId = appCtx.currentDocument?.document_id;
  const currentPos = docId ? uiState.documentPositions[docId] : undefined;

  return {
    lastDocId: currentPos ? docId : existing.lastDocId,
    lastDocPosition: currentPos ?? existing.lastDocPosition,
    collapsedDocIds: uiState.collapsedDocIds,
    // Strip the ephemeral orphan slice from the persisted blob.
    documents: stripOrphan(uiState.documents),
    lastActiveChatSessionId: uiState.lastActiveChatSessionId,
    lastMoveTargetProjectId: uiState.lastMoveTargetProjectId,
    searchQuery: uiState.searchQuery,
    // ARCH: per-session context lives on chat_sessions in DB now (synced via immediate PATCH).
    // Intentionally dropped from the UI-prefs blob so the server-side row is the single
    // source of truth and stale prefs entries get overwritten.
    searchMode: uiState.searchMode,
    searchDocMode: uiState.searchDocMode,
    soundEnabled: uiState.soundEnabled,
    chatDocPinned: uiState.chatDocPinned,
  };
}

type DeviceLayout = Pick<UIState, 'sidebarTab' | 'sidebarOpen' | 'chatModeRightTab' | 'chatModeRightOpen'>;

const SIDEBAR_TABS: readonly SidebarTab[] = ['docs', 'toc', 'chats'];

function deviceLayoutKey(userId: string, projectId: string): string {
  return `lore.layout.${userId}.${projectId}`;
}

function defaultDeviceLayout(): DeviceLayout {
  // WHY: a browser with nothing stored opens a phone in chat mode and a desktop in document mode (operator ruling).
  const compact = compactMql?.matches ?? false;
  // WHY closed: entering chat mode shows the chat list and the chat only; the document panel is opened on demand (operator ruling).
  return { sidebarTab: compact ? 'chats' : 'docs', sidebarOpen: true, chatModeRightTab: 'doc', chatModeRightOpen: false };
}

// INVARIANT(persisted): the layout (mode tab, left panel, chat-mode right panel) is kept per browser in localStorage, never in the server prefs blob.
// Why: a phone wants chat mode and a desktop document mode in the same project; a server-synced mode followed the user to the wrong device.
function readDeviceLayout(userId: string, projectId: string): DeviceLayout {
  const fallback = defaultDeviceLayout();
  try {
    const raw = localStorage.getItem(deviceLayoutKey(userId, projectId));
    const stored = raw ? JSON.parse(raw) as Partial<DeviceLayout> : {};
    return {
      sidebarTab: SIDEBAR_TABS.includes(stored.sidebarTab as SidebarTab) ? stored.sidebarTab as SidebarTab : fallback.sidebarTab,
      sidebarOpen: typeof stored.sidebarOpen === 'boolean' ? stored.sidebarOpen : fallback.sidebarOpen,
      chatModeRightTab: stored.chatModeRightTab === 'doc' || stored.chatModeRightTab === 'settings' ? stored.chatModeRightTab : fallback.chatModeRightTab,
      chatModeRightOpen: typeof stored.chatModeRightOpen === 'boolean' ? stored.chatModeRightOpen : fallback.chatModeRightOpen,
    };
  } catch {
    return fallback;
  }
}

function saveDeviceLayout(uiState: UIState): void {
  const appCtx = _appBridge?.getAppContext();
  const userId = appCtx?.currentUser?.user_id;
  const projectId = appCtx?.currentProject?.project_id;
  if (!userId || !projectId) return;
  const layout: DeviceLayout = {
    sidebarTab: uiState.sidebarTab,
    sidebarOpen: uiState.sidebarOpen,
    chatModeRightTab: uiState.chatModeRightTab,
    chatModeRightOpen: uiState.chatModeRightOpen,
  };
  try {
    localStorage.setItem(deviceLayoutKey(userId, projectId), JSON.stringify(layout));
  } catch {
    // Storage blocked: the layout still applies for this visit, only the next visit falls back to the default.
  }
}

let _lastPrefToastAt = 0;

function triggerSaveUI(uiState: UIState) {
  if (!_appBridge) return;
  // INVARIANT: never persist while the current project's prefs are un-hydrated.
  // Why: resetForProjectSwitch wipes `documents`/`collapsedDocIds` to empty and sets
  // projectPrefsLoaded=false; a save firing in that window (setMainEntity on doc commit,
  // editor position, sidebar hotkey) snapshots the empty state, and the last-writer-wins
  // UPSERT clobbers the server row — then every later hydration legitimately loads the
  // emptied blob (cascade). Observed: right-panel tab reverts to 'refs', tree expands fully.
  // See plans/investigate-prefs-state-resets.md.
  // The same holds after a FAILED load: what is on screen is defaults, not the person's state.
  if (!uiState.projectPrefsLoaded || uiState.projectPrefsFailed) return;
  const appCtx = _appBridge.getAppContext();
  const userId = appCtx.currentUser?.user_id;
  const projectId = appCtx.currentProject?.project_id;
  if (!userId || !projectId) return;

  const blob = buildUIBlob(uiState, appCtx);
  if (!blob) return;

  queuePrefs(`${userId}:${projectId}`, projectId, blob, () => {
    const now = Date.now();
    if (!_lastPrefToastAt || now - _lastPrefToastAt > 30000) {
      _lastPrefToastAt = now;
      _appBridge?.showToast('Settings not saved', 'error');
    }
  });
}

// WHY: 200ms debounce isn't enough for fast cmd+shift+r — cancelled timer means last
// cursor position / panel tab is lost. keepalive guarantees delivery on unload.
export function flushUISync() {
  if (!_appBridge) return;
  // INVARIANT: same hydration gate as triggerSaveUI — an unload during the un-hydrated
  // window must not keepalive-PATCH an empty blob and clobber the server row. Why: see
  // triggerSaveUI above.
  const { projectPrefsLoaded, projectPrefsFailed } = useUIStore.getState();
  if (!projectPrefsLoaded || projectPrefsFailed) return;
  const appCtx = _appBridge.getAppContext();
  const userId = appCtx.currentUser?.user_id;
  const projectId = appCtx.currentProject?.project_id;
  if (!userId || !projectId) return;

  const blob = buildUIBlob(useUIStore.getState(), appCtx);
  if (!blob) return;

  flushPrefs(`${userId}:${projectId}`, projectId, blob);
}

// WHY: here and not only in the editor, whose handler records the cursor and flushes again: the
// editor mounts after the document loads, and a fold made before that would die with the page.
if (typeof window !== 'undefined') window.addEventListener('beforeunload', flushUISync);

function triggerSaveGlobalPrefs(state: UIState) {
  if (!_appBridge) return;
  // INVARIANT: public-share (anonymous /s/:token) MUST NOT reach /preferences/_global.
  // Why: that route is auth-gated (Depends(get_current_user)) and returns 401 for
  // anonymous visitors; handleResponse turns 401 into window.location.href='/' and
  // kicks the visitor off the share page on every theme/lang/resize interaction.
  // Theme/language/panelWidth/splitRatio still apply in-session via their setters
  // (they write store state before calling this function); only persistence is skipped.
  if (state.isPublicShare) return;
  const blob: GlobalPrefs = {
    theme: state.theme,
    panelWidths: state.panelWidths,
    language: state.language,
    splitRatio: state.splitRatio,
    showArchived: state.showArchived,
    adminSectionTab: state.adminSectionTab,
    cabinetSectionTab: state.cabinetSectionTab,
    sidebarPinned: state.sidebarPinned,
    chatsSidebarPinned: state.chatsSidebarPinned,
    colorOverrides: state.colorOverrides,
    soundPreset: state.soundPreset,
  };
  apiClient.put('/preferences/_global', { preferences: blob })
    .catch(() => _appBridge?.showToast('Settings not saved', 'error'));
}

export function clearLastSavedBlobs() {
  // Also cancels any pending debounced save — used by tests to prevent timer
  // leakage from one test polluting the next test's spy.
  clearPrefsChannels();
}
registerEditorHostReset('user', clearLastSavedBlobs);

export interface UIState {
  sidebarTab: SidebarTab;
  sidebarOpen: boolean;
  collapsedDocIds: string[];
  panelWidths: { left: number | null; right: number | null; chatsLeft: number | null };
  splitRatio: number;
  theme: 'light' | 'dark';
  language: Language;
  // Global "Show archived" reference-panel filter (global-persisted).
  showArchived: boolean;
  // Left panel docked (true) or auto-hiding on hover (global-persisted).
  sidebarPinned: boolean;
  // Chat-mode pin (global-persisted); null = inherit sidebarPinned.
  chatsSidebarPinned: boolean | null;
  // Admin panel's last-open section (global-persisted per user; see
  // theme-slice GlobalPrefs). The aside WIDTH is not a section field: it is
  // panelWidths.left — ONE width shared with the project sidebar (no jump in
  // either direction; see hooks/useSectionAsideWidth.ts).
  adminSectionTab: AdminSectionTab | null;
  cabinetSectionTab: CabinetSectionTab | null;
  globalPrefsLoaded: boolean;
  // WHY: false until the current project's prefs have hydrated. The right
  // panel renders a loading state (not content) while false. Why: DEFAULT_DOC_STATE
  // would otherwise mount the default tab's panel — a wasted load and a visible
  // flick to the real saved tab on hydration.
  projectPrefsLoaded: boolean;
  /** The last load failed: the screen shows defaults and nothing is saved until a retry succeeds. */
  projectPrefsFailed: boolean;
  /** The project whose stored prefs are in the store right now; null before and after a failure. */
  prefsProjectId: string | null;
  documents: Record<string, DocumentUIState>;
  // Ephemeral technical-tab overlay (see documents-slice INVARIANT + Why): the doc whose
  // right panel currently shows a technical tab, and which one. A technical tab is never a
  // stored documents[].rightPanelTab value — it lives only here, and buildUIBlob
  // (field-by-field) keeps it out of the persisted blob. Cleared on panel close, remembered-tab
  // select, doc switch (app-store setCurrentDocument) and project switch.
  tabOverlay: TabOverlay | null;
  searchQuery: string;
  searchResults: SearchResult[];
  searchMode: SearchMode;
  // The last document-search mode (never 'chats'): the Search tab opened from a
  // non-chat tab returns to it after a chats round. Written by setSearchMode.
  searchDocMode: SearchDocMode;
  // Transient (never in the blob): see SearchSnapshot.
  searchSnapshot: SearchSnapshot | null;
  // Transient (never in the blob): what the last search-hit click opens — the one doc
  // switch that keeps the Search tab (app-store carryTabOverlay consumes it).
  searchHitTarget: SearchHitTarget | null;
  documentPositions: Record<string, EditorPosition>;
  selectionEmpty: boolean;
  // Project-level active AI chat id.
  // Persisted in the project prefs blob; survives document navigation + reload.
  lastActiveChatSessionId: string | null;
  // Per-project memory of the move section's target project (persisted blob).
  lastMoveTargetProjectId: string | null;
  // Agent notification sound on/off for this project (project prefs blob, default off).
  soundEnabled: boolean;
  // WHY mode state, not per-document: in chat mode the right panel's document follows the
  // chat, so a per-document tab or sort would flip under the user on every navigation.
  chatModeRightTab: ChatModeTab;
  chatModeRightOpen: boolean;
  // Chat mode's right document stops following the agent's writes (a manual move pins it).
  chatDocPinned: boolean;
  // The chosen notification sound (global-persisted; see theme-slice GlobalPrefs).
  soundPreset: SoundChoice;
  // WHY: Transient one-shot seed for FindReplacePanel. Set on every Cmd+F
  // (carries the editor selection) and read once on panel mount to bridge the
  // fresh-open timing gap (the panel subscribes to open-find too late). NOT persisted.
  findSeedText: string;

  setSidebarTab: (tab: SidebarTab) => void;
  setChatModeRightTab: (tab: ChatModeTab) => void;
  setChatModeRightOpen: (open: boolean) => void;
  setChatDocPinned: (value: boolean) => void;
  setSidebarOpen: (open: boolean) => void;
  // Per-document right-panel actions
  setRightPanelTab: (docId: string | null, tab: RightTab | null) => void;
  setRightPanelOpen: (docId: string | null, open: boolean) => void;
  clearTabOverlay: () => void;
  setMainEntity: (docId: string, entity: MainEntity) => void;
  getActiveDocState: () => DocumentUIState;
  removeDocState: (docId: string) => void;
  removeDocStates: (docIds: string[]) => void;
  setDocumentPosition: (docId: string, pos: EditorPosition) => void;
  toggleDocExpanded: (docId: string) => void;
  // Reveal-in-tree: expand a set of ancestors at once (only expands, never collapses).
  expandDocs: (docIds: string[]) => void;
  setSelectionEmpty: (v: boolean) => void;
  setFindSeed: (text: string) => void;
  setLastActiveChatSession: (id: string | null) => void;
  getLastActiveChatSession: () => string | null;
  setLastMoveTargetProject: (id: string | null) => void;
  setSoundEnabled: (enabled: boolean) => void;
  setSoundPreset: (preset: SoundChoice) => void;
  setCurrentReferenceForDoc: (docId: string, refId: string | null) => void;
  getCurrentReferenceForDoc: (docId: string) => string | null;
  setSearchCache: (query: string, results: SearchResult[]) => void;
  setRefOpenMode: (docId: string, mode: RefOpenMode) => void;
  getRefOpenMode: (docId: string) => RefOpenMode;
  pinRightPanel: (docId: string, tab: RememberedTab) => void;
  setChatSortByProximity: (docId: string, value: boolean) => void;
  getChatSortByProximity: (docId: string | null | undefined) => boolean;
  setSplitRatio: (ratio: number) => void;
  setShowArchived: (showArchived: boolean) => void;
  setSidebarPinned: (pinned: boolean) => void;
  setChatsSidebarPinned: (pinned: boolean) => void;
  // Per-theme user color overrides (global-persisted; see theme-slice GlobalPrefs).
  colorOverrides: ColorOverrides;
  setColorOverride: (theme: ThemeName, token: string, value: string | null) => void;
  replaceColorOverrides: (overrides: ColorOverrides) => void;
  flushColorSave: () => void;
  setAdminSectionTab: (tab: AdminSectionTab) => void;
  setCabinetSectionTab: (tab: CabinetSectionTab) => void;
  setSearchMode: (mode: SearchMode) => void;
  setTheme: (theme: 'light' | 'dark') => void;
  setLanguage: (language: Language) => void;
  setPanelWidth: (side: 'left' | 'right' | 'chatsLeft', width: number) => void;
  loadGlobalPrefs: () => Promise<void>;
  saveUIStateNow: () => void;
  saveDeviceLayoutNow: () => void;
  saveGlobalPrefsNow: () => void;
  applyProjectPrefs: (serverPrefs: Partial<PersistedUIState>) => void;
  loadProjectPrefs: (userId: string, projectId: string) => void;
  awaitProjectPrefs: (projectId: string) => Promise<void>;
  resetForProjectSwitch: (isProjectSwitch: boolean) => void;
  // PUBLIC SHARE — true only while /s/:token is mounted. Why a store field (not a
  // page-local prop): gating hooks deep in Editor/Sidebar/ReferencesPanel/Header
  // need read access without prop-drilling. The public page sets it on mount,
  // clears on unmount. Pairs with `accessLevel='readonly'` (the access gate) and
  // the page-level `setPublicFileContext(token)` (the file-URL gate).
  // Viewport is compact (COMPACT_LAYOUT_QUERY). Transient, never persisted
  // (buildUIBlob is field-by-field): a phone session must not rewrite desktop layout.
  compactLayout: boolean;
  isPublicShare: boolean;
  setPublicShare: (v: boolean) => void;
  // Owning project's name on the anonymous surface — the public Header breadcrumb
  // root. Set after the public tree loads, cleared on unmount. Null off /s/:token.
  publicProjectName: string | null;
  setPublicProjectName: (name: string | null) => void;
  // WHY: a signed-in visitor whose document read was REFUSED (404) on a
  // /docs/<id> URL is served the anonymous published view for that id instead of
  // being bounced. Why: "шара должна быть доступна для всех" — a published link
  // opens for everyone, and holding a session for another project is not a reason
  // to see less than a logged-out visitor. Ids accumulate: the refused id plus
  // every id of the published tree it resolves to, so navigating inside a shared
  // subtree does not re-run the refused authed fetch.
  publicFallbackDocIds: Set<string>;
  markPublicFallback: (ids: string[]) => void;
}

const PREFS_LOAD_RETRIES = 2;

/** A dropped connection (fetch's TypeError) is retried; an answer from the server is final. */
async function fetchProjectPrefs(projectId: string): Promise<Partial<PersistedUIState>> {
  for (let attempt = 1; ; attempt++) {
    try {
      return await apiClient.get(`/preferences/${projectId}`) as Partial<PersistedUIState>;
    } catch (err) {
      if (!(err instanceof TypeError) || attempt > PREFS_LOAD_RETRIES) throw err;
      await new Promise(resolve => setTimeout(resolve, attempt * 1000));
    }
  }
}

function hydrateProjectPrefs(
  userId: string, projectId: string, set: (partial: Partial<UIState>) => void, get: () => UIState,
): void {
  // Dedup: an in-flight load for this project already covers the hydration.
  if (_projectPrefsPromises.has(projectId)) return;
  set({ projectPrefsLoaded: false, projectPrefsFailed: false, prefsProjectId: null });
  let failed = false;
  const promise = fetchProjectPrefs(projectId)
    .then((serverPrefs: Partial<PersistedUIState>) => {
      if (!_appBridge) return;
      const appCtx = _appBridge.getAppContext();
      // INVARIANT: discard only when a DIFFERENT project is already active. A still-null
      // currentProject is the cold-open race (DocumentPage starts this load before the
      // project fetch resolves) — its prefs are for THIS project and must apply.  Why: discard incoming prefs only if a DIFFERENT project is already active; a null currentProject is the cold-open race (DocumentPage started before the project fetch) — its prefs are for this project.
      // Why: gating on `!== projectId` dropped the prefs in that window, so the persisted
      // reference never restored on open.
      const cp = appCtx.currentProject?.project_id;
      if (cp && cp !== projectId) return;
      set(readDeviceLayout(userId, projectId));

      const shown = confirmPrefs(`${userId}:${projectId}`, serverPrefs ?? {});
      if (Object.keys(shown).length === 0) return;
      get().applyProjectPrefs(shown);
      // No deferred ref restore here: the URL-driven open (DocumentPage) awaits
      // awaitProjectPrefs and commits the reference atomically with the document.
    })
    .catch(() => {
      failed = true;
      _appBridge?.showToast('Failed to load settings', 'error');
    })
    .finally(() => {
      if (_projectPrefsPromises.get(projectId) === promise) {
        _projectPrefsPromises.delete(projectId);
      }
      // Flip the hydration flag unless a DIFFERENT project is already active — a
      // late-resolving stale load must not un-gate a newer project's panel, but a
      // still-null project (cold open) is this project's load and must un-gate.
      const cp = _appBridge?.getAppContext().currentProject?.project_id;
      if (!cp || cp === projectId) {
        set({ projectPrefsLoaded: true, projectPrefsFailed: failed, prefsProjectId: failed ? null : projectId });
      }
    });
  _projectPrefsPromises.set(projectId, promise);
}

export const useUIStore = create<UIState>((set, get) => ({
  ...createSidebarSlice(set, get),
  ...createThemeSlice(set, get),
  projectPrefsLoaded: false,
  projectPrefsFailed: false,
  prefsProjectId: null,
  ...createDocumentsSlice(set, get),
  ...createSearchSlice(set, get),
  documentPositions: {},
  selectionEmpty: true,
  lastActiveChatSessionId: null,
  lastMoveTargetProjectId: null,
  soundEnabled: false,
  chatModeRightTab: 'doc',
  chatModeRightOpen: false,
  chatDocPinned: false,
  findSeedText: '',
  compactLayout: compactMql?.matches ?? false,
  ...createPublicShareSlice(set),

  getActiveDocState: () => {
    const docId = _appBridge?.getAppContext().currentDocument?.document_id ?? ORPHAN_KEY;
    return get().documents[docId] ?? DEFAULT_DOC_STATE;
  },
  setDocumentPosition: (docId, pos) => {
    set(prev => ({
      documentPositions: { ...prev.documentPositions, [docId]: pos }
    }));
    triggerSaveUI(get());
  },
  setSelectionEmpty: (v) => set({ selectionEmpty: v }),
  setFindSeed: (text) => set({ findSeedText: text }),
  setLastActiveChatSession: (id) => {
    set({ lastActiveChatSessionId: id });
    triggerSaveUI(get());
  },
  getLastActiveChatSession: () => get().lastActiveChatSessionId ?? null,
  setLastMoveTargetProject: (id) => {
    set({ lastMoveTargetProjectId: id });
    triggerSaveUI(get());
  },
  setSoundEnabled: (enabled) => {
    set({ soundEnabled: enabled });
    triggerSaveUI(get());
  },
  setChatModeRightTab: (tab) => {
    set({ chatModeRightTab: tab });
    saveDeviceLayout(get());
  },
  setChatModeRightOpen: (open) => {
    set({ chatModeRightOpen: open });
    saveDeviceLayout(get());
  },
  saveDeviceLayoutNow: () => {
    saveDeviceLayout(get());
  },
  setChatDocPinned: (value) => {
    set({ chatDocPinned: value });
    triggerSaveUI(get());
  },

  saveUIStateNow: () => {
    triggerSaveUI(get());
  },
  saveGlobalPrefsNow: () => {
    triggerSaveGlobalPrefs(get());
  },
  applyProjectPrefs: (serverPrefs) => {
    const merged = { ...UI_DEFAULTS, ...serverPrefs };
    // WHY: hydrate-time repair of legacy rows (repairStoredTab): 'info' (tab removed),
    // 'search' (the first ephemeral tab) and the technical tabs were once stored as the
    // remembered tab — only chat/refs/notes may be stored now (documents-slice INVARIANT).
    if (merged.documents) {
      for (const docId of Object.keys(merged.documents)) {
        const ds = merged.documents[docId];
        ds.rightPanelTab = repairStoredTab(ds.rightPanelTab);
      }
    }
    const serverDocPositions: Record<string, EditorPosition> = {};
    if (merged.lastDocPosition && merged.lastDocId) {
      serverDocPositions[merged.lastDocId] = merged.lastDocPosition;
    }
    set({
      collapsedDocIds: merged.collapsedDocIds ?? [],
      documents: merged.documents ?? {},
      lastActiveChatSessionId: merged.lastActiveChatSessionId ?? null,
      lastMoveTargetProjectId: merged.lastMoveTargetProjectId ?? null,
      searchQuery: merged.searchQuery ?? '',
      searchMode: (merged.searchMode as SearchMode) ?? 'fulltext',
      searchDocMode: (merged.searchDocMode as SearchDocMode) ?? 'fulltext',
      soundEnabled: merged.soundEnabled ?? false,
      chatDocPinned: merged.chatDocPinned ?? false,
      documentPositions: serverDocPositions,
    });
  },
  loadProjectPrefs: (userId, projectId) => hydrateProjectPrefs(userId, projectId, set, get),
  awaitProjectPrefs: (projectId) => {
    return _projectPrefsPromises.get(projectId) ?? Promise.resolve();
  },
  resetForProjectSwitch: (isProjectSwitch) => {
    set({
      projectPrefsLoaded: false,
      projectPrefsFailed: false,
      prefsProjectId: null,
      ...(isProjectSwitch ? {
        sidebarTab: defaultDeviceLayout().sidebarTab,
        sidebarOpen: defaultDeviceLayout().sidebarOpen,
        collapsedDocIds: UI_DEFAULTS.collapsedDocIds ?? [],
      } : {}),
      documents: {},
      tabOverlay: null,
      // Drop the prior project's active chat so a stale id does not resolve
      // against the new project's list during the prefs-hydration window.
      lastActiveChatSessionId: null,
      lastMoveTargetProjectId: null,
      soundEnabled: false,
      chatModeRightTab: 'doc' as const,
      chatModeRightOpen: false,
      chatDocPinned: false,
      searchQuery: '',
      searchResults: [],
      searchMode: 'fulltext' as const,
      searchDocMode: 'fulltext' as const,
      searchSnapshot: null,
      searchHitTarget: null,
      documentPositions: {},
    });
  },
}));
trackActions('ui', useUIStore);

compactMql?.addEventListener('change', e => useUIStore.setState({ compactLayout: e.matches }));

/**
 * React hook returning the UI slice for an explicit document id.
 * For unknown / null docId returns the frozen DEFAULT_DOC_STATE — its stable
 * reference keeps Zustand's Object.is selector check from looping.
 * Orphan (no-active-doc) state lives at documents[ORPHAN_KEY].
 */
export function useDocState(docId: string | null | undefined): DocumentUIState {
  return useUIStore(s => s.documents[docId ?? ORPHAN_KEY] ?? DEFAULT_DOC_STATE);
}

/** Chat mode is on: the chats left tab of the authed project page. On a phone the chat list is
 * the drawer and the document the full-screen right panel, the same as docs mode's panes. */
export const selectChatMode = (s: UIState): boolean =>
  s.sidebarTab === 'chats' && !s.isPublicShare;
