/** Misc slice — pending images, models, reset. */
import { apiClient } from '../../api/client';
import { useAppStore } from '../app-store';
import { t } from '../../i18n';
import type { ChatState, Set, Get } from './types';
import { clearChatCaches } from './reset-registry';
import { sendTelemetry } from '../../telemetry/telemetry';
import { createPendingImagesSlice } from './pending-images';

// Floor cap when neither the /models context_windows map nor the session's
// persisted cap is available (gateway omitted context_length, cold models load,
// or a model with no known window). The client's OWN constant (the turn's cap
// is the driver's own resolution); it mirrors the composition's
// defaultContextWindow (128000) rather than any backend constant.
export const CHAT_CONTEXT_WINDOW_FALLBACK = 128000;

/**
 * Resolve the gauge cap for a session's model: the /models `context_windows` map
 * entry for this model when present (LIVE — updates on a model switch, sourced
 * from the gateway's real `context_length`), else CHAT_CONTEXT_WINDOW_FALLBACK.
 */
export function effectiveCap(
  contextWindows: Record<string, number>,
  model: string | undefined,
): number {
  if (model && contextWindows[model]) return contextWindows[model];
  return CHAT_CONTEXT_WINDOW_FALLBACK;
}

/**
 * Append `text` to the composer draft — the ONE restore rule for text that
 * must not be lost (a send that cleared the composer and then failed).
 *
 * INVARIANT(data-loss): append, never overwrite. Why: the incoming text was
 * written BEFORE whatever the user may have typed since (a failed send's
 * text versus typing that followed it) —
 * overwriting would discard the newer text; a blank draft takes the text
 * bare.
 */
export function appendDraft(get: Get, text: string): void {
  const draft = get().draft;
  get().setDraft(draft ? `${draft}\n\n${text}` : text);
}

// Token of the latest memory-personas read: only its response is applied, so an
// older response landing late (or after reset) never overwrites a newer set.
let memoryPersonasToken = 0;

type MiscSlice = Pick<
  ChatState,
  | 'addPendingImage'
  | 'removePendingImage'
  | 'clearPendingImages'
  | 'setDraft'
  | 'loadModels'
  | 'setModelPickerOpen'
  | 'loadMemoryPersonas'
  | 'reset'
>;

export function createMiscSlice(set: Set, get: Get): MiscSlice {
  return {
    ...createPendingImagesSlice(set),
    // Composer draft (shared, session-agnostic — see ChatState.draft). Held in the
    // store so the text survives ChatPanel unmount on right-panel tab switches.
    setDraft(v: string) {
      set({ draft: v });
    },

    async loadModels() {
      if (get().modelsLoaded) return;
      try {
        const data = await apiClient.get('/chat/models');
        // L1: the shared attachment budget now lives
        // in app-store (single source for AI-chat + note-chat). loadModels stays in
        // chat-store (it also loads models/defaultModel/agent flags).
        useAppStore.getState().setMaxAttachmentMb(
          Number(data.max_attachment_mb) > 0 ? Number(data.max_attachment_mb) : 5,
        );
        useAppStore.getState().setModelImageMaxPixels(data.model_image_max_pixels ?? null);
        set({
          models: data.models ?? [],
          // ARCH: vision set projected server-side off the gateway metadata;
          // [] on miss.
          visionModels: data.vision_models ?? [],
          toolModels: data.tool_models ?? [],
          structuredOutputModels: data.structured_output_models ?? [],
          // Per-model real context window (gateway context_length). The gauge's
          // primary cap source; {} on miss → fallback.
          contextWindows: data.context_windows ?? {},
          // The context-length nudge dial — the
          // banner's thresholds are computed client-side from it. Absent on an
          // older backend → null → no banner.
          contextNudge: data.context_nudge ?? null,
          // Per-model reasoning capability —
          // the effort dropdown's single source. {} on miss (gateway without
          // /capabilities) → no dropdown, no banner.
          reasoning: data.reasoning ?? {},
          defaultModel: data.default_model ?? '',
          // Agent availability flag + reason sourced from the
          // backend's cached probe of the agent line.
          agentAvailable: !!data.agent_available,
          agentUnavailableReason: data.agent_unavailable_reason ?? null,
          modelsLoaded: true,
        });
      } catch {
        useAppStore.getState().showToast(t('failedToLoadModels'), 'error');
      }
    },

    setModelPickerOpen(v: boolean) {
      set({ modelPickerOpen: v });
    },

    /**
     * Ids of the project's personas for which conversation memory is ON for the
     * current user (GET /chat/memory-personas) — `''` for Default.
     * WHY re-read on every call: the answer depends on the admin and profile layers
     * and on persona bodies edited elsewhere, none of which this client hears about —
     * callers read when the person is about to look (mount, picker open).
     * A failed read toasts and leaves the set empty — the marks are absent, not stale.
     */
    async loadMemoryPersonas(projectId: string) {
      const token = ++memoryPersonasToken;
      // WHY clear on a project switch: no Brain mark is carried across projects.
      if (get().memoryPersonasProject !== projectId) {
        set({ memoryPersonaIds: new Set(), memoryPersonasProject: projectId });
      }
      try {
        const res: { persona_ids: string[] } = await apiClient.get(
          `/chat/memory-personas?project_id=${encodeURIComponent(projectId)}`,
        );
        if (token === memoryPersonasToken) set({ memoryPersonaIds: new Set(res.persona_ids) });
      } catch {
        if (token !== memoryPersonasToken) return;
        set({ memoryPersonaIds: new Set() });
        useAppStore.getState().showToast(t('chatMemoryPersonasFailed'), 'error');
      }
    },

    reset() {
      // WHY: a reset drops every listed chat while the panel's scope tracker stays
      // "loaded" (only logout clears it), so a stray caller shows an empty history
      // until F5 — the stack names that caller in the server log.
      sendTelemetry({
        category: 'client', kind: 'chat-reset',
        detail: { sessions: get().sessions.length, stack: (new Error().stack ?? '').slice(0, 1500) },
      });
      memoryPersonasToken++;
      const controller = get().streaming?.controller ?? null;
      if (controller) controller.abort();
      // Clear every self-registered module-level cache (children-map + active-
      // path memo, in-flight session patches/loads, pending context PATCH timers).
      // Each cache owner registers its own clear() at module
      // load (see reset-registry.ts) — adding a future cache needs no edit here.
      clearChatCaches();
      set({
        sessions: [],
        activeSessionId: null,
        documentId: null,
        messages: [],
        messagesLoading: false,
        messagesError: false,
        chatScopeLoading: false,
        forks: [],
        pendingScroll: null,
        streaming: null,
        // The assembler's published timeline — the registry handler above
        // cleared the engine/feed state itself (conversation-feed.ts).
        conversation: [],
        turnRows: {},
        sessionRows: {},
        turnStartSeq: null,
        todos: null,
        subagentCatalog: [],
        // The child run view too — the registry handler dropped its feed.
        childView: null,
        pendingImages: [],
        pendingImageMeta: {},
        pendingFiles: [],
        // Shared composer draft — logout hygiene: the prior user's draft must
        // never render after a same-tab re-login.
        draft: '',
        // The active chat's queue view — the queue itself lives in dsh.
        inboxQueue: [],
        dshRunning: false,
        // Per-session working set — logout hygiene, same as the queue above.
        runningSessions: new Set(),
        liveSend: null,
        ghostAgentAuto: false,
        ghostUnindexed: false,
        ghostSystemPromptId: null,
        ghostModel: '',
        ghostReasoningEffort: null,
        memoryPersonaIds: new Set(),
        memoryPersonasProject: null,
      });
    },
  };
}
