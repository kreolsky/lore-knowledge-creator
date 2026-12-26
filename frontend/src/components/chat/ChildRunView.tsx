/** The read-only view of a subagent child's own run, OVER the parent chat
 * (SYSTEM: dsh-conversation).
 *
 * Renders the store's child view slot — the SECOND feed's publication
 * (child-view-slice.ts) — with the chat's own MessageBubble: each task the
 * parent gave it as a user row, the turn's work (TurnNodes, in the
 * assembler's order) and answer as an assistant row (a child's log has no
 * message rows; the view builds them per segment), and its standing task
 * list docked at the bottom where the composer would be.
 *
 * // ARCH: an OVERLAY, not a route and not a swap — the parent list and
 * //   composer stay mounted underneath (ChatPanel), so "back" reveals them
 * //   exactly where they were: nothing reloads and the scroll offset is
 * //   untouched (a remount would snap the list to its bottom).
 *
 * Refresh: no live stream of a running child. The view
 * reloads when the child's `subagent-settled` notice reaches the PARENT's
 * published nodes — dsh delivers the settle as a user-role notice
 * (continuation-messages.ts createSettlementMessage), a node whose data
 * carries the message with its source. Read off the node data, never a
 * second fold; the notices already present when the view opened are history
 * (the opening load read the child's log after them).
 */
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { ArrowLeft, Loader2 } from 'lucide-react';
import { Button, PanelLoading } from '../ui';
import { copyReply, createDocumentFromReply } from './shared/reply-actions';
import { useAppStore } from '../../store/app-store';
import { MessageBubble, type MessageBubbleActions } from './MessageBubble';
import { ChatBar, chatSurface } from './shared/ChatBar';
import { hardLineBreaks } from './hard-line-breaks';
import { TodoDock } from './TodoDock';
import type { TurnNodeLike } from './MessageBubble/internal/turn-nodes';
import { useChatStore } from '../../store/chat-store';
import { useUIStore, selectChatMode } from '../../store/ui-store';
import { useTranslation } from '../../i18n';
import type { ConversationVM } from '../../store/chat-store/conversation-feed';
import type { ChatMessage } from '../../types';

/** One stretch of the run: the task row that opened it (the parent's
 * delegation prompt, a follow-up) and the nodes that followed. */
interface RunSegment {
  task?: ConversationVM;
  nodes: TurnNodeLike[];
}

/** The node kinds that draw nothing in a run (Lore's rows draw `user` and
 * `steering` in the parent; here they are the task rows). */
const SILENT_KINDS = new Set(['turn-process', 'turn-tail', 'context']);

/** A message the parent agent sent the child. dsh publishes its delegation
 * prompt as a `turn-trigger` node with an `agent-message` source; logs of
 * older dsh versions hold it as a `user` node. Any other trigger (a settled
 * grandchild) is not a task. */
function isTaskNode(node: ConversationVM): boolean {
  if (node.kind === 'user' || node.kind === 'steering') return true;
  const source = (node.data as { source?: { kind?: unknown } } | null | undefined)?.source;
  return node.kind === 'turn-trigger' && source?.kind === 'agent-message';
}

/**
 * Split the run at its task rows: a task node stands alone and
 * everything after it is that turn's work. dsh's process groups never span a
 * user message (it opens a turn), so each segment folds exactly as it did
 * whole.
 */
function splitRun(conversation: readonly ConversationVM[]): RunSegment[] {
  const out: RunSegment[] = [];
  for (const node of conversation) {
    if (isTaskNode(node)) {
      out.push({ task: node, nodes: [] });
      continue;
    }
    const last = out[out.length - 1];
    if (last) last.nodes.push(node);
    else out.push({ nodes: [node] });
  }
  return out;
}

/** Whether anything of the run would draw: a task row, or a node that is not
 * one of the silent kinds. An empty answer is the view's distinct empty
 * state — never a blank panel under a back button. */
function hasRunContent(segments: readonly RunSegment[]): boolean {
  return segments.some(s => s.task !== undefined || s.nodes.some(n => !SILENT_KINDS.has(n.kind)));
}

/** The text blocks dsh wraps around a parent's prompt for the model
 * (continuation-messages.ts createAgentMessage, withResultDeliveryGuidance). */
const DSH_SENDER_LINE = /^Agent \S+ sent a message: $/;
const DSH_DELIVERY_GUIDANCE = 'Your final answer is delivered automatically if your parent';

/** The text of a task row (the node's data: dsh's message with its
 * ContentBlock[] `content` — the text blocks; an image block has no row
 * here), without dsh's own wrapping of an agent's message. */
function taskText(data: unknown): string {
  const content = (typeof data === 'object' && data !== null
    ? (data as { content?: unknown }).content
    : undefined);
  if (!Array.isArray(content)) return '';
  const parts: string[] = [];
  for (const block of content) {
    if (typeof block === 'object' && block !== null && (block as { type?: unknown }).type === 'text') {
      parts.push(String((block as { text?: unknown }).text ?? ''));
    }
  }
  if ((data as { source?: { kind?: unknown } }).source?.kind === 'agent-message') {
    if (DSH_SENDER_LINE.test(parts[0] ?? '')) parts.shift();
    if (parts[parts.length - 1]?.startsWith(DSH_DELIVERY_GUIDANCE)) parts.pop();
  }
  return parts.join('\n\n');
}

/** A segment's answer: the text of its LAST assistant step that has text —
 * what the parent's reply row carries as its content. '' when the segment
 * ended without text (tool-only). */
function answerText(nodes: readonly TurnNodeLike[]): string {
  for (let i = nodes.length - 1; i >= 0; i--) {
    const node = nodes[i];
    if (node.kind !== 'assistant-step') continue;
    const blocks = (node.data as { blocks?: unknown } | null)?.blocks;
    if (!Array.isArray(blocks)) continue;
    const text = blocks
      .filter((b: { kind?: unknown; text?: unknown }) => b?.kind === 'text' && typeof b.text === 'string' && b.text.trim() !== '')
      .map((b: { text: string }) => b.text)
      .join('\n\n');
    if (text !== '') return text;
  }
  return '';
}

/** The time of a node: the latest replayed frame at or before its seq
 * (`frameTimes` ascending by seq); the log's first frame when none precedes
 * it; null only for a log with no timed frame. */
function timeAtSeq(frameTimes: ReadonlyArray<[number, number]>, seq: number): number | null {
  let time: number | null = frameTimes.length > 0 ? frameTimes[0][1] : null;
  for (const [s, t] of frameTimes) {
    if (s > seq) break;
    time = t;
  }
  return time;
}

/** A run's stretch as the chat's own message rows, so the view draws them
 * with MessageBubble — the same header, bubble and action row as the parent
 * chat: the task as a user row (author: the parent agent), the work and its
 * answer as an assistant row (`content` = the answer the actions copy). */
function segmentMessages(childId: string, i: number, task: string, time: number | null, answer: string, author: string): { user: ChatMessage; reply: ChatMessage } {
  const base = { chat_id: childId, parent_id: null };
  return {
    user: {
      ...base, message_id: `${childId}:task:${i}`, role: 'user', content: task,
      author_name: author, created_at: time === null ? '' : new Date(time).toISOString(),
    },
    reply: { ...base, message_id: `${childId}:reply:${i}`, role: 'assistant', content: answer, created_at: '' },
  };
}

/**
 * The anchor seqs of the parent's published nodes carrying THIS child's
 * settle notice — a node whose data is the notice message (its `source` is
 * dsh's `subagent-settled` source, naming the child by `senderSessionId`).
 */
function settledNoticeSeqs(conversation: readonly ConversationVM[], childId: string | null): number[] {
  if (!childId) return [];
  const out: number[] = [];
  for (const node of conversation) {
    const source = (typeof node.data === 'object' && node.data !== null
      ? (node.data as { source?: { kind?: unknown; senderSessionId?: unknown } }).source
      : undefined);
    if (source?.kind === 'subagent-settled' && source.senderSessionId === childId) out.push(node.anchorSeq);
  }
  return out;
}

export function ChildRunView() {
  const { t } = useTranslation();
  const view = useChatStore(s => s.childView);
  const closeChildView = useChatStore(s => s.closeChildView);
  const refreshChildView = useChatStore(s => s.refreshChildView);
  // The PARENT's published nodes — where the child's settle notice lands.
  const conversation = useChatStore(s => s.conversation);
  const chatMode = useUIStore(selectChatMode);
  const showToast = useAppStore(s => s.showToast);
  const compactLayout = useUIStore(s => s.compactLayout);
  const childId = view?.childId ?? null;
  // The notices already in the parent's log at open are history: the opening
  // load read the child's log after them. Lazy state, fresh per child (the
  // panel keys this component by the child id).
  const [seen] = useState(() => new Set(settledNoticeSeqs(useChatStore.getState().conversation, childId)));
  useEffect(() => {
    if (!childId) return;
    let fresh = false;
    for (const seq of settledNoticeSeqs(conversation, childId)) {
      if (seen.has(seq)) continue;
      seen.add(seq);
      fresh = true;
    }
    // One reload per publication that brought a new notice — the child's
    // log is complete by then (dsh appends the turn's end before it sends).
    if (fresh) void refreshChildView();
  }, [conversation, childId, seen, refreshChildView]);

  const segments = useMemo(() => splitRun(view?.conversation ?? []), [view?.conversation]);
  // The parent reply bubble's actions minus what a read-only run cannot do
  // (edit, regenerate, fork, rewind): MessageBubble hides an absent action.
  const actions = useMemo<MessageBubbleActions>(() => ({
    onCopy: text => copyReply(text, showToast),
    onCreateDocument: text => createDocumentFromReply(text, showToast),
  }), [showToast]);
  if (!view) return null;

  const column = chatMode
    ? `mx-auto w-full max-w-[var(--content-max-width)]${compactLayout ? '' : ' px-3'}`
    : undefined;
  // Every non-run state (a read in flight, a run that cannot be shown) fills
  // the panel centred; only the run itself scrolls.
  let body: ReactNode;
  if (view.status === 'loading') {
    body = <PanelLoading />;
  } else if (view.status === 'unavailable') {
    // The child ran, but its log is gone (retention) — said plainly, distinct
    // from an empty run and from a failed load.
    body = <Centered><p className="text-ui-base text-text-dim">{t('childRunUnavailable')}</p></Centered>;
  } else if (view.status === 'error') {
    body = (
      <Centered>
        <p className="text-ui-base text-text-dim">{t('childRunLoadFailed')}</p>
        {view.error && <p className="text-ui-sm text-text-dim break-words max-w-[60ch]">{view.error}</p>}
        <Button variant="ghost" onClick={() => { void refreshChildView(); }}>{t('retry')}</Button>
      </Centered>
    );
  } else if (!hasRunContent(segments)) {
    body = <Centered><p className="text-ui-base text-text-dim">{t('childRunEmpty')}</p></Centered>;
  } else {
    body = segments.map((segment, i) => {
      // The parent's task as a user row: the reader sees what the child was
      // asked before what it did (typed line breaks kept, like the chat's own).
      const task = segment.task ? hardLineBreaks(taskText(segment.task.data)) : '';
      // WHY no answer on a running run's last segment: its text is not the
      // answer yet — the parent's bubble hides its actions while it streams.
      const pending = view.running && i === segments.length - 1;
      const answer = pending ? '' : answerText(segment.nodes);
      const time = segment.task ? timeAtSeq(view.frameTimes, segment.task.anchorSeq) : null;
      const { user, reply } = segmentMessages(view.childId, i, task, time, answer, t('childRunParentAgent'));
      return (
        <div key={segment.task?.key ?? `segment:${i}`}>
          {task !== '' && <MessageBubble message={user} variant="ai" isOwn isAgent actions={actions} />}
          <MessageBubble message={reply} variant="ai" isOwn isAgent nodes={segment.nodes} actions={answer !== '' ? actions : undefined} />
        </div>
      );
    });
  }
  const scrollable = view.status === 'ready' && hasRunContent(segments);

  return (
    // z-10 and BEFORE the panel's drag overlay in DOM order: the same layer
    // value, so the later drag highlight still paints over it.
    // WHY an opaque surface of the chat's own: the panel has none, it shows
    // its column's (chatSurface).
    <div data-testid="child-run-view" className={`absolute inset-0 z-10 flex flex-col ${chatSurface(chatMode)}`}>
      <ChatBar>
        <Button variant="primary" onClick={closeChildView}>
          <ArrowLeft size={13} />
          {t('childRunBack')}
        </Button>
        <span className="block min-w-0 text-sm font-medium text-text truncate">{t('childRunTitle', { name: view.name })}</span>
        {view.status === 'ready' && view.running && (
          // Still running: what is on screen is what the log held at load
          // time — said, never left to read as a finished run.
          <span data-testid="child-run-running" className="ml-auto shrink-0 flex items-center gap-1 text-ui-sm text-text-dim">
            <Loader2 size={12} className="animate-spin" />
            {t('childRunRunning')}
          </span>
        )}
      </ChatBar>
      {scrollable ? (
        <div className="chat-selection chat-scroll [overflow-anchor:none] flex-1 min-w-0 overflow-y-auto px-3">
          {/* WHY py-3 on the column: see MessageList — sticky code banners stick at the scroller's padding edge. */}
          <div className={`py-3 ${column ?? ''}`}>{body}</div>
        </div>
      ) : body}
      {scrollable && view.todos && view.todos.length > 0 && (
        <div className={`flex-shrink-0 px-3 pb-2${chatMode ? ' mx-auto w-full max-w-[var(--content-max-width)]' : ''}`}>
          <TodoDock todos={view.todos} />
        </div>
      )}
    </div>
  );
}

/** A state that fills the panel centred — a sentence, a retry, a spinner. */
function Centered({ children }: { children: ReactNode }) {
  return (
    <div className="flex-1 min-h-0 flex flex-col items-center justify-center gap-2 py-8 px-2 text-center">
      {children}
    </div>
  );
}
