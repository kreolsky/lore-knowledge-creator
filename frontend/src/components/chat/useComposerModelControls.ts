/** The AI composer's per-chat configuration: model, reasoning effort, persona (and its memory mark), hide-from-recall and auto-apply — the session row's values in a materialized chat, the client-side ghost overrides before the first send. Chat-store slices: models, visionModels, contextWindows, reasoning, defaultModel, modelPickerOpen, agentAvailable, sessions, updateSession, setSessionMode, setSessionUIMode, ghost overrides, setChatUnindexed. App-store: currentProject, documents, accessLevel. */

import { useCallback, useMemo, type RefObject } from 'react';
import { useChatStore } from '../../store/chat-store';
import type { ChatUIMode } from '../../types';
import { deriveUIMode } from '../../types';
import { useAppStore } from '../../store/app-store';
import { useSystemPrompts, personaTitle } from './chat-input-hooks';
import { useMemoryPersonas } from './useMemoryPersonas';

export type ComposerModelControls = ReturnType<typeof useComposerModelControls>;

export function useComposerModelControls(textareaRef: RefObject<HTMLTextAreaElement | null>) {
  const models = useChatStore(s => s.models);
  // WHY: vision-capable model ids (backend-derived) drive the EyeOff badge (shown on models NOT in this set).
  const visionModels = useChatStore(s => s.visionModels);
  const contextWindows = useChatStore(s => s.contextWindows);
  // WHY: per-model reasoning capability (backend-projected from the gateway's
  // /v1/capabilities) drives the effort dropdown. {} → no dropdown (feature
  // absence, not degradation).
  const reasoning = useChatStore(s => s.reasoning);
  const defaultModel = useChatStore(s => s.defaultModel);
  const modelPickerOpen = useChatStore(s => s.modelPickerOpen);
  const setModelPickerOpen = useChatStore(s => s.setModelPickerOpen);
  // Proactively gate the Agent option on agent-service availability.
  const agentAvailable = useChatStore(s => s.agentAvailable);
  const agentUnavailableReason = useChatStore(s => s.agentUnavailableReason);
  const activeSessionId = useChatStore(s => s.activeSessionId);
  const activeSession = useChatStore(s => s.sessions.find(ss => ss.session_id === s.activeSessionId));
  const updateSession = useChatStore(s => s.updateSession);
  const setSessionMode = useChatStore(s => s.setSessionMode);
  const setSessionUIMode = useChatStore(s => s.setSessionUIMode);
  // Ghost overrides: pre-send config held client-side.
  const ghostAgentAuto = useChatStore(s => s.ghostAgentAuto);
  const ghostUnindexed = useChatStore(s => s.ghostUnindexed);
  const setChatUnindexed = useChatStore(s => s.setChatUnindexed);
  const ghostSystemPromptId = useChatStore(s => s.ghostSystemPromptId);
  const ghostModel = useChatStore(s => s.ghostModel);
  const ghostReasoningEffort = useChatStore(s => s.ghostReasoningEffort);
  const setGhostSystemPrompt = useChatStore(s => s.setGhostSystemPrompt);
  const projectId = useAppStore(s => s.currentProject?.project_id);
  const accessLevel = useAppStore(s => s.accessLevel);
  const documents = useAppStore(s => s.documents);

  // Red = the persona asked for memory but its settings turned it off (the
  // tooltip says why).
  const memoryError = activeSession?.memory?.error;
  const unindexed = activeSession ? !!activeSession.unindexed : ghostUnindexed;
  const activeSystemPromptId = activeSession?.system_prompt_id ?? null;
  const effectiveSystemPromptId = activeSession ? activeSystemPromptId : ghostSystemPromptId;
  // see ARCH in chat-input-hooks.ts useSystemPrompts
  const { systemPrompts } = useSystemPrompts(documents);
  const activeSystemPromptTitle = personaTitle(documents, effectiveSystemPromptId);
  const { ids: memoryPersonas, refresh: refreshMemoryPersonas } = useMemoryPersonas(projectId);
  // The trigger shows Brain for a memory-ON persona, ScrollText otherwise — only the icon differs.
  // Default (no persona) is the id '' — memory can be on for it through the admin/profile layers.
  const memoryOn = memoryPersonas.has(effectiveSystemPromptId ?? '');

  const canAgent = accessLevel === 'full' && agentAvailable;
  // WHY (agent_auto persistence): the dropdown state is DERIVED from
  // the persisted agent_auto column via deriveUIMode, so it survives reload.
  // With one AI line, deriveUIMode reads only agent_auto (no mode).
  // Ghost (no session): derive from the client-side
  // ghostAgentAuto override so the dropdown reflects the pre-send choice.
  const uiMode: ChatUIMode = useMemo(() => {
    if (activeSession) return deriveUIMode(activeSession);
    return deriveUIMode({ agent_auto: ghostAgentAuto });
  }, [activeSession, ghostAgentAuto]);

  // WHY: ghost model is client-side.
  // The model dropdown is editable in a ghost — handleModelSelect writes
  // ghostModel — and visibly reflects the inherited model so what the user sees
  // is what createSession POSTs (no silent backend drift).
  const displayModel = activeSession?.model || ghostModel || defaultModel || models[0] || '';

  // WHY: the reasoning-effort dropdown's model is the SAME model the composer
  // displays (displayModel), so the advertised levels always match what a send
  // would use. Renders only for a model advertising levels; absent entry,
  // supported=false, or an empty list all hide the control (no
  // Off, no switch — Default + advertised levels verbatim).
  const reasoningLevels = reasoning[displayModel]?.supported
    ? reasoning[displayModel].effort_levels
    : [];
  // The effective effort mirrors displayModel: the SESSION row's pinned value
  // in a materialized chat, the ghost override pre-send. null = Default (no
  // reasoning_effort on the wire, the provider's default applies — never sent
  // explicitly).
  const displayReasoningEffort = activeSession
    ? activeSession.reasoning_effort ?? null
    : ghostReasoningEffort;

  const handleModelSelect = useCallback((model: string) => {
    if (activeSessionId) {
      // ARCH: model change RESETS the effort —
      // {model, reasoning_effort: null} in ONE PATCH. Why: a stale level under
      // a non-reasoning model would pass the router untouched and die upstream;
      // null is always legal (the backend guard rejects only non-null values).
      updateSession(activeSessionId, { model, reasoning_effort: null });
    } else {
      // Ghost: hold the choice client-side so it survives to materialization;
      // the ghost effort clears with the model for the same reason.
      useChatStore.setState({ ghostModel: model, ghostReasoningEffort: null });
    }
    textareaRef.current?.focus();
  }, [activeSessionId, updateSession, textareaRef]);

  // WHY: reasoning-effort select handler — mirrors handleModelSelect. In place
  // (PATCH reasoning_effort) for a materialized session; client-side
  // (ghostReasoningEffort) in a ghost, applied at materialization. The empty
  // string is the Default option → null on the wire.
  const handleReasoningSelect = useCallback((effort: string) => {
    const value = effort === '' ? null : effort;
    if (activeSessionId) {
      updateSession(activeSessionId, { reasoning_effort: value });
    } else {
      useChatStore.setState({ ghostReasoningEffort: value });
    }
    textareaRef.current?.focus();
  }, [activeSessionId, updateSession, textareaRef]);

  // WHY: "auto-apply changes" checkbox — the surviving agent_auto selector.
  // Checked = every mutating tool applies without asking (agent_auto); unchecked
  // = the agent confirms each mutating tool first (the safe default). Gated on
  // full project access in the store AND here (the checkbox is disabled for
  // non-full users).
  const autoApply = uiMode === 'agent_auto';
  const handleAutoApplyToggle = useCallback((checked: boolean) => {
    setSessionUIMode(checked ? 'agent_auto' : 'agent_confirm');
    textareaRef.current?.focus();
  }, [setSessionUIMode, textareaRef]);

  // WHY: system-prompt select handler. A named system prompt is framing applied
  // in place (setSessionMode PATCHes system_prompt_id). "Default" (empty) clears it.
  // There is no mode boundary to cross — every AI chat is an agent chat.
  // In a ghost (no session) the choice is held client-side
  // (ghostSystemPromptId) and applied at materialization.
  const handlePromptSelect = useCallback((promptId: string) => {
    if (!activeSessionId) {
      setGhostSystemPrompt(promptId === '' ? null : promptId);
    } else {
      setSessionMode(promptId === '' ? null : promptId);
    }
    textareaRef.current?.focus();
  }, [activeSessionId, setSessionMode, setGhostSystemPrompt, textareaRef]);

  return {
    models, visionModels, contextWindows, modelPickerOpen, setModelPickerOpen,
    agentAvailable, agentUnavailableReason, accessLevel, canAgent,
    activeSessionId, activeSession, effectiveSystemPromptId,
    memoryError, unindexed, setChatUnindexed, systemPrompts, activeSystemPromptTitle,
    memoryPersonas, refreshMemoryPersonas, memoryOn,
    displayModel, reasoningLevels, displayReasoningEffort, autoApply,
    handleModelSelect, handleReasoningSelect, handleAutoApplyToggle, handlePromptSelect,
  };
}
