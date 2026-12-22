/** Chat scroll machine — follow-the-stream, element anchoring, boundary glides,
 * search-hit landing and the composer's scroll-to-bottom signal for MessageList. */

import { useEffect, useRef, useLayoutEffect, useCallback, type MutableRefObject } from 'react';
import { useChatStore } from '../../store/chat-store';
import { emit, on, off } from '../../events';
import { locateSnippet } from './locate-snippet';
import { anchorContentTop, userLanding, userRows } from './scroll-geometry';
import { scrollMetrics, useScrollFollow } from '../../dsh/lore-conversation.js';

type Follow = ReturnType<typeof useScrollFollow>;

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

// Not stuck: keep the bottom-most visible element pinned. Never use
// scrollHeight deltas here — growth BELOW the viewport would drag the view
// down on every appended chip.
function holdAnchor(
  el: HTMLElement,
  follow: Follow,
  anchorElRef: MutableRefObject<HTMLElement | null>,
  anchorTopRef: MutableRefObject<number | null>,
): void {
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
}

// Observers and listeners on a freshly attached scroll container; returns the
// ResizeObserver so the callback ref can disconnect it on the next attach.
function wireContainer(
  el: HTMLDivElement,
  follow: Follow,
  settlingRef: MutableRefObject<boolean>,
  setAway: (away: boolean) => void,
): ResizeObserver {
  const column = el.firstElementChild;
  const ro = new ResizeObserver(entries => {
    if (!follow.active) return;
    const containerResized = entries.some(entry => entry.target === el);
    if (!containerResized && !settlingRef.current) return;
    follow.toBottom(el, scrollMetrics(el), 'instant');
  });
  ro.observe(el);
  if (column) ro.observe(column);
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
  return ro;
}

interface LandingInput {
  containerRef: MutableRefObject<HTMLDivElement | null>;
  follow: Follow;
  dropAnchor: () => void;
  setAway: (away: boolean) => void;
  activeSessionId: string | null;
  messagesLoading: boolean;
  chatScopeLoading: boolean;
}

// Lands a pending chat-search hit (ChatState.pendingScroll) on its message and passage.
function usePendingScrollLanding(
  { containerRef, follow, dropAnchor, setAway, activeSessionId, messagesLoading, chatScopeLoading }: LandingInput,
): void {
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
      dropAnchor();
      setAway(true);
    }
    clear();
  }, [pendingScroll, activeSessionId, chatScopeLoading, messagesLoading, containerRef, follow, dropAnchor, setAway]);
}

export interface ChatScrollInput {
  pathLength: number;
  activeSessionId: string | null;
  messagesLoading: boolean;
  chatScopeLoading: boolean;
}

export function useChatScroll({ pathLength, activeSessionId, messagesLoading, chatScopeLoading }: ChatScrollInput) {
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
  const dropAnchor = useCallback(() => { anchorElRef.current = null; anchorTopRef.current = null; }, []);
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
      dropAnchor();
      setAway(false);
    };
    on('chat-scroll-to-bottom', jump);
    return () => off('chat-scroll-to-bottom', jump);
  }, [follow, setAway, dropAnchor]);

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
    dropAnchor();
    setAway(true);
  }, [follow, setAway, dropAnchor]);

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
    if (prevPathLenRef.current !== null && pathLength !== prevPathLenRef.current) {
      prevPathLenRef.current = pathLength;
      dropAnchor();
      // The boundary glide owns the scroll from here — a settle snap would cut it.
      settlingRef.current = false;
      return;
    }
    prevPathLenRef.current = pathLength;
    const el = containerRef.current;
    if (!el) return;
    if (follow.active) {
      // WHY: a smooth follow here made the tool chips oscillate — reasoning
      // growth shifted layout down synchronously while the smooth scrollTo
      // pulled back up over the next few hundred ms, re-targeted from its
      // middle by every delta. The instant write paints growth in place
      // (dsh retargets an outstanding boundary glide instead of cutting it).
      follow.toBottom(el, scrollMetrics(el), 'instant');
      dropAnchor();
      return;
    }
    holdAnchor(el, follow, anchorElRef, anchorTopRef);
  });

  // One-shot scroll target (a chat search hit, see ChatState.pendingScroll).
  // WHY declared after the two layout effects above: same commit, later run —
  // it overrides their bottom snap, and un-sticking keeps the next pass (and
  // the glide below) from pulling the view back down.
  usePendingScrollLanding({ containerRef, follow, dropAnchor, setAway, activeSessionId, messagesLoading, chatScopeLoading });

  // Smooth glide on a message boundary only (new entry in the active path — new
  // message, user turn). Intra-message stream growth is instant via the layout
  // effect above; only this per-boundary transition stays animated.
  useEffect(() => {
    if (!follow.active) return;
    const el = containerRef.current;
    if (!el) return;
    follow.toBottom(el, scrollMetrics(el), 'smooth');
  }, [pathLength, follow]);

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
    resizeObserverRef.current = wireContainer(el, follow, settlingRef, setAway);
  }, [follow, setAway]);

  return { containerRef, attachContainer, handleScroll, jumpToUser, follow };
}
