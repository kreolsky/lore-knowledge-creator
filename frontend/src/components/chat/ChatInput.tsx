/** Chat input area — a top row [Attach] [Persona ▾ (memory state on its icon)] [Hide] [Continue] … token gauge, then the composer: textarea with send, stop, mic + model / reasoning selectors + auto-apply. Above it, the context-length nudge strip. The send path, attachments and per-chat configuration live in useComposerSend / useComposerAttach / useComposerModelControls; the slots in ChatInputControls. Chat-store slices here: streaming, dshRunning, pendingInputFocus, stopGeneration, todos. */

import { useState, useRef, useCallback, useEffect } from 'react';
import { ChatComposer } from './ChatComposer';
import { TodoDock } from './TodoDock';
import { ComposerLeftControls, ComposerTopControls, ComposerWarnings } from './ChatInputControls';
import { useComposerAttach } from './useComposerAttach';
import { useComposerModelControls } from './useComposerModelControls';
import { useComposerSend } from './useComposerSend';
import { useChatStore } from '../../store/chat-store';
import { useUIStore } from '../../store/ui-store';
import { useTranslation } from '../../i18n';
import { useSimpleVoiceRecording } from '../../hooks/useSimpleVoiceRecording';
import { on, off, emit } from '../../events';
import { insertAtCaret, dictationTarget } from '../../utils/insert-at-caret';


const setQueueStripHeight = (queueStripHeight: number) => useChatStore.setState({ queueStripHeight });

export function ChatInput() {
  const { t } = useTranslation();
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const attach = useComposerAttach();
  const m = useComposerModelControls(textareaRef);
  const { activeSessionId } = m;
  const { text, setDraft, canSend, handleSend, handleKeyDown, queued, discardQueued } = useComposerSend({
    textareaRef, attach, effectiveSystemPromptId: m.effectiveSystemPromptId,
  });
  // Voice transcription is inserted at the composer's caret, not appended — the user
  // dictates into the middle of a draft (read-splice-write is safe: the callback is not
  // concurrent with typing). The caret is restored after the controlled value re-renders.
  const onTranscribed = useCallback((transcribed: string) => {
    const el = textareaRef.current;
    const target = dictationTarget(el, useUIStore.getState().compactLayout);
    const { text: next, caret } = insertAtCaret(useChatStore.getState().draft, transcribed, target);
    useChatStore.getState().setDraft(next);
    requestAnimationFrame(() => target?.setSelectionRange(caret, caret));
  }, []);
  const { recording, transcribing, stream: recordingStream, toggleRecording, cancelRecording } = useSimpleVoiceRecording(onTranscribed);

  // Busy = this tab's turn slot OR dsh running the chat (a turn of another
  // tab, or the gap between two queued turns): Stop shows and stops either.
  const isStreaming = useChatStore(s => s.streaming !== null || s.dshRunning);
  const pendingInputFocus = useChatStore(s => s.pendingInputFocus);
  const stopGeneration = useChatStore(s => s.stopGeneration);
  const compactLayout = useUIStore(s => s.compactLayout);
  // The agent's task list, docked above the composer (TodoDock is prop-fed:
  // the child run view passes a child's own list the same way).
  const todos = useChatStore(s => s.todos);

  useEffect(() => {
    if (pendingInputFocus) {
      // WHY: a PIN-locked page owns focus — the chat's auto-focus (mount, async
      // session load) lands after PageLockScreen's, so typing went into the chat.
      const ta = textareaRef.current;
      if (ta && !document.querySelector('[data-page-lock-screen]')) {
        ta.focus();
        // WHY: a freshly mounted textarea focuses with the caret at 0 — a quote
        // appended while the chat tab was closed left the caret before it.
        ta.setSelectionRange(ta.value.length, ta.value.length);
      }
      useChatStore.setState({ pendingInputFocus: false });
    }
  }, [pendingInputFocus]);

  // MessageList owns the scroll container; it reports when auto-follow is off and
  // listens for the jump — see 'chat-scrolled-away' / 'chat-scroll-to-bottom'.
  const [scrolledAway, setScrolledAway] = useState(false);
  useEffect(() => {
    const handler = ({ away }: { away: boolean }) => setScrolledAway(away);
    on('chat-scrolled-away', handler);
    return () => off('chat-scrolled-away', handler);
  }, []);
  const scrollToBottom = useCallback(() => emit('chat-scroll-to-bottom'), []);

  // AI-only slots forwarded to the shared ChatComposer. The composer owns the
  // resize handle, textarea fill, attachment chips, mic, and send/stop buttons.
  return (
    <ChatComposer
      variant="ai"
      highlight={!activeSessionId}
      value={text}
      onChange={e => setDraft(e.target.value)}
      onSend={handleSend}
      onStop={stopGeneration}
      onKeyDown={handleKeyDown}
      onPaste={attach.handlePaste}
      isStreaming={isStreaming}
      canSend={canSend}
      // WHY: a phone has no {mod}Enter — the hotkey hint is noise there.
      placeholder={compactLayout
        ? (activeSessionId ? t('chatPlaceholderCompact') : t('chatPlaceholderNewCompact'))
        : (activeSessionId ? t('chatPlaceholder') : t('chatPlaceholderNew'))}
      recording={recording}
      transcribing={transcribing}
      onToggleRecording={toggleRecording}
      onCancelRecording={cancelRecording}
      recordingStream={recordingStream}
      images={attach.images}
      onRemoveImage={attach.removePendingImage}
      imageMeta={attach.imageMeta}
      pressingImages={attach.pressingImages}
      files={attach.pendingFiles}
      onRemoveFile={attach.removePendingFile}
      queued={queued}
      onRemoveQueued={id => { void discardQueued(id); }}
      onQueueHeight={setQueueStripHeight}
      dock={<TodoDock todos={todos} />}
      onScrollToBottom={scrolledAway ? scrollToBottom : undefined}
      topControls={<ComposerTopControls m={m} isStreaming={isStreaming} attach={attach} />}
      leftControls={<ComposerLeftControls m={m} isStreaming={isStreaming} />}
      warnings={<ComposerWarnings m={m} isStreaming={isStreaming} attach={attach} />}
      textareaRef={textareaRef}
    />
  );
}
