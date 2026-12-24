/** The AI-only slots ChatInput forwards to the shared ChatComposer: the top row (attach, persona, hide, continue, token gauge), the warnings strip (attachment budget, agent unavailable, context-length nudge) and the left control row (model, reasoning effort, auto-apply). Prop-fed from useComposerModelControls / useComposerAttach; the nudge reads chat-store contextNudge, answerContextNudge, startGhostChat. */

import { useCallback, useMemo } from 'react';
import { Brain, Eye, EyeOff, MessageSquareShare, ScrollText } from 'lucide-react';
import { Dropdown, FieldCheckbox, IconButton } from '../ui';
import { ContextNudgeBanner } from './ContextNudgeBanner';
import { TokenUsageGauge } from './TokenUsageGauge';
import { AttachButton } from './shared/AttachButton';
import { useChatStore } from '../../store/chat-store';
import { useUIStore } from '../../store/ui-store';
import { useTranslation } from '../../i18n';
import { contextNudgeCrossed, contextNudgeThresholds } from '../../utils/context-nudge';
import { effectiveCap, appendDraft } from '../../store/chat-store/misc-slice';
import type { ComposerModelControls } from './useComposerModelControls';
import type { ComposerAttach } from './useComposerAttach';

type Translate = ReturnType<typeof useTranslation>['t'];
type Session = ComposerModelControls['activeSession'];

interface SlotProps {
  m: ComposerModelControls;
  isStreaming: boolean;
}

// "Continue in a new chat": open a fresh ghost,
// then prefill its composer with a request naming THIS chat by title +
// chat_id, so the agent reads it via read_my_chat without searching. WHY a
// read and not a dsh compaction: read_my_chat serves the dialogue text alone
// (tool runs never reach a message row's content), so the new chat starts
// light, at the price of one ordinary turn and no extra summarizer call. Why
// capture title/id BEFORE startGhostChat: it clears activeSessionId — after
// it the session row is no longer resolvable. appendDraft, never setDraft:
// the draft is ONE shared field across chats and appendDraft is the
// append-never-overwrite rule (see its INVARIANT in misc-slice) — a setDraft
// prefill would erase the unsent text of the chat being left. The unindexed
// guard repeats the button's `disabled` because a programmatic click on a
// disabled button still reaches onClick. Takes `t` as an argument, never
// through a callback: it is a new function every render (i18n rule — never in
// a callback dep array).
function continueInNewChat(activeSession: Session, t: Translate): void {
  if (!activeSession || activeSession.unindexed) return;
  const title = activeSession.title || t('newChat');
  const id = activeSession.session_id;
  useChatStore.getState().startGhostChat();
  appendDraft(useChatStore.getState, t('continueChatPrompt', { title, id }));
}

// WHY one row for ghost and chat alike: Persona and Hide keep their positions
// across ghost → chat; Continue appears at the END once there is a chat to
// continue, so nothing shifts under the cursor.
export function ComposerTopControls({ m, isStreaming, attach }: SlotProps & { attach: ComposerAttach }) {
  const { t } = useTranslation();
  const { activeSession, activeSessionId, memoryPersonas, memoryError, unindexed } = m;
  const PersonaIcon = m.memoryOn ? Brain : ScrollText;
  return (
    <div className="flex justify-between items-center gap-3 flex-wrap">
      <div className="flex items-center gap-1">
        <AttachButton imagesOnly={!attach.addFile} onFiles={attach.handlePickedFiles} />
        {/* The selected persona IS the chat's memory binding; a Brain marks a
            persona with memory ON, in the list and on the trigger. */}
        <Dropdown
          value={m.effectiveSystemPromptId ?? ''}
          options={[
            { value: '', label: t('chatSystemPromptNone'), leading: memoryPersonas.has('') ? <Brain size={12} aria-label={t('chatPersonaMemoryMark')} /> : undefined },
            ...m.systemPrompts.map(p => ({
              value: p.document_id,
              label: p.title,
              leading: memoryPersonas.has(p.document_id)
                ? <Brain size={12} aria-label={t('chatPersonaMemoryMark')} />
                : undefined,
            })),
          ]}
          onSelect={m.handlePromptSelect}
          // WHY re-read on open: a persona edited on another client sends no event here.
          onOpenChange={v => { if (v) m.refreshMemoryPersonas(); }}
          icon={<PersonaIcon size={14} className={memoryError ? 'text-red' : undefined} />}
          triggerLabel={m.activeSystemPromptTitle ?? t('chatSystemPromptNone')}
          title={memoryError ? t('chatMemoryOffNotice', { error: memoryError }) : undefined}
          disabled={isStreaming}
          placement="bottom"
        />
        {/* WHY: operator ruling — the icon is the state: Eye = visible to recall,
            EyeOff on the pressed (gray) background = hidden; no green. */}
        <IconButton
          pressed={unindexed}
          title={unindexed ? t('chatUnindexedOn') : t('chatUnindexedOff')}
          onClick={() => { void m.setChatUnindexed(!unindexed); }}
        >
          {unindexed ? <EyeOff size={14} /> : <Eye size={14} />}
        </IconButton>
        {activeSessionId && (
          <IconButton
            disabled={!!activeSession?.unindexed}
            title={activeSession?.unindexed ? t('continueChatHiddenHint') : t('continueInNewChat')}
            onClick={() => continueInNewChat(activeSession, t)}
          >
            <MessageSquareShare size={14} />
          </IconButton>
        )}
      </div>
      {/* Token-usage gauge: same row as the persona control, RIGHT
          side. AI-chat only (activeSessionId); fresh session shows 0 / cap.
          The cap prefers the session's context_window — the LAST
          context_usage frame's cap (the model's real window per the
          harness projection) — with effectiveCap(...) as the
          pre-first-frame fallback. Hidden on touch devices (.chat-usage-meters). */}
      {activeSessionId && (
        <div className="chat-usage-meters flex items-center gap-3">
          <TokenUsageGauge
            used={activeSession?.context_tokens_used ?? 0}
            cap={activeSession?.context_window ?? effectiveCap(
              m.contextWindows,
              activeSession?.model ?? m.displayModel,
            )}
          />
        </div>
      )}
    </div>
  );
}

export function ComposerWarnings({ m, isStreaming, attach }: SlotProps & { attach: ComposerAttach }) {
  const { t } = useTranslation();
  const { activeSession, contextWindows, displayModel } = m;
  const contextNudge = useChatStore(s => s.contextNudge);
  const answerContextNudge = useChatStore(s => s.answerContextNudge);
  // WHY: the nudge strip's show rule. The
  // thresholds come from the instance dial × the SAME window the gauge shows
  // (the live frame's cap first, the /models fallback before the first
  // frame); k = thresholds the chat has crossed. Due while k exceeds the
  // answered level (context_nudge_level) and no turn is streaming — a frame
  // that lands mid-turn moves k, the strip waits for the turn to end. AI chats
  // only: the activeSessionId gate (note chats never render this composer's
  // row); a ghost has no row to count.
  const nudgeThresholds = useMemo(() => (activeSession && contextNudge
    ? contextNudgeThresholds(
      activeSession.context_window ?? effectiveCap(contextWindows, activeSession.model ?? displayModel),
      contextNudge.floor_tokens,
      contextNudge.percents,
    )
    : []), [activeSession, contextNudge, contextWindows, displayModel]);
  const nudgeCrossed = contextNudgeCrossed(nudgeThresholds, activeSession?.context_tokens_used ?? 0);
  const nudgeDue = !!activeSession && !isStreaming && nudgeCrossed > (activeSession.context_nudge_level ?? 0);
  const handleNudgeContinue = useCallback(() => {
    void answerContextNudge(nudgeCrossed);
  }, [answerContextNudge, nudgeCrossed]);
  // The nudge's primary answers first (the row is addressed by
  // activeSessionId, which startGhostChat clears), then opens the ghost — the
  // answer PATCH runs on, the old chat keeps its level and a failure rolls it
  // back with a toast. An unindexed chat cannot be read back, so its primary
  // stays a plain new chat.
  const handleNudgeNewChat = () => {
    void answerContextNudge(nudgeCrossed);
    if (activeSession?.unindexed) useChatStore.getState().startGhostChat();
    else continueInNewChat(activeSession, t);
  };

  return (
    <>
      {attach.attachmentsOverLimit && (
        <div className="mt-1.5 mb-px text-ui-sm text-danger px-2 py-1 border border-danger/40 bg-danger/5">
          {t('attachmentsExceedLimit', {
            used: (attach.projectedAttachmentBytes / (1024 * 1024)).toFixed(1),
            limit: attach.maxAttachmentMb,
          })}
        </div>
      )}

      {/* When the active AI chat is open but the agent service
          became unavailable, surface a notice. Every AI chat is an agent chat, so
          this shows whenever the agent service is down (no readonly/ask fallback
          exists). */}
      {m.activeSessionId && !m.agentAvailable && (
        <div className="mt-1.5 mb-px text-ui-sm text-amber px-2 py-1 border border-amber/40 bg-amber/5">
          {t('chatAgentUnavailable')}
        </div>
      )}

      {/* Context-length nudge: the copy names what
          carries over — an indexed chat is continued (the new chat reads this
          one); an unindexed one falls back to the memory copy. */}
      {nudgeDue && (
        <ContextNudgeBanner
          memoryOn={m.memoryOn}
          canContinue={!activeSession?.unindexed}
          onNewChat={handleNudgeNewChat}
          onContinue={handleNudgeContinue}
        />
      )}
    </>
  );
}

export function ComposerLeftControls({ m, isStreaming }: SlotProps) {
  const { t } = useTranslation();
  const compactLayout = useUIStore(s => s.compactLayout);
  const { models, displayModel, reasoningLevels, displayReasoningEffort } = m;
  return (
    <>
      {models.length > 0 && (
        <Dropdown
          value={displayModel}
          options={[
            ...models.map(md => ({
              value: md,
              label: md,
              // WHY: EyeOff badge marks models WITHOUT vision — the ones the
              // backend's image-stripping gate strips images for. Vision is the
              // common case, so it carries no mark. Same badge reaches the
              // collapsed trigger via options[selectedIndex]?.badge.
              badge: m.visionModels.includes(md)
                ? undefined
                : <EyeOff size={11} className="opacity-50 shrink-0" aria-label={t('chatModelNoVision')} />,
            })),
            // WHY: a session pinned to a model outside the user's roster (a
            // revoked grant) renders as its OWN disabled option — the Dropdown
            // clamps an unknown value to the first option, which would show a
            // model the turn will not run.
            ...(displayModel && !models.includes(displayModel)
              ? [{ value: displayModel, label: t('chatModelUnavailableOption', { model: displayModel }), disabled: true }]
              : []),
          ]}
          onSelect={m.handleModelSelect}
          disabled={isStreaming}
          placement="top"
          open={m.modelPickerOpen}
          onOpenChange={m.setModelPickerOpen}
        />
      )}
      {/* WHY: on a compact (phone) layout the reasoning picker is hidden so the
          toolbar fits one row; the session keeps its value, it is changed from a
          wide layout. */}
      {reasoningLevels.length > 0 && !compactLayout && (
        <Dropdown
          value={displayReasoningEffort ?? ''}
          options={[
            // Default (null) first, then the model's advertised levels verbatim
            // (the router owns the vocabulary; no Off, no switch).
            { value: '', label: t('chatReasoningDefault') },
            ...reasoningLevels.map(lv => ({ value: lv, label: lv })),
            // WHY: a row/ghost effort OUTSIDE the model's advertised list (raw-API
            // model switch without the reset PATCH, cross-client staleness) must
            // render as its OWN option — the Dropdown clamps an unknown value to
            // the first option, which would display Default while the wire sends
            // the foreign level (silent degradation of exactly the kind the repo
            // forbids). Shown verbatim after the advertised ones; picking Default
            // clears it, re-picking it re-PATCHes it and the backend 400s honestly.
            ...(displayReasoningEffort && !reasoningLevels.includes(displayReasoningEffort)
              ? [{ value: displayReasoningEffort, label: displayReasoningEffort }]
              : []),
          ]}
          onSelect={m.handleReasoningSelect}
          disabled={isStreaming}
          title={t('chatReasoningTitle')}
          placement="top"
        />
      )}
      <FieldCheckbox
        checked={m.autoApply}
        onChange={m.handleAutoApplyToggle}
        label={t('chatAutoApply')}
        className="ml-1 text-text-muted"
        disabled={!m.canAgent || isStreaming}
        title={!m.canAgent && m.accessLevel === 'full' && !m.agentAvailable
          ? (m.agentUnavailableReason ?? t('chatAgentDisabledReason'))
          : t('chatAutoApplyHint')}
      />
    </>
  );
}
