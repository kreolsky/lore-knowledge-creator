/** Scrollable message list — renders the branch path from the message tree. Chat-store slices: selectBranchPath, streaming, messagesLoading, activeSessionId. */

import { Fragment, useEffect, useRef, useMemo, useLayoutEffect, useCallback } from 'react';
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
import { emit, on, off } from '../../events';
import { copyReply, createDocumentFromReply } from './shared/reply-actions';
import { locateSnippet } from './locate-snippet';
import { TurnStatusLine } from './TurnStatusLine';
import { PromptRail, type PromptRailItem } from './PromptRail';
import { anchorContentTop, userLanding, userRows } from './scroll-geometry';
import { scrollMetrics, useScrollFollow } from '../../dsh/lore-conversation.js';

// Distance from bottom (px) within which the reader counts as "at bottom": follow
// stays on and the scroll-to-bottom button stays hidden — one threshold for both.
const STICK_EPSILON = 80;
// Scroll-event silence that counts as a settled glide where `scrollend` is missing.
const SCROLL_QUIET_MS = 150;

// WHY the Web Animations API, not a class: a one-off fade on the landed
// passage needs no stylesheet rule (jsdom has no `animate`, hence the guard).
function flashPassage(node: HTMLElement): void {
  const glow = getComputedStyle(document.documentElement).getPropertyValue('--accent-glow').trim();
  node.animate?.(
    [{ backgroundColor: glow || 'transparent' }, { backgroundColor: 'transparent' }],
    { duration: 2000, easing: 'ease-out' },
  );
}

const LANDING_WINDOW_MS = 3000;
const LANDING_STOPPERS = ['wheel', 'touchstart', 'pointerdown'] as const;
const SETTLE_STOPPERS = [...LANDING_STOPPERS, 'keydown'] as const;

/** Land a search hit on the passage holding `snippet` inside `target`, and
 * keep it there while the message settles. Returns the stop function.
 *
 * WHY an observer, not one scroll: the markdown renderer loads lazily, so on
 * a chat's first show the passage does not exist yet when the row lands, and
 * the rendering that follows moves everything below the message top. The
 * passage is (re)located on every change for a short window, which ends as
 * soon as the person scrolls by hand. A passage never found leaves the view
 * on the message top. */
function landOnPassage(el: HTMLElement, target: HTMLElement, snippet: string): () => void {
  let passage: HTMLElement | null = null;
  const observers: Array<{ disconnect: () => void }> = [];
  const timer = setTimeout(() => stop(), LANDING_WINDOW_MS);
  const stop = () => {
    observers.forEach(o => o.disconnect());
    clearTimeout(timer);
    LANDING_STOPPERS.forEach(type => el.removeEventListener(type, stop));
  };
  const land = () => {
    if (!target.isConnected) { stop(); return; }
    if (!passage?.isConnected) {
      passage = locateSnippet(target, snippet);
      if (passage) flashPassage(passage);
    }
    if (passage) el.scrollTop = anchorContentTop(el, passage);
  };
  if (typeof MutationObserver !== 'undefined') {
    const mo = new MutationObserver(land);
    mo.observe(target, { childList: true, subtree: true, characterData: true });
    observers.push(mo);
  }
  if (typeof ResizeObserver !== 'undefined') {
    const ro = new ResizeObserver(land);
    ro.observe(target);
    observers.push(ro);
  }
  LANDING_STOPPERS.forEach(type => el.addEventListener(type, stop, { passive: true }));
  land();
  return stop;
}

// Bottom-most visible element: descend the LAST child chain, skipping children
// below the fold, into the deepest one that has layout. Anchoring here (not the
// topmost visible element) is what compensates growth that happens ABOVE the
// reading position: the plate appends just above the chip the user reads, and a
// topmost-visible anchor sits above that growth point, so its delta would
// always be 0 (measured live, plan reasoning-growth-stops-shaking-tool-chips).
function pickAnchor(el: HTMLElement): HTMLElement | null {
  const elRect = el.getBoundingClientRect();
  const viewBottom = elRect.top + el.clientHeight;
  const descend = (parent: HTMLElement): HTMLElement | null => {
    const children = parent.children;
    for (let i = children.length - 1; i >= 0; i--) {
      const child = children[i] as HTMLElement;
      const r = child.getBoundingClientRect();
      if (r.top >= viewBottom) continue; // below the fold — try earlier siblings
      if (r.bottom - r.top <= 0) continue; // no layout — nothing to pin (also keeps jsdom stubs at the stubbed level)
      const deeper = child.children.length > 0 ? descend(child) : null;
      return deeper ?? child;
    }
    return null;
  };
  return descend(el);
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
  const chatMode = useUIStore(selectChatMode);
  const compactLayout = useUIStore(s => s.compactLayout);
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

  const containerRef = useRef<HTMLDivElement>(null);
  // INVARIANT: `follow` (dsh's ScrollFollow) is the single source of truth for "follow the
  // stream", and every scroll write that can run while following goes through it.
  // Why: a raw scrollTop write beside it is sampled as reader movement and un-sticks the view
  // mid-glide. It picks the layout effect's branch (stuck → instant snap; not stuck → element
  // anchor); user scroll disables it, session switch / messages load reset it to following.
  const follow = useScrollFollow(true, STICK_EPSILON);
  // Anchor for the not-stuck branch: the pinned element + its content-space top
  // from the previous layout pass (null = pick on the next pass).
  const anchorElRef = useRef<HTMLElement | null>(null);
  const anchorTopRef = useRef<number | null>(null);
  // Path length at the previous layout pass — a change is a message boundary
  // (new message / user turn) owned by the smooth glide effect below.
  const prevPathLenRef = useRef<number | null>(null);
  // True from a load / session switch until the person touches the scroller or a
  // new message arrives: while it holds, content growth keeps a stuck view at the bottom.
  // WHY: the lazily loaded markdown renderer and images grow the rendered history
  // after the one-shot load snap, without a React commit or a scroll event, so a
  // long chat reopened mid-way (~70-80%) with no scroll-to-bottom button.
  const settlingRef = useRef(false);

  // Last "scrolled away" value broadcast to the composer's scroll-to-bottom button.
  // WHY: a ref + event, not state — a scroll must not re-render the message list.
  const awayRef = useRef(false);
  const setAway = useCallback((away: boolean) => {
    if (awayRef.current === away) return;
    awayRef.current = away;
    emit('chat-scrolled-away', { away });
  }, []);

  const handleScroll = useCallback(() => {
    const el = containerRef.current;
    if (!el) return;
    // WHY: the scroll-to-bottom button shows exactly when auto-follow is off — one
    // threshold for both, no separate button threshold (operator requirement).
    setAway(!follow.sample(scrollMetrics(el)));
  }, [follow, setAway]);

  useEffect(() => () => setAway(false), [setAway]);

  useEffect(() => {
    const jump = () => {
      const el = containerRef.current;
      if (!el) return;
      follow.toBottom(el, scrollMetrics(el), 'instant');
      anchorElRef.current = null;
      anchorTopRef.current = null;
      setAway(false);
    };
    on('chat-scroll-to-bottom', jump);
    return () => off('chat-scroll-to-bottom', jump);
  }, [follow, setAway]);

  // INVARIANT: the rail jumps to the clicked user message; the down button always
  // goes to the very bottom.
  // Why: operator decision — discrete navigation over one's own turns; the bottom
  // jump stays independent.
  const jumpToUser = useCallback((id: string) => {
    const el = containerRef.current;
    if (!el) return;
    const row = userRows(el, new Set([id]))[0];
    if (!row) return;
    follow.jump(el, scrollMetrics(el), userLanding(el, row));
    follow.setFollowing(false);
    anchorElRef.current = null;
    anchorTopRef.current = null;
    setAway(true);
  }, [follow, setAway]);

  // Instant snap to bottom on session switch or after messages finish loading.
  // useLayoutEffect runs synchronously before paint — user never sees a "starts at top, scrolls down" animation.
  useLayoutEffect(() => {
    // A new session / reload starts at the bottom — and a list too short to scroll
    // fires no scroll event that would clear the button.
    setAway(false);
    if (messagesLoading) return;
    const el = containerRef.current;
    if (!el) return;
    // A glide started in the previous container never settles (its scrollend
    // fires nowhere) — drop it so this snap is instant, not a retargeted glide.
    follow.interrupt(el, scrollMetrics(el));
    follow.toBottom(el, scrollMetrics(el), 'instant');
    settlingRef.current = true;
  }, [activeSessionId, messagesLoading, follow, setAway]);

  // ARCH: one layout effect owns scroll position, replacing the old smooth
  // follow (plan reasoning-growth-stops-shaking-tool-chips). No dep array — it
  // must run after every commit that changed layout, before paint.
  useLayoutEffect(() => {
    // An empty / error state renders no scroll container — nothing to jump to, so
    // the button must not linger from a scroll made before the list went away.
    if (!containerRef.current) setAway(false);
    // A path-length change is a message boundary: the keyed effect below owns it
    // with a smooth glide — skip this pass so the glide is actually visible.
    if (prevPathLenRef.current !== null && activePath.length !== prevPathLenRef.current) {
      prevPathLenRef.current = activePath.length;
      anchorElRef.current = null;
      anchorTopRef.current = null;
      // The boundary glide owns the scroll from here — a settle snap would cut it.
      settlingRef.current = false;
      return;
    }
    prevPathLenRef.current = activePath.length;
    const el = containerRef.current;
    if (!el) return;
    if (follow.active) {
      // WHY: a smooth follow here made the tool chips oscillate — reasoning
      // growth shifted layout down synchronously while the smooth scrollTo
      // pulled back up over the next few hundred ms, re-targeted from its
      // middle by every delta. The instant write paints growth in place
      // (dsh retargets an outstanding boundary glide instead of cutting it).
      follow.toBottom(el, scrollMetrics(el), 'instant');
      anchorElRef.current = null;
      anchorTopRef.current = null;
      return;
    }
    // Not stuck: keep the bottom-most visible element pinned. Never use
    // scrollHeight deltas here — growth BELOW the viewport would drag the view
    // down on every appended chip.
    let anchor = anchorElRef.current;
    if (!anchor || !anchor.isConnected) {
      // A published node can replace the element the anchor pointed at, so the
      // stored anchor can unmount between passes — re-pick.
      anchor = pickAnchor(el);
      anchorElRef.current = anchor;
      anchorTopRef.current = anchor ? anchorContentTop(el, anchor) : null;
      return;
    }
    const stored = anchorTopRef.current;
    if (stored === null) {
      anchorTopRef.current = anchorContentTop(el, anchor);
      return;
    }
    const delta = anchorContentTop(el, anchor) - stored;
    if (delta !== 0) {
      const metrics = scrollMetrics(el);
      follow.jump(el, metrics, metrics.top + delta);
    }
    anchorTopRef.current = anchorContentTop(el, anchor);
  });

  // One-shot scroll target (a chat search hit, see ChatState.pendingScroll).
  // WHY declared after the two layout effects above: same commit, later run —
  // it overrides their bottom snap, and un-sticking keeps the next pass (and
  // the glide below) from pulling the view back down.
  const pendingScroll = useChatStore(s => s.pendingScroll);
  const stopLandingRef = useRef<(() => void) | null>(null);
  useEffect(() => () => stopLandingRef.current?.(), []);
  useLayoutEffect(() => {
    if (!pendingScroll || chatScopeLoading || messagesLoading) return;
    const clear = useChatStore.getState().clearPendingScroll;
    const el = containerRef.current;
    if (pendingScroll.sessionId !== activeSessionId || !el) { clear(); return; }
    const target = Array.from(el.querySelectorAll<HTMLElement>('[data-message-id]'))
      .find(node => node.dataset.messageId === pendingScroll.messageId);
    // A message gone by click time opens the chat unscrolled — the chat
    // itself is the content, so no error.
    if (target) {
      follow.jump(el, scrollMetrics(el), anchorContentTop(el, target));
      // A hit names a passage, not only a message (see landOnPassage).
      stopLandingRef.current?.();
      stopLandingRef.current = pendingScroll.snippet
        ? landOnPassage(el, target, pendingScroll.snippet)
        : null;
      follow.setFollowing(false);
      anchorElRef.current = null;
      anchorTopRef.current = null;
      setAway(true);
    }
    clear();
  }, [pendingScroll, activeSessionId, chatScopeLoading, messagesLoading, follow, setAway]);

  // Smooth glide on a message boundary only (new entry in the active path — new
  // message, user turn). Intra-message stream growth is instant via the layout
  // effect above; only this per-boundary transition stays animated.
  useEffect(() => {
    if (!follow.active) return;
    const el = containerRef.current;
    if (!el) return;
    follow.toBottom(el, scrollMetrics(el), 'smooth');
  }, [activePath.length, follow]);

  // WHY: a viewport resize (the todo dock expanding, the composer growing)
  // shrinks the container without a publication or a scroll event, so the
  // layout effect never runs and a stuck view leaves its last line clipped.
  // A callback ref, not an effect: the container mounts after an empty or
  // loading state on a render where no effect dependency changes.
  const resizeObserverRef = useRef<ResizeObserver | null>(null);
  const attachContainer = useCallback((el: HTMLDivElement | null) => {
    containerRef.current = el;
    resizeObserverRef.current?.disconnect();
    resizeObserverRef.current = null;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const column = el.firstElementChild;
    const ro = new ResizeObserver(entries => {
      if (!follow.active) return;
      const containerResized = entries.some(entry => entry.target === el);
      if (!containerResized && !settlingRef.current) return;
      follow.toBottom(el, scrollMetrics(el), 'instant');
    });
    ro.observe(el);
    if (column) ro.observe(column);
    resizeObserverRef.current = ro;
    // A reading gesture also stops an outstanding boundary glide where it is,
    // as dsh's own viewport does, so the reader's scroll is what gets sampled.
    const onReadingIntent = () => {
      settlingRef.current = false;
      follow.interrupt(el, scrollMetrics(el));
    };
    SETTLE_STOPPERS.forEach(type => el.addEventListener(type, onReadingIntent, { passive: true }));
    // WHY: scrollend is where a glide settles — stopped off target (the reader
    // took over) releases follow; mid-way scroll events never do.
    const settle = () => setAway(!follow.settle(scrollMetrics(el)));
    el.addEventListener('scrollend', settle, { passive: true });
    // WHY: without scrollend the glide target is never released, and every
    // streamed growth becomes a retargeted glide (the tool-chip shake again) —
    // settle once scroll events go quiet instead.
    if (!('onscrollend' in window)) {
      let quiet: ReturnType<typeof setTimeout> | undefined;
      el.addEventListener('scroll', () => {
        clearTimeout(quiet);
        quiet = setTimeout(settle, SCROLL_QUIET_MS);
      }, { passive: true });
    }
  }, [follow, setAway]);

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
      <div ref={attachContainer} onScroll={handleScroll} className="chat-selection chat-scroll [overflow-anchor:none] flex-1 min-w-0 overflow-y-auto px-3">
        {/* WHY py-3 on the column, not the scroller: a sticky code-block banner sticks
            at the scroller's padding edge, leaving a see-through gap above it.
            WHY chat mode reads --content-max-width: the chat column follows the document's
            text width and its Ctrl+Alt+[ / ] presets (useTextWidthHotkey).
            WHY no inner padding on a phone: the messages line up with the composer's px-3. */}
        <div className={chatMode ? `py-3 mx-auto max-w-[var(--content-max-width)]${compactLayout ? '' : ' px-3'}` : 'py-3'}>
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
            isLast={idx === activePath.length - 1}
            isFirst={idx === 0}
            forkNav={forkNavByRow.get(msg.message_id)}
            isAgent={isAgent}
            actions={actions}
          />
          </Fragment>
        ))}
        <TurnStatusLine onOpenRun={openChildView} />
        </div>
      </div>
      <PromptRail items={railItems} containerRef={containerRef} sessionId={activeSessionId} onJump={jumpToUser} />
    </div>
  );
}
