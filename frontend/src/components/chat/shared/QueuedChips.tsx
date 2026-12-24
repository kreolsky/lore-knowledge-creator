/** Queued-message strip — the active chat's dsh inbox (see SYSTEM:
 * chat-message-queue). Each entry is a message sent while the chat was busy;
 * dsh runs them in order, each as its own turn. Click ✕ to drop one — the
 * chip leaves when dsh's splice arrives. Rendered as a "ghost" of the user
 * bubble it will become: same geometry (max-w-[85%] min-w-[200px],
 * right-aligned), one tone lighter yellow. A long message is clamped; a click
 * on its text shows it whole, one at a time. */
// see SYSTEM: chat-composer — queued-message plates (entry: ChatComposer.tsx).
// INVARIANT: no rounded corners (project rule) — square backdrop, never rounded-full.
// Why: project-wide `border-radius: 0` rule (CLAUDE.md).
// INVARIANT: geometry mirrors the user bubble in MessageBubble.tsx, background is one
// tone lighter (--warm-tint vs -strong).
// Why: a queued message is the same message not yet sent — it must read as a pale
// preview of the bubble it becomes, not as a separate chip type.

import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { X, Image } from 'lucide-react';
import { IconButton } from '../../ui';
import { useTranslation } from '../../../i18n';
import type { QueuedMessage } from '../../../chat/inbox-queue';

interface Props {
  queued: QueuedMessage[];
  onRemove: (messageId: string) => void;
  /** Reports the strip's rendered height (0 = nothing queued). */
  onHeight?: (height: number) => void;
  /** The strip's zero-height anchor; the element before it is the message list it lies over. */
  anchorRef: RefObject<HTMLElement | null>;
}

// Kept free of an expanded strip: its own pb-2 and the scroll-to-bottom button above it.
const STRIP_RESERVE_PX = 48;

export function QueuedChips({ queued, onRemove, onHeight, anchorRef }: Props) {
  const stripRef = useRef<HTMLDivElement>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const empty = queued.length === 0;

  useLayoutEffect(() => {
    const el = stripRef.current;
    if (empty || !el || !onHeight) return;
    const report = () => onHeight(el.offsetHeight);
    report();
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(report);
    ro?.observe(el);
    return () => { ro?.disconnect(); onHeight(0); };
  }, [empty, onHeight]);

  // WHY measured from the list, not a share of the screen: a tall composer leaves the list a
  // small part of the window, and a plate taller than it hides its own ✕ under the chat header.
  const [room, setRoom] = useState<number | null>(null);
  const expanded = queued.some(m => m.id === expandedId);
  useLayoutEffect(() => {
    const list = anchorRef.current?.previousElementSibling;
    if (!expanded || !list) return;
    const measure = () => setRoom(list.clientHeight - STRIP_RESERVE_PX);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(measure);
    ro.observe(list);
    return () => ro.disconnect();
  }, [expanded, anchorRef]);

  if (empty) return null;
  // INVARIANT: a lone queued message shows up to 5 lines, two or more show 2 lines each.
  // Why: operator decision — the queue lies over the answer, so each plate shrinks once there are several.
  const clamp = queued.length === 1 ? 'line-clamp-5' : 'line-clamp-2';
  return (
    <div
      ref={stripRef}
      className="flex flex-col items-end justify-end gap-2"
      style={expanded && room !== null ? { maxHeight: room } : undefined}
    >
      {queued.map(m => (
        <QueuedChip
          key={m.id}
          message={m}
          clamp={clamp}
          expanded={expandedId === m.id}
          onToggle={() => setExpandedId(id => (id === m.id ? null : m.id))}
          onRemove={onRemove}
        />
      ))}
    </div>
  );
}

interface ChipProps {
  message: QueuedMessage;
  clamp: string;
  expanded: boolean;
  onToggle: () => void;
  onRemove: (messageId: string) => void;
}

function QueuedChip({ message: m, clamp, expanded, onToggle, onRemove }: ChipProps) {
  const { t } = useTranslation();
  const textRef = useRef<HTMLDivElement>(null);
  const [overflows, setOverflows] = useState(false);

  // Whether the clamp hides anything — re-read on every width change; while expanded
  // nothing is clamped, so the last answer stands.
  useEffect(() => {
    const el = textRef.current;
    if (!el || expanded) return;
    const measure = () => setOverflows(el.scrollHeight > el.clientHeight + 1);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [expanded, clamp, m.text]);

  const toggleable = overflows || expanded;
  const text = m.text.trim() || (m.images > 0 ? '' : t('queuedEmpty'));
  return (
    <div
      className={`group relative pointer-events-auto flex justify-end gap-2 ${expanded ? 'min-h-[62px]' : 'flex-shrink-0'} max-w-[85%] min-w-[200px] text-text px-3 py-2 pr-7 text-sm leading-relaxed text-right cursor-default`}
      // Translucent so the agent's streaming answer stays readable underneath.
      style={{ backgroundColor: 'color-mix(in srgb, var(--warm-tint) 80%, transparent)' }}
      title={t('queuedMessageTitle')}
    >
      {text && (
        <div
          ref={textRef}
          className={`min-w-0 whitespace-pre-wrap break-words ${expanded ? 'max-h-[40vh] overflow-y-auto overscroll-contain' : clamp}${toggleable ? ' cursor-pointer' : ''}`}
          {...(toggleable && {
            role: 'button',
            tabIndex: 0,
            'aria-expanded': expanded,
            title: t(expanded ? 'queuedCollapse' : 'queuedExpand'),
            onClick: () => {
              // Releasing a text selection is a click too — it must not fold the text away.
              if (window.getSelection()?.isCollapsed !== false) onToggle();
            },
            onKeyDown: (e: React.KeyboardEvent) => {
              if (e.key !== 'Enter' && e.key !== ' ') return;
              e.preventDefault();
              onToggle();
            },
          })}
        >
          {text}
        </div>
      )}
      {m.images > 0 && (
        <span className="flex-shrink-0 self-end inline-flex items-center gap-1 text-text-dim" aria-label={t('queuedImages', { count: m.images })}>
          <Image size={12} />{m.images}
        </span>
      )}
      {/* INVARIANT: the ✕ on a yellow chip hovers warm-strong (theme="note"), never the app-wide gray.
          Why: the operator corrected this gray plate several times — a control on a warm surface takes that surface's hover. */}
      <IconButton
        size="sm"
        theme="note"
        className="absolute top-0 right-0 w-5 h-5"
        onClick={() => onRemove(m.id)}
        aria-label={t('removeQueued')}
      >
        <X size={12} />
      </IconButton>
    </div>
  );
}
