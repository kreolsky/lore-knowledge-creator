/** Zustand store for AI Chat — sessions, message tree, streaming state. */
// ARCH: Separate store from app-store — chat has complex tree state (parent_id, siblings, forks)
// fully isolated from collab/editor. Only link: rightPanelTab === 'chat' in app-store.
// ARCH: Chat persistence goes through ui-store's PersistedUIState → server.
// chat-store reads/writes the project-level active chat via ui-store
// setLastActiveChatSession / getLastActiveChatSession.
// SYSTEM: chat-store — isolated Zustand store for AI chat (sessions, message tree, streaming)

import type { AttachSurface } from '../chat/attach-image';
import { create } from 'zustand';
import { trackActions } from '../telemetry/last-activity';
import type { ChatState } from './chat-store/types';
import { INITIAL_CHAT_STATE } from './chat-store/initial-state';
import { createSessionsSlice } from './chat-store/sessions-slice';
import { createMessagesSlice } from './chat-store/messages-slice';
import { createBranchesSlice } from './chat-store/branches-slice';
import { createInboxSlice, resetInbox } from './chat-store/inbox-slice';
import { createAgentSlice } from './chat-store/agent-slice';
import { createMiscSlice } from './chat-store/misc-slice';
import { createFilesSlice } from './chat-store/files-slice';
import { createChildViewSlice } from './chat-store/child-view-slice';
import { registerLogoutHandler } from './logout-handlers';
import { publishTimelineReset } from './chat-store/conversation-feed';

export { selectBranchPath } from './chat-store/tree';

export const useChatStore = create<ChatState>((set, get) => ({
  ...INITIAL_CHAT_STATE,
  ...createSessionsSlice(set, get),
  ...createMessagesSlice(set, get),
  ...createBranchesSlice(set, get),
  ...createInboxSlice(set, get),
  ...createAgentSlice(set, get),
  ...createMiscSlice(set, get),
  ...createFilesSlice(set, get),
  ...createChildViewSlice(set, get),
}));
trackActions('chat', useChatStore);

// Reset the whole chat store on soft logout so the prior user's
// sessions/messages/activeSessionId can't render after a same-tab re-login. The SWR
// cache clear (sessions-slice) only drops the cache — it does NOT touch the store
// fields that the UI actually renders, which survive logout (module-level Zustand
// state). reset() also aborts any in-flight stream + clears inflight/tree caches.
// Registered here (not in a slice) because it needs the assembled useChatStore.
registerLogoutHandler(() => useChatStore.getState().reset());

// INVARIANT(corruption): timeline ownership — the published timeline belongs
// to the ACTIVE session (SYSTEM: dsh-conversation) and any activeSessionId
// transition republishes it EMPTY. Why: MessageList owns every node above
// turnStartSeq to the streaming message, so a stale publication plus a fresh
// -Infinity boundary (beginTurn on the new chat's first send) paints the
// PREVIOUS chat's timeline inside the new chat — stale content posing as
// current. ONE watcher covers every session-change site — ghost exits,
// delete, materialization, setActiveSession, the resolver branches — and
// every future one; per-site wiring is what rotted. Clears the STORE half only (publishTimelineReset):
// the module engine is left alone — exiting mid-stream must not drop the old
// chat's engine, whose still-arriving frames keep appending to it; the
// engine switches lazily at the next ensureEngine, exactly as before.
// Ordering contract: a site that republishes a window on the SAME transition
// (the piggyback restore in load-actions.ts) must activate FIRST and publish
// SECOND — both synchronous in one tick, so no render lands between them
// (pinned by stale-timeline-clear.test.ts).
useChatStore.subscribe((state, prevState) => {
  if (state.activeSessionId === prevState.activeSessionId) return;
  publishTimelineReset(patch => useChatStore.setState(patch));
  // The queue and status are the active chat's too — the same transition
  // drops them (the INVARIANT in inbox-slice.ts); the load that follows
  // seeds the new chat's own. Same ordering contract as the timeline: the
  // piggyback activates first, seeds second.
  resetInbox(patch => useChatStore.setState(patch));
  // The child run view belongs to the chat it was opened from: leaving that
  // chat closes it — its plates are no longer the ones on screen, and "back"
  // must never land on a chat the reader did not leave.
  if (state.childView) useChatStore.getState().closeChildView();
});

export const chatAttachSurface: AttachSurface = {
  getPending: () => useChatStore.getState().pendingImages,
  add: (dataUrl, meta) => useChatStore.getState().addPendingImage(dataUrl, meta),
  // WHY the floor: a sign-out resets the counter while a press is still in flight; its
  // late -1 must not hold the next user's count below zero.
  pressing: delta => useChatStore.setState(s => ({ pressingImages: Math.max(0, s.pressingImages + delta) })),
};
