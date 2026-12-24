/** Scrollable message list — renders the branch path from the message tree. Chat-store slices: selectBranchPath, streaming, messagesLoading, activeSessionId. */

import { Fragment, useEffect, useRef, useMemo, useCallback, type ReactNode } from 'react';
import { MessageBubble, type MessageBubbleActions } from './MessageBubble';
import type { ForkNav } from './MessageBubble';
import { ChatEmptyList } from './ChatEmptyList';
import { ChatMemoryRow, ChatRecallRow } from './ChatMemoryRow';
import { useChatStore, selectBranchPath } from '../../store/chat-store';
import type { ChatMessage } from '../../types';
import type { TurnNodeLike } from './MessageBubble/internal/turn-nodes';
import { useAppStore } from '../../store/app-store';
import { useUIStore, selectChatMode } from '../../store/ui-store';
import { useTranslation } from '../../i18n';
import { PanelLoading, Button } from '../ui';
import { copyReply, createDocumentFromReply } from './shared/reply-actions';
import { TurnStatusLine } from './TurnStatusLine';
import { PromptRail, type PromptRailItem } from './PromptRail';
import { useChatScroll } from './useChatScroll';

// WHY py-3 on the column, not the scroller: a sticky code-block banner sticks
// at the scroller's padding edge, leaving a see-through gap above it.
// WHY chat mode reads --content-max-width: the chat column follows the document's
// text width and its Ctrl+Alt+[ / ] presets (useTextWidthHotkey).
// WHY no inner padding on a phone: the messages line up with the composer's px-3.
// WHY the queue's height is reserved here: the strip lies over the stream, so without
// it the last lines (an approval card's buttons) could never be scrolled clear of it.
// WHY padding, not a spacer element: the scroll anchor picks the bottom-most visible
// child, and a spacer picked there would drag the reader along with streamed growth.
// 1.25rem = the column's own 0.75rem + the strip's pb-2 off the composer.
function MessageColumn({ queueStripHeight, children }: { queueStripHeight: number; children: ReactNode }) {
  const chatMode = useUIStore(selectChatMode);
  const compactLayout = useUIStore(s => s.compactLayout);
  return (
    <div
      style={queueStripHeight > 0 ? { paddingBottom: `calc(1.25rem + ${queueStripHeight}px)` } : undefined}
      className={chatMode ? `py-3 mx-auto max-w-[var(--content-max-width)]${compactLayout ? '' : ' px-3'}` : 'py-3'}
    >
      {children}
    </div>
  );
}

export function MessageList() {
  const { t } = useTranslation();
  // The branch path: the freshest lineage over the session's rows (a branch
  // session's rows are a linear chain — the whole chain renders).
  const activePath = useChatStore(selectBranchPath);
  const streaming = useChatStore(s => s.streaming);
  const isStreaming = streaming !== null;
  const streamingMessageId = streaming?.messageId ?? null;
  // The assembler's published timeline (SYSTEM: dsh-conversation) + the
  // placement the renderer resolves against.
  const conversation = useChatStore(s => s.conversation);
  const turnRows = useChatStore(s => s.turnRows);
  const sessionRows = useChatStore(s => s.sessionRows);
  const turnStartSeq = useChatStore(s => s.turnStartSeq);
  // The detached image run's live facts ride the CHAT channel (chat_frame
  // lore/image-gen envelopes → dispatchChatFrame → the assembler's image-gen
  // node renders its own running phase) — no project-WS image events, no
  // store-side phase map.
  const messagesLoading = useChatStore(s => s.messagesLoading);
  const messagesError = useChatStore(s => s.messagesError);
  const chatScopeLoading = useChatStore(s => s.chatScopeLoading);
  const activeSessionId = useChatStore(s => s.activeSessionId);
  // WHY read here, not in MessageColumn: the scroll machine re-pins the bottom on this
  // component's commits, so a queue change has to render the list.
  const queueStripHeight = useChatStore(s => s.queueStripHeight);
  const chatMode = useUIStore(selectChatMode);
  // The memory and the auto-recall this chat received — their rows sit before
  // the user message of the turn that brought them (memory first, as in the
  // agent's context).
  const memory = useChatStore(s => s.sessions.find(ss => ss.session_id === s.activeSessionId)?.memory);
  const recall = useChatStore(s => s.sessions.find(ss => ss.session_id === s.activeSessionId)?.recall);
  const loadMessages = useChatStore(s => s.loadMessages);
  // The read keys on the is_note axis — every non-note (AI) session is an agent
  // session; note chats (handled by a different composer) never reach
  // here, but the flag stays the honest "is this an AI chat" read.
  const isAgent = useChatStore(s =>
    !s.sessions.find(ss => ss.session_id === s.activeSessionId)?.is_note
  );

  // SYSTEM: chat-branch-sessions — the switcher's projection for the ACTIVE
  // session (its branches' fork points), reloaded on every session switch.
  const forks = useChatStore(s => s.forks);
  const loadForks = useChatStore(s => s.loadForks);
  const openBranch = useChatStore(s => s.openBranch);
  const messages = useChatStore(s => s.messages);
  useEffect(() => {
    if (activeSessionId) void loadForks(activeSessionId);
  }, [activeSessionId, loadForks]);

  // ARCH: store-agnostic MessageBubble receives all mutations via `actions`.
  // The bundle is memoized so the memo'd bubble props stay stable across
  // streaming-delta re-renders (zustand action refs are stable). handleCopy must
  // NOT depend on the hook `t` (fresh per render) — shared/reply-actions uses
  // the standalone translate, else the whole list would re-render per streaming token.
  const showToast = useAppStore(s => s.showToast);
  const editMessage = useChatStore(s => s.editMessage);
  const forkAndResend = useChatStore(s => s.forkAndResend);
  const regenerate = useChatStore(s => s.regenerate);
  // Rewind-to-message: forks a branch ending right before the message and
  // opens it (the old line stays reachable through the switcher).
  const rewindTo = useChatStore(s => s.rewindTo);

  const handleCopy = useCallback((text: string) => copyReply(text, showToast), [showToast]);
  const handleCreateDocument = useCallback((content: string) => createDocumentFromReply(content, showToast), [showToast]);

  // The halt card's "Continue" is a VISIBLE user message
  // through the existing sendMessage path — no new endpoint, per-turn budgets reset
  // naturally, and the transcript stays honest about why the agent restarted.
  // Rejected: the invisible resume used by applyProposal (the history would show a
  // continuation with no cause).
  const handleContinue = useCallback(() => {
    void useChatStore.getState().sendMessage(t('chatHaltContinue'));
  }, [t]);

  // A settled `subagent` plate's "open run": the child's own run opens
  // read-only OVER this list (ChatPanel), which stays mounted underneath —
  // "back" reveals it exactly where it was, scroll and open plates included.
  const openChildView = useChatStore(s => s.openChildView);

  const actions = useMemo<MessageBubbleActions>(() => ({
    onCopy: handleCopy,
    onEdit: editMessage,
    onForkResend: forkAndResend,
    onRegenerate: regenerate,
    onCreateDocument: handleCreateDocument,
    onContinue: handleContinue,
    onRewind: messageId => { void rewindTo(messageId); },
    onOpenRun: openChildView,
  }), [handleCopy, editMessage, forkAndResend, regenerate, handleCreateDocument, handleContinue, rewindTo, openChildView]);

  // The rail's stops: every user message of the branch, with the assistant
  // reply that follows it (before the next user message) as its preview.
  const railItems = useMemo<PromptRailItem[]>(() => {
    const out: PromptRailItem[] = [];
    for (const m of activePath) {
      if (m.role === 'user') out.push({ id: m.message_id, prompt: m.content, answer: '' });
      else if (m.role === 'assistant' && out.length > 0 && !out[out.length - 1].answer) {
        out[out.length - 1].answer = m.content;
      }
    }
    return out;
  }, [activePath]);

  // Place the switcher (see SYSTEM: chat-branch-sessions): for every fork
  // entry (origin P + the thread's distinct continuations after P, this
  // session's own flagged `current`), the indicator sits on the row whose
  // PARENT's origin is P. "k/N" is the server's order — the same for every
  // branch of the thread.
  const forkNavByRow = useMemo(() => {
    const out = new Map<string, ForkNav>();
    if (!activeSessionId || forks.length === 0) return out;
    const byId = new Map(messages.map(m => [m.message_id, m] as const));
    const originOf = (m: ChatMessage) => m.origin_id ?? m.message_id;
    for (const entry of forks) {
      const idx = entry.options.findIndex(o => o.current);
      if (idx < 0) continue;
      const row = messages.find(m => {
        const parent = m.parent_id ? byId.get(m.parent_id) : undefined;
        return (parent ? originOf(parent) : null) === entry.after_origin;
      });
      if (!row) continue;
      const open = (i: number) => {
        const target = entry.options[i];
        if (target && !target.current) openBranch(target.session_id);
      };
      out.set(row.message_id, {
        current: idx + 1,
        total: entry.options.length,
        onPrev: () => open(idx - 1),
        onNext: () => open(idx + 1),
      });
    }
    return out;
  }, [forks, messages, activeSessionId, openBranch]);

  // Slice the published nodes per assistant row (see SYSTEM: dsh-conversation).
  // A node renders in the row its dsh turn is bound to (`turnRows[node.turn]`),
  // a session-level one in the row its frame was stamped with (`sessionRows`);
  // an unbound node above `turnStartSeq` belongs to the live turn.
  // A slice's array reference is REUSED when the slice did not change, so a
  // streaming publication re-renders only the streaming bubble (the memoized
  // MessageBubble compares props shallowly).
  const prevSlicesRef = useRef<Map<string, TurnNodeLike[]>>(new Map());
  const nodesByMessage = useMemo(() => {
    const map = new Map<string, TurnNodeLike[]>();
    for (const node of conversation) {
      const bound = node.turn === null ? sessionRows[node.anchorSeq] : turnRows[node.turn];
      const live = turnStartSeq !== null && streamingMessageId && node.anchorSeq > turnStartSeq
        ? streamingMessageId : null;
      const owner = bound ?? live;
      if (!owner) continue;
      const list = map.get(owner);
      if (list) list.push(node); else map.set(owner, [node]);
    }
    for (const [mid, list] of map) {
      const prev = prevSlicesRef.current.get(mid);
      // INVARIANT: the slice is reused only when EVERY node is the same object.
      // Why: the feed publishes a memoized VM per assembler node, so identity
      // is what "did not change" means here. A coarser test freezes the
      // streaming row — a growing assistant step keeps its length AND its key
      // while its `data` grows, so a length+key comparison reuses the stale
      // slice and the text stops advancing mid-turn.
      if (prev && prev.length === list.length && prev.every((n, i) => n === list[i])) {
        map.set(mid, prev);
      }
    }
    prevSlicesRef.current = map;
    return map;
  }, [conversation, turnRows, sessionRows, turnStartSeq, streamingMessageId]);

  const { containerRef, attachContainer, handleScroll, jumpToUser } = useChatScroll({
    pathLength: activePath.length, activeSessionId, messagesLoading, chatScopeLoading,
  });

  // INVARIANT: one continuous spinner across scope-change → messages-loaded. Gate
  // the empty ("start conversation") state behind BOTH flags so the "no chats"
  // empty state never flashes during loadSessions → resolve → loadMessages. Why:
  // chatScopeLoading covers the entry→resolve window (activeSessionId cleared but
  // messagesLoading still false), messagesLoading covers the fetch itself.
  if (chatScopeLoading || messagesLoading) {
    return <PanelLoading />;
  }

  // Distinct error state (no-silent-degradation): a load failure must NOT masquerade
  // as the "no messages" empty list once the toast dismisses. Offer a retry.
  if (messagesError) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center gap-3 px-4 text-center">
        <p className="text-sm text-text-dim">{t('chatMessagesLoadFailed')}</p>
        {activeSessionId && (
          <Button variant="ghost" onClick={() => void loadMessages(activeSessionId)}>
            {t('retry')}
          </Button>
        )}
      </div>
    );
  }

  // An empty conversation (fresh branch included) is the chat picker, not an
  // error state.
  if (activePath.length === 0) {
    // Chat mode shows the picker in its left panel — the center keeps an empty area.
    return chatMode ? <div className="flex-1" /> : <ChatEmptyList />;
  }

  // WHY: overflow-anchor must be OFF on this container — the browser's native
  // scroll anchoring picks a node near the viewport top and fights both manual
  // branches (live drive, plan reasoning-growth-stops-shaking-tool-chips: with
  // it on, the stuck bottom pin drifted ~1px/frame and the not-stuck manual
  // anchor double-corrected by ~62px per pass).
  // WHY the rail is a sibling of the scroll container: it must not scroll with content.
  return (
    <div className="relative flex-1 flex min-h-0">
      <div ref={attachContainer} onScroll={handleScroll} data-perf-region="chat" className="chat-selection chat-scroll [overflow-anchor:none] flex-1 min-w-0 overflow-y-auto px-3">
        <MessageColumn queueStripHeight={queueStripHeight}>
        {activePath.map((msg, idx) => (
          <Fragment key={msg.message_id}>
          {/* WHY one wrapper: the chips of one turn are one group, closed by a
              single rule after the last chip, not a rule under each. */}
          {activeSessionId && (memory?.message_id === msg.message_id || recall?.message_id === msg.message_id) && (
            <div className="border-b border-border">
              {memory?.message_id === msg.message_id && <ChatMemoryRow sessionId={activeSessionId} record={memory} />}
              {recall?.message_id === msg.message_id && <ChatRecallRow sessionId={activeSessionId} record={recall} />}
            </div>
          )}
          <MessageBubble
            message={msg}
            variant="ai"
            isOwn={msg.role === 'user'}
            isStreaming={isStreaming && msg.message_id === streamingMessageId}
            nodes={nodesByMessage.get(msg.message_id)}
            isFirst={idx === 0}
            forkNav={forkNavByRow.get(msg.message_id)}
            isAgent={isAgent}
            actions={actions}
          />
          </Fragment>
        ))}
        <TurnStatusLine onOpenRun={openChildView} />
        </MessageColumn>
      </div>
      <PromptRail items={railItems} containerRef={containerRef} sessionId={activeSessionId} onJump={jumpToUser} />
    </div>
  );
}
