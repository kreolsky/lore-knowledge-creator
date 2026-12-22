/** The AI composer's send path: the shared draft, the send gate, ghost materialization on the first send, the keyboard shortcuts (mod+Enter send, mod+K link) and the message queue shown above the composer. Chat-store slices: draft, setDraft, activeSessionId, createSession, sendMessage, inboxQueue, liveSend, discardQueued. App-store: currentProject, currentDocument, currentReference. UI-store: chat mode, reference open mode. */

import { useCallback, useMemo, type RefObject } from 'react';
import { useChatStore } from '../../store/chat-store';
import { useAppStore } from '../../store/app-store';
import { useUIStore, selectChatMode } from '../../store/ui-store';
import { readRefOpenMode, refIsScope } from '../../store/ui-store/documents-slice';
import { canSend as computeCanSend } from '../../chat/send-gate';
import { emit } from '../../events';
import type { LinkTarget } from '../../events/event-types';
import type { ComposerAttach } from './useComposerAttach';

export function useComposerSend({ textareaRef, attach, effectiveSystemPromptId }: {
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  attach: ComposerAttach;
  effectiveSystemPromptId: string | null;
}) {
  // The composer text lives in chat-store (ONE shared draft), not local useState:
  // ChatPanel unmounts on right-panel tab switch and local state dies with it
  // (see SYSTEM: chat-draft). String selector → value-stable. Cleared on send
  // and on store reset().
  const text = useChatStore(s => s.draft);
  const setDraft = useChatStore(s => s.setDraft);
  const activeSessionId = useChatStore(s => s.activeSessionId);
  const createSession = useChatStore(s => s.createSession);
  const sendMessage = useChatStore(s => s.sendMessage);
  // The active chat's queue (dsh's inbox, see SYSTEM: chat-message-queue),
  // minus the chip of the idle send this tab is opening — its optimistic
  // bubble already shows it, so a stale-idle judgement never shows a message
  // twice.
  const inboxQueue = useChatStore(s => s.inboxQueue);
  const liveSend = useChatStore(s => s.liveSend);
  const queued = useMemo(() => (liveSend
    ? inboxQueue.filter(m => (liveSend.messageId ? m.id !== liveSend.messageId : m.text !== liveSend.text))
    : inboxQueue), [inboxQueue, liveSend]);
  const discardQueued = useChatStore(s => s.discardQueued);
  const projectId = useAppStore(s => s.currentProject?.project_id);
  const currentDocId = useAppStore(s => s.currentDocument?.document_id);
  const rawReference = useAppStore(s => s.currentReference);
  // Panel quick preview: the chat is the DOCUMENT's. The open reference reads
  // through the ONE projection — session materialization and the agent target
  // follow the doc scope.
  const refOpenMode = useUIStore(s => readRefOpenMode(s.documents[currentDocId ?? ''], s.compactLayout));
  const currentReference = refIsScope(refOpenMode) ? rawReference : null;
  const chatMode = useUIStore(selectChatMode);
  const { images, uploadedFiles, clearPendingImages, clearPendingFiles } = attach;

  // see INVARIANT in chat/send-gate.ts
  const canSend = computeCanSend({
    text,
    imagesCount: images.length,
    filesCount: uploadedFiles.length,
    filesUploading: attach.filesUploading,
    systemPromptId: effectiveSystemPromptId,
    overLimit: attach.attachmentsOverLimit,
    imagesPressing: attach.pressingImages > 0,
  });

  const handleSend = useCallback(async () => {
    if (!canSend) return;
    // WHY: a chat_sessions ROW is materialized ONLY here, as the first step
    // of the first send (createSession is the single POST entry) — so every
    // PERSISTED session, hence every row in the chat list, carries >= 1 message.  Why: materializing the row only on first send guarantees every persisted session has >=1 message, so the chat list never shows empty (ghost) sessions.
    // The zero/ghost chat is client-only (activeSessionId === null) and never
    // listed. Why: consumers relying on "listed => has messages" (e.g. the chat
    // plaque last-message hover preview) must not have to special-case an empty
    // chat; a bare POST /sessions without a send would break this and re-surface
    // the recurring "empty chat in the list" question.
    // Ghost materialization: the single point where a real session row is
    // created. Guarded on projectId + an open doc OR ref so the scope is known.
    // Forwards the open reference id when a ref is the active scope so the
    // materialized session is ref-scoped (backend stores document_id = ref id).
    // INVARIANT: a chat started in chat mode attaches to the open document/reference like
    // anywhere else; with nothing open it is PROJECT-LEVEL. Why: operator ruling — a new
    // chat started while a document is open belongs to that document.
    if (!activeSessionId && projectId && (chatMode || currentDocId || currentReference?.reference_id)) {
      // createSession now resolves null on failure (own toast) instead of
      // throwing — guard it or setDraft('') below would wipe the user's input.
      // Pass the ghost overrides (agent_auto/system-prompt + agent target =
      // the open entity) so the materialized row reflects the pre-send config.
      const ghost = useChatStore.getState();
      const targetDocId = currentReference?.reference_id ?? currentDocId;
      const created = await createSession({
        projectId,
        documentId: currentDocId,
        model: ghost.ghostModel || undefined,
        // The ghost's explicit reasoning effort rides the same POST; omitted
        // (null) leaves the column absent = Default.
        reasoningEffort: ghost.ghostReasoningEffort ?? undefined,
        systemPromptId: ghost.ghostSystemPromptId,
        referenceId: currentReference?.reference_id,
        agentAuto: ghost.ghostAgentAuto,
        unindexed: ghost.ghostUnindexed,
        // The agent target is ALWAYS the open entity
        // (currentReference ?? currentDocument), never the source chat's
        // target_doc_id.
        targetDocId,
      });
      if (!created) return;
    }
    const imgs = images.length > 0 ? images : undefined;
    // Only uploaded files ride the send; a failed chip leaves with the clear.
    const files = uploadedFiles.length > 0 ? uploadedFiles : undefined;
    // A busy chat queues the whole message in dsh, images and files included —
    // the composer is consumed either way.
    sendMessage(text.trim(), imgs, files);
    setDraft('');
    clearPendingImages();
    clearPendingFiles();
  }, [canSend, activeSessionId, projectId, chatMode, currentDocId, currentReference, text, images, uploadedFiles, createSession, sendMessage, clearPendingImages, clearPendingFiles, setDraft]);
  const handleKeyDown = useCallback((e: React.KeyboardEvent) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
      e.preventDefault();
      handleSend();
    }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k' && textareaRef.current) {
      e.preventDefault();
      openLinkPicker(textareaRef.current);
    }
  }, [handleSend, textareaRef]);

  return { text, setDraft, canSend, handleSend, handleKeyDown, queued, discardQueued };
}

/**
 * Cmd+K in the composer: the editor's link picker, writing into the draft.
 * WHY through setDraft, not the DOM value: the composer is controlled by the shared
 * draft (see SYSTEM: chat-draft); the caret is restored after the re-render.
 */
function openLinkPicker(el: HTMLTextAreaElement): void {
  const target: LinkTarget = {
    sliceDoc: (a, b) => useChatStore.getState().draft.slice(a, b),
    apply: (changes, caret) => {
      let next = useChatStore.getState().draft;
      // Positions address the pre-change text: splice from the end backwards.
      for (const c of [...changes].sort((x, y) => y.from - x.from)) {
        next = next.slice(0, c.from) + c.insert + next.slice(c.to);
      }
      useChatStore.getState().setDraft(next);
      requestAnimationFrame(() => el.setSelectionRange(caret.anchor, caret.head ?? caret.anchor));
    },
    focus: () => el.focus(),
  };
  const from = el.selectionStart;
  const original = target.sliceDoc(from, el.selectionEnd);
  const inserted = `[${original}]()`;
  const pos = from + inserted.length - 1;
  target.apply([{ from, to: el.selectionEnd, insert: inserted }], { anchor: pos });
  // No coordsAtPos on a textarea: anchor to its box; the popup flips above when needed.
  const r = el.getBoundingClientRect();
  emit('show-link-suggestions', {
    pos, coords: { top: r.bottom, lineTop: r.top, left: r.left }, target,
    labelPos: original ? null : from + 1,
    revert: { from, inserted, original },
  });
}
