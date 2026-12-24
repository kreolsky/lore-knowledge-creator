/** Unified chat composer — store-agnostic input area shared by AI and notes chat.
 * Owns the vertical drag-resizer (moved out of ChatPanel) and lays out the
 * textarea + slots. AI-specific chrome (content picker, model/mode dropdowns,
 * warnings, selection pill) arrives via ReactNode slots; notes passes none. */
// ARCH: store-agnostic — no useChatStore / useNoteChatStore calls inside. Each
// chat keeps a thin wrapper that reads its store and forwards props/slots.
// SYSTEM: chat-composer — shared input composer (resize + textarea + slots)

import { useEffect, useLayoutEffect, useRef, type ReactNode, type RefObject } from 'react';
import { Send, Square } from 'lucide-react';
import { Button, FieldTextarea } from '../ui';
import { useVerticalDragResize } from '../../hooks/useVerticalDragResize';
import { useTranslation } from '../../i18n';
import { useUIStore, selectChatMode } from '../../store/ui-store';
import { MicButton } from './shared/MicButton';
import { AttachmentChips } from './shared/AttachmentChips';
import type { PendingFile } from '../../store/chat-store/types';
import type { PressedImageMeta } from '../../chat/attach-image';
import { QueuedChips } from './shared/QueuedChips';
import { ScrollToBottomButton } from './shared/ScrollToBottomButton';
import { VoiceFab } from './shared/VoiceFab';
import type { QueuedMessage } from '../../chat/inbox-queue';

interface Props {
  variant: 'ai' | 'note';
  // Experimental: paint the text-input field itself warm — used for the
  // AI zero/ghost chat (no active session). Only the textarea, not the panel.
  highlight?: boolean;
  value: string;
  onChange: (e: React.ChangeEvent<HTMLTextAreaElement>) => void;
  onSend: () => void;
  onStop?: () => void;
  onKeyDown?: (e: React.KeyboardEvent<HTMLTextAreaElement>) => void;
  onPaste?: (e: React.ClipboardEvent<HTMLTextAreaElement>) => void;
  isStreaming: boolean;
  canSend: boolean;
  placeholder: string;
  /** Hard cap on the text (the public guest composer: the server refuses longer). */
  maxLength?: number;
  // Mic — omitted where no transcription endpoint is reachable (the public page):
  // then no mic button renders.
  recording?: boolean;
  transcribing?: boolean;
  onToggleRecording?: () => void;
  // Escape while recording discards the take (no transcription).
  onCancelRecording?: () => void;
  /** The live mic stream while recording — the compact layout's level ring around the mic reads it. */
  recordingStream?: MediaStream | null;
  // Attachments
  images: string[];
  onRemoveImage: (index: number) => void;
  /** Pressed sizes keyed by data URL, for the size label. */
  imageMeta?: Record<string, PressedImageMeta>;
  /** Presses in flight: one busy chip each. */
  pressingImages?: number;
  /** AI composer only: dropped files on their way into the sandbox workspace. */
  files?: PendingFile[];
  onRemoveFile?: (key: string) => void;
  // The chat's queue — dsh's inbox (AI chat only; notes pass nothing).
  // Empty → not rendered.
  queued?: QueuedMessage[];
  onRemoveQueued?: (messageId: string) => void;
  /** The queue strip's rendered height, for the host's list to reserve; must be stable. */
  onQueueHeight?: (height: number) => void;
  // Set only while the host's message list is scrolled up past its stick threshold;
  // undefined hides the scroll-to-bottom button.
  onScrollToBottom?: () => void;
  // AI-only: the agent's task list, in flow between the message stream and the form.
  dock?: ReactNode;
  // leftControls: AI + notes (paperclip); topControls: AI only
  topControls?: ReactNode;
  leftControls?: ReactNode;
  warnings?: ReactNode;
  // Focus: wrapper owns the ref so clarify-insert / pendingInputFocus flows work.
  textareaRef: RefObject<HTMLTextAreaElement | null>;
}

// The phone composer's row height: the send button (40px wide) and the empty field.
const VOICE_ROW_PX = 60;
const MAX_GROW_LINES = 5;

export function ChatComposer({
  variant,
  highlight = false,
  value,
  onChange,
  onSend,
  onStop,
  onKeyDown,
  onPaste,
  isStreaming,
  canSend,
  placeholder,
  maxLength,
  recording = false,
  transcribing = false,
  onToggleRecording,
  onCancelRecording,
  recordingStream = null,
  images,
  onRemoveImage,
  imageMeta,
  pressingImages,
  files,
  onRemoveFile,
  queued,
  dock,
  onRemoveQueued,
  onQueueHeight,
  onScrollToBottom,
  topControls,
  leftControls,
  warnings,
  textareaRef,
}: Props) {
  const { t } = useTranslation();
  const stripAnchorRef = useRef<HTMLDivElement>(null);
  const compactLayout = useUIStore(s => s.compactLayout);
  const chatMode = useUIStore(selectChatMode);
  const { height: inputHeight, handleRef: dragHandleRef } = useVerticalDragResize({
    // WHY: on a wide layout the form never shrinks below 200 (a compact layout sizes it by a two-row textarea).
    // Chat-in-center opens at that floor and remembers a height the user dragged; elsewhere it opens at 300.
    defaultHeight: chatMode ? 200 : 300,
    storageKey: chatMode ? 'lore.chatComposerHeight.chatMode' : undefined,
    minHeight: 200,
    maxHeight: 600,
  });

  // Variant theming: notes use warm surfaces; AI uses the neutral surface — in chat mode the
  // page bg, so the center column (header, messages, composer) is one homogeneous tone.
  const panelBg =
    variant === 'note'
      ? 'bg-[var(--warm-tint)]'
      : chatMode ? 'bg-bg chat-mode-composer' : 'bg-surface';
  const panelBorderClass =
    variant === 'note'
      ? 'border-[var(--warm-sep)]'
      : chatMode ? 'border-transparent' : 'border-border';

  // Send pressed WHILE recording (compact layout): stop, transcribe, then send what
  // the transcription produced. Armed until the transcription finishes; sends only if
  // the draft changed — a failed or empty take (toasted by the hook) sends nothing.
  // WHY an effect on the props, not a callback from the hook: onSend reads the draft
  // through the host's closure, which is fresh only on the render that carries it.
  const sendAfterTake = useRef<{ phase: 'armed' | 'transcribing'; draft: string } | null>(null);
  useEffect(() => {
    const pending = sendAfterTake.current;
    if (!pending) return;
    if (transcribing) { pending.phase = 'transcribing'; return; }
    if (pending.phase !== 'transcribing') return;
    sendAfterTake.current = null;
    if (value !== pending.draft) onSend();
  }, [transcribing, value, onSend]);
  const stopAndSend = () => {
    sendAfterTake.current = { phase: 'armed', draft: value };
    onToggleRecording?.();
  };
  const toggleTake = () => {
    if (!recording) sendAfterTake.current = null;
    onToggleRecording?.();
  };
  // The compact (phone) composer is voice-first: a floating round mic that carries its
  // own level ring while recording, a narrow send beside the field.
  const voiceFirst = compactLayout && !!onToggleRecording;
  // WHY auto-grow on the phone: the field opens at the send button's height (one
  // square) and grows with the text up to five lines, then scrolls. A take never
  // touches the field — its level ring lives around the floating mic.
  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (!voiceFirst || !el) return;
    const cs = getComputedStyle(el);
    const chrome = el.offsetHeight - el.clientHeight + parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom);
    const max = parseFloat(cs.lineHeight) * MAX_GROW_LINES + chrome;
    // WHY minHeight here: FieldTextarea's 80px floor is the wide composer's; the phone
    // field opens at VOICE_ROW_PX, and FieldTextarea has closed styling props.
    el.style.minHeight = `${VOICE_ROW_PX}px`;
    // WHY empty → the floor, not scrollHeight: the browser measures a wrapped
    // placeholder, which would open the empty field taller than the button.
    el.style.height = 'auto';
    const grown = value ? el.scrollHeight + el.offsetHeight - el.clientHeight : 0;
    el.style.height = `${Math.min(Math.max(grown, VOICE_ROW_PX), max)}px`;
    return () => { el.style.minHeight = ''; el.style.height = ''; };
  }, [voiceFirst, value, textareaRef]);

  // WHY: Escape lives on the composer wrapper, not the textarea, so it fires from
  // any focused control inside it — after a click the mic button holds focus.
  // One action per press: a recording is discarded first (the turn keeps
  // streaming), the next press stops the turn.
  // WHY Esc = stop, always — regardless of composer contents. Without this, the
  // button rule (Send shown whenever text is present) would cost a one-click stop
  // mid-turn. The send hotkey is Cmd/Ctrl+Enter, so Esc is free.
  // WHY contains(target): React events bubble through portals, and Modal handles
  // Escape without preventDefault — a portaled dialog's Escape must not stop the turn.
  const handleEscape = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'Escape' || e.defaultPrevented || !e.currentTarget.contains(e.target as Node)) return;
    const cancel = recording ? onCancelRecording : isStreaming ? onStop : undefined;
    if (!cancel) return;
    e.preventDefault();
    cancel();
  };

  return (
    <>
      {/* Queued follow-ups sit ABOVE the divider, in the message stream's column —
          they are pending user bubbles, not composer controls. */}
      {((queued && onRemoveQueued) || onScrollToBottom || voiceFirst) && (
        // Zero-height anchor: the strip is absolutely positioned so it OVERLAYS the
        // message stream instead of pushing it up — the agent's answer shows through
        // the translucent plates.
        // WHY: the scroll-to-bottom button and the queue share ONE flex column — the
        // queue sits below and lifts the button, they never overlap (operator requirement).
        // WHY: pointer-events-none on the column so its empty area does not swallow
        // clicks/wheel meant for the messages underneath; controls opt back in.
        <div ref={stripAnchorRef} className="relative z-10 flex-shrink-0">
          <div className="absolute bottom-0 left-0 right-0 px-3 pb-2 flex flex-col items-end gap-2 pointer-events-none">
            {voiceFirst ? (
              // WHY the mic centred and the jump button pinned right in ONE row: both
              // float over the stream's bottom edge and must never cover each other.
              <div className="self-stretch relative flex justify-center">
                <VoiceFab recording={recording} transcribing={transcribing} stream={recordingStream} onToggle={toggleTake} />
                {onScrollToBottom && (
                  <div className="absolute right-0 bottom-0">
                    <ScrollToBottomButton onClick={onScrollToBottom} />
                  </div>
                )}
              </div>
            ) : onScrollToBottom && <ScrollToBottomButton onClick={onScrollToBottom} />}
            {queued && onRemoveQueued && (
              <div className="self-stretch">
                <QueuedChips queued={queued} onRemove={onRemoveQueued} onHeight={onQueueHeight} anchorRef={stripAnchorRef} />
              </div>
            )}
          </div>
        </div>
      )}
      {/* WHY: on a compact (phone) layout the form is not drag-resized — its height
          follows a two-line textarea so it does not eat half the screen. */}
      {/* WHY in flow, not in the overlay strip above: the task list stays after the
          turn, so an overlay would sit on the answer's last lines; it lifts the stream. */}
      {dock && (
        <div className={`flex-shrink-0 px-3 pb-2${chatMode ? ' mx-auto w-full max-w-[var(--content-max-width)]' : ''}`}>{dock}</div>
      )}
      {!compactLayout && <div ref={dragHandleRef} className={`resizer-v${chatMode ? ' resizer-v--quiet' : ''}`} />}
      <div
        className={`chat-selection flex-shrink-0 border-t pb-safe ${panelBg} ${panelBorderClass}`}
        style={compactLayout ? undefined : { minHeight: inputHeight }}
        onKeyDown={handleEscape}
      >
        <div className={`flex flex-col gap-[5px] h-full${chatMode ? ' mx-auto max-w-[var(--content-max-width)]' : ''}`}>
          {/* Top area: AI controls + shared attachment chips + warnings */}
          {/* WHY pt-[5px] + the column's gap-[5px]: the 30px controls get 5px above and
              below — the same as the tab header bar (30px buttons in min-h-[40px]) — and
              the textarea sits the SAME single gap from the top and bottom rows. */}
          <div className="px-3 pt-[5px]">
            {topControls}
            <AttachmentChips images={images} onRemove={onRemoveImage} imageMeta={imageMeta} pressing={pressingImages} files={files} onRemoveFile={onRemoveFile} />
            {warnings}
          </div>

          {/* Wide: the textarea fills the drag-resized height (no auto-grow). Phone: it auto-grows (see the layout effect above). */}
          <div className={voiceFirst ? `px-3 flex items-end gap-2${leftControls ? '' : ' pb-3'}` : compactLayout ? 'px-3' : 'px-3 flex-1 min-h-[60px]'}>
            <FieldTextarea
              ref={textareaRef}
              value={value}
              onChange={onChange}
              onKeyDown={onKeyDown}
              onPaste={onPaste}
              placeholder={placeholder}
              maxLength={maxLength}
              highlight={highlight}
              rows={voiceFirst ? 1 : compactLayout ? 2 : undefined}
              className={voiceFirst ? 'block flex-1 min-w-0 !resize-none' : compactLayout ? 'block w-full !resize-none' : 'block w-full h-full !resize-none'}
            />
            {voiceFirst && (
              // WHY a wrapper class: Button has closed props; the narrow send is a layout
              // of its slot (VOICE_ROW_PX), not a new Button size.
              <div className="composer-send-square">
                {isStreaming && onStop && value.trim().length === 0 && !recording ? (
                  <Button variant="danger" size="md-square" onClick={onStop} title={t('stop')}>
                    <Square size={18} />
                  </Button>
                ) : (
                  <Button
                    variant="primary"
                    size="md-square"
                    onClick={recording ? stopAndSend : onSend}
                    disabled={transcribing || (!recording && !canSend)}
                    title={t('send')}
                  >
                    <Send size={18} />
                  </Button>
                )}
              </div>
            )}
          </div>

          {/* Bottom row: AI selectors (left), mic + send/stop (right) */}
          {/* WHY: on the phone the bottom row keeps only the selectors — the mic floats
              and send sits beside the field. */}
          {voiceFirst && leftControls && (
            <div className="px-3 pb-3 flex-shrink-0 flex items-center gap-1">{leftControls}</div>
          )}
          {!voiceFirst && <div className="px-3 pb-3 flex-shrink-0">
            <div className="flex items-center justify-between gap-2">
              <div className="flex-1 min-w-0 flex items-center gap-1">
                {leftControls}
              </div>
              <div className="flex items-center gap-1 shrink-0">
                {onToggleRecording && (
                  <MicButton
                    recording={recording}
                    transcribing={transcribing}
                    onToggleRecording={onToggleRecording}
                    filled
                  />
                )}
                {/*
                  One button, state derived from composer emptiness. Empty + streaming →
                  red Stop; non-empty → Send, which while a turn streams lands in dsh's
                  inbox (see SYSTEM: chat-message-queue). No modality — mouse and the
                  Cmd/Ctrl+Enter hotkey do the same.
                  Esc always Stops (see handleEscape above) so a one-click stop is
                  still available whenever text is present.
                */}
                {isStreaming && onStop && value.trim().length === 0 ? (
                  // WHY: on a compact layout Stop collapses to an icon-only square, like Send.
                  compactLayout ? (
                    <Button variant="danger" size="md-square" onClick={onStop} title={t('stop')}>
                      <Square size={14} />
                    </Button>
                  ) : (
                    <Button variant="danger" onClick={onStop}>
                      <Square size={14} className="mr-1" /> {t('stop')}
                    </Button>
                  )
                ) : (
                  // WHY: on a compact (phone) layout the hotkey label means nothing and
                  // costs row width — send collapses to an icon-only square.
                  compactLayout ? (
                    <Button variant="primary" size="md-square" onClick={onSend} disabled={!canSend} title={t('send')}>
                      <Send size={14} />
                    </Button>
                  ) : (
                    <Button variant="primary" onClick={onSend} disabled={!canSend}>
                      <Send size={14} className="mr-1" /> {t('sendHotkey')}
                    </Button>
                  )
                )}              </div>
            </div>
          </div>}
        </div>
      </div>
    </>
  );
}
