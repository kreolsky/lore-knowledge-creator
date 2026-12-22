/** The per-frame arms of a harness turn — the LIVE-ONLY work beside the
 * assembler feed (rows, toasts, the title row, the context gauge). One
 * top-level function per frame type over a shared SinkCtx; createTurnSink
 * (streaming.ts) builds the ctx and dispatches by `event.type`. */
import type { ChatFile, ChatMessage } from '../../types';
import { useAppStore } from '../app-store';
import { t } from '../../i18n';
import type { ChatState, Set, StreamingState } from './types';
import { registerChatResetHandler } from './reset-registry';
import { resolveActivePath } from './tree';

/** A wire field is usable as display text only when it is a non-empty string —
 * the unguarded terminal frames render a fallback otherwise (see `error` /
 * `lore/halt`). */
export const isNonEmptyStr = (v: unknown): v is string =>
  typeof v === 'string' && v.length > 0;

/** A fresh, idle streaming-state object (no controller) for `sessionId`'s turn. */
export function emptyStreaming(sessionId: string): StreamingState {
  return { sessionId, messageId: null, controller: null };
}

/** The per-turn end facts, held on the harness REGISTRATION (not the slot):
 * a turn that ends while its chat is not shown has no slot to read them
 * from. `aborted` is stamped by stopGeneration before it aborts. */
export interface TurnEndFacts {
  aborted: boolean;
}

/** The per-turn facts the frame handlers close over. */
export interface TurnFramesCtx {
  sessionId: string;
  /** The registration's end facts (see TurnEndFacts). */
  end: TurnEndFacts;
}

/** The user bubble of a send that queued in dsh (no optimistic row): its
 * text, images and files, keyed by the browser-minted `user_msg_id`, taken by
 * the `ids` frame of its claim. In-memory — after a reload `ids` carries the
 * text and the row read brings the images and files. */
const queuedSends = new Map<string, { content: string; images?: string[]; files?: ChatFile[] }>();
registerChatResetHandler(() => queuedSends.clear());

export function rememberQueuedSend(
  userMsgId: string, content: string, images?: string[], files?: ChatFile[],
): void {
  queuedSends.set(userMsgId, { content, images, files });
}

export function forgetQueuedSend(userMsgId: string): void {
  queuedSends.delete(userMsgId);
}

/** The parent of a claimed user row: the chat's tail at claim — the last
 * assistant on the active path, the row itself left out (dsh serializes the
 * turns, and the backend mints the pair onto that same tail). */
function claimParent(messages: ChatMessage[]): string | null {
  const path = resolveActivePath(messages);
  for (let i = path.length - 1; i >= 0; i--) {
    if (path[i].role === 'assistant') return path[i].message_id;
  }
  return null;
}

/** What every arm closes over: the store, the turn's facts, and whether the
 * turn's chat is the SHOWN one (read at frame time — see createTurnSink). */
export interface SinkCtx {
  get: () => ChatState;
  set: Set;
  opts: TurnFramesCtx;
  isShown: () => boolean;
}

// WHY: each arm reads the fields of its own frame type; the shape guard for the
// fields a handler depends on is validateFrame (frame-validate.ts), so a per-arm
// union would restate those guards as types.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type FrameEv = any;

/** The turn warning's toast text by its `code` (the frame is
 * `{type: 'context_warning', code, id, detail}`). WHY per code: one text for
 * every code read "Some context documents failed to load" — a person would
 * read a failed or switched-off auto-recall as a document failure. A code this
 * client does not know keeps the generic text: the server may add codes. */
function contextWarningText(ev: { code?: unknown; detail?: unknown }): string {
  if (ev.code === 'persona_recall_failed') return t('chatRecallFailed');
  if (ev.code === 'persona_recall_budget' && isNonEmptyStr(ev.detail)) {
    return t('chatRecallOffNotice', { error: ev.detail });
  }
  // WHY every `persona_*` code with a detail: a persona-setting complaint names
  // the key and its fallback; the generic text would hide which key is wrong.
  if (typeof ev.code === 'string' && ev.code.startsWith('persona_') && isNonEmptyStr(ev.detail)) {
    return t('chatPersonaSettingNotice', { error: ev.detail });
  }
  return t('chatContextWarning');
}

/** The claimed user row: the optimistic row's (or the queued send's) own
 * text, images and files, re-parented onto the tail at claim. */
function claimedUserRow(ctx: SinkCtx, ev: FrameEv, existing: ChatMessage | undefined): ChatMessage {
  const userId: string = ev.user_message_id;
  const queued = queuedSends.get(userId);
  queuedSends.delete(userId);
  // ARCH: the `ids` event carries no author info, so the reconciled user
  // message would show "unknown" until reload. Stamp the current user's
  // id/name here too (mirrors insertOptimisticUser) — every claim in an
  // owner-only chat is the owner's.
  const currentUser = useAppStore.getState().currentUser;
  return {
    message_id: userId,
    chat_id: ctx.opts.sessionId,
    // The tail at claim, exactly as the backend mints it — also for an
    // optimistic row that a claim of another send overtook.
    parent_id: claimParent(ctx.get().messages.filter(m => m.message_id !== userId)),
    role: 'user',
    content: existing?.content ?? queued?.content ?? (isNonEmptyStr(ev.user_text) ? ev.user_text : ''),
    images: existing?.images ?? queued?.images,
    ...((existing?.files ?? queued?.files) ? { files: existing?.files ?? queued?.files } : {}),
    created_at: existing?.created_at ?? new Date().toISOString(),
    ...(currentUser ? { author_id: currentUser.user_id, author_name: currentUser.name } : {}),
  };
}

function onIds(ctx: SinkCtx, ev: FrameEv): void {
  // DISPLAY work: the rows land in the shown chat's buffer only. A turn
  // whose chat is not shown keeps running without rows here — the reload
  // replays them on return.
  if (!ctx.isShown()) return;
  const userId: string = ev.user_message_id;
  // INVARIANT: the user row is matched by the browser-minted user_msg_id,
  // never by "the send this registration was opened for". Why: dsh runs
  // the queue in order, so the claim a registration sees may be another
  // send's (a queued message of another tab ahead of an idle send judged
  // idle) — matching by id replaces only the row that IS this claim.
  const existing = ctx.get().messages.find(m => m.message_id === userId);
  const userMsg = claimedUserRow(ctx, ev, existing);
  const assistantMsg: ChatMessage = {
    message_id: ev.assistant_message_id,
    chat_id: ctx.opts.sessionId,
    parent_id: ev.user_message_id,
    role: 'assistant',
    content: '',
    created_at: new Date().toISOString(),
  };
  const baseMessages = existing
    ? ctx.get().messages.map(m => m.message_id === userId ? userMsg : m)
    : [...ctx.get().messages, userMsg];
  const newMessages = [...baseMessages, assistantMsg];
  // ARCH: no sibling selection is written —
  // a branch's rows are a linear chain and the freshest-lineage walk
  // picks the new pair on its own (they are the newest rows).
  ctx.set({
    messages: newMessages,
    streaming: {
      // Preserve the controller created at send time; reset the per-message
      // accumulators for the (possibly resumed) turn.
      ...(ctx.get().streaming ?? emptyStreaming(ctx.opts.sessionId)),
      sessionId: ctx.opts.sessionId,
      messageId: ev.assistant_message_id,
    },
  });
}
function onError(ctx: SinkCtx, ev: FrameEv): void {
  console.error('Chat stream error:', ev.message);
  // WHY: a trailing `error` frame that arrives
  // while the user has already pressed Stop is part of the deliberate
  // stop, not a failure — skip the end stamp, inline error + toast.
  // The stamp lives on the registration (stopGeneration set it before
  // aborting), so the check works even after the slot is long gone.
  // Mirrors the AbortError guard in messages-slice.handleSendError (no failure
  // badge / toast on a user-initiated stop). Why: the backend can emit an error
  // frame as the aborted turn winds down, and surfacing it would falsely report a
  // failure for an action the user chose.
  if (ctx.opts.end.aborted) return;
  // APPEND the error notice to the row's content rather than replacing it.
  // Why: an empty-completion error still has the partial work the agent did,
  // and a frameless row (and a reload, where content is the row's own)
  // renders the notice there.
  // INVARIANT: the notice never renders `undefined`. Why: this frame is
  // deliberately not shape-guarded — dropping it would lose the turn's
  // failure notice, a worse silence than the one a guard prevents. The
  // fallback is what makes passing it through degraded-but-HONEST rather
  // than degraded-but-garbled.
  const errMsg = `⚠ ${isNonEmptyStr(ev.message) ? ev.message : t('chatStreamFrameIncomplete')}`;
  // This is a BACKEND-minted frame, not a dsh event, so the assembler
  // builds no node for it — and an assembled turn renders its nodes
  // INSTEAD of `content`, which would leave the appended notice unread on
  // exactly the turns that have a timeline. It also covers a frame arriving
  // BEFORE `ids`, which has no row to write into and does NOT throw: the
  // stream completes normally, so runCompletion's catch never fires.
  // WHY: an `error` frame always reaches the user as a toast — it is the
  // one signal that does not depend on which branch the bubble took.
  useAppStore.getState().showToast(t('chatSendFailed'), 'error');
  // The content append is DISPLAY work — only the shown chat's row carries it.
  if (!ctx.isShown()) return;
  const mid = ctx.get().streaming?.messageId ?? null;
  ctx.set(s => ({
    messages: s.messages.map(m =>
      mid && m.message_id === mid ? { ...m, content: (m.content ?? '') + errMsg } : m,
    ),
  }));
}
// The dsh_event + lore/* frames have NO handler here: they are the
// assembler's input — the dispatch below feeds them to conversation-feed
// before consulting this table, and the components render the published
// nodes; what they announce rides as a dsh kind or a lore/* mint. What
// remains here is the LIVE-ONLY work beside the feed.
// The harness titler's revision: apply it to the chat-list row live (the
// list acceptance: "without a second request"). The plugin guards the
// empty/leak payloads at the source, so a frame that arrives carries a
// title worth showing; the user pin (title_user_set, set by the PATCH
// rename) still holds here. LIVE-only: a reload reads the title from the
// row the backend write landed on. It mints no step — the reducer has no
// arm for the type, which is the same nothing a reload replays.
function onSessionTitle(ctx: SinkCtx, ev: FrameEv): void {
  const title = typeof ev.title === 'string' ? ev.title : '';
  if (!title) return;
  ctx.set(s => ({
    sessions: s.sessions.map(ss =>
      ss.session_id === ctx.opts.sessionId && !ss.title_user_set
        ? { ...ss, title }
        : ss,
    ),
  }));
}
function onContextWarning(_ctx: SinkCtx, ev: FrameEv): void { useAppStore.getState().showToast(contextWarningText(ev), 'warning'); }
// The turn's text, as the BACKEND accumulated it (driver_frames: the row's
// `content` column is ours, the dsh log holds the trace). The bubble renders
// the assembler's nodes, so this is not what draws the reply — it is what
// the chat-list preview, a copy action and a frameless fallback read, and
// without it they stay empty until a reload re-fetches the row.
function onDone(ctx: SinkCtx, ev: FrameEv): void {
  if (!ctx.isShown()) return;
  const mid = ctx.get().streaming?.messageId ?? null;
  if (!mid || !isNonEmptyStr(ev.content)) return;
  const content = ev.content as string;
  ctx.set(s => ({
    messages: s.messages.map(m => (m.message_id === mid ? { ...m, content } : m)),
  }));
}
// The compaction mint OUTCOME rides the timeline as `lore/compaction-mint`
// (the frame is ALSO fed to the assembler — the dispatch below does both).
// The toast is LIVE-only beside the feed (a reload shows the minted card,
// and re-toasting it would lie about when the summarize happened).
function onCompactionMint(ctx: SinkCtx, ev: FrameEv): void {
  const { showToast } = useAppStore.getState();
  if (ev.data?.mintFailed === true) {
    showToast(t('chatCompactionArchiveFailed'), 'warning');
    return;
  }
  showToast(t('chatContextSummarized'), 'info');
}
// Per-turn context occupation: one update per turn (not per token) onto the
// ACTIVE session row in sessions[] — the gauge is session-bound (above the
// input), and a reload rehydrates the used figure from the persisted row.
// ev.cap becomes the row's LIVE context_window: the frame's denominator is
// the harness projection + threaded window (the model's real context
// length), so it self-corrects a stale /models fallback on every turn.
function onContextUsage(ctx: SinkCtx, ev: FrameEv): void {
  ctx.set(s => ({
    sessions: s.sessions.map(ss =>
      ss.session_id === ctx.opts.sessionId
        ? { ...ss, context_tokens_used: ev.used, context_window: ev.cap }
        : ss,
    ),
  }));
}

/** Frame handler map: the per-event-type logic lives in ONE record instead of
 * a long if/else chain, dispatched by `event.type` in createTurnSink.
 * Per-token batching is the FEED's job (conversation-feed coalesces its
 * publications per animation frame), so no delta accumulator lives here. */
export const TURN_FRAME_HANDLERS: Record<string, (ctx: SinkCtx, ev: FrameEv) => void> = {
  ids: onIds,
  error: onError,
  session_title: onSessionTitle,
  context_warning: onContextWarning,
  done: onDone,
  'lore/compaction-mint': onCompactionMint,
  context_usage: onContextUsage,
};
