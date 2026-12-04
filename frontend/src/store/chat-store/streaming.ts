/** Chat turn transport + flushStreaming reducer.
 *
 * ONE transport: the turn is DRIVER-owned — POST /completions answers JSON
 * and the frames arrive as project-WS chat_frame envelopes, dispatched
 * through createTurnSink into the frame handlers + the assembler feed. */
import type { ChatFile, ChatMemoryRecord, ChatMessage, ChatRecallRecord, ChatSession } from '../../types';
import { apiClient } from '../../api/client';
import { useAppStore } from '../app-store';
import { t } from '../../i18n';
import type { ChatState, Set, StreamingState } from './types';
import { validateFrame, type Frame } from './frame-validate';
import { registerChatResetHandler } from './reset-registry';
import { playNotifySound } from '../../utils/notify-sound';
import {
  isFeedFrame, feedFrame, beginTurn, endTurn, adoptStreamBaseline,
} from './conversation-feed';
import { applyInboxFrame, applyRunningStatus } from './inbox-slice';
import { applySessionParentFrame } from './session-parent';
import { resolveActivePath } from './tree';

/** A wire field is usable as display text only when it is a non-empty string —
 * the unguarded terminal frames render a fallback otherwise (see `error` /
 * `lore/halt`). */
const isNonEmptyStr = (v: unknown): v is string =>
  typeof v === 'string' && v.length > 0;

/** A fresh, idle streaming-state object (no controller) for `sessionId`'s turn. */
export function emptyStreaming(sessionId: string): StreamingState {
  return { sessionId, messageId: null, content: '', controller: null };
}

/** Finalize streaming.content into the message, clear state. */
export function flushStreaming(s: ChatState): Partial<ChatState> {
  const st = s.streaming;
  if (!st) return { streaming: null };
  const result: Partial<ChatState> = { streaming: null };
  if (st.messageId && st.content) {
    result.messages = s.messages.map(m => {
      if (m.message_id !== st.messageId) return m;
      const next = { ...m };
      if (st.content) next.content = st.content;
      return next;
    });
  }
  return result;
}

// ─── the ONE per-frame reducer ───────────────────────────────────────────────
//
// ARCH: a held mutating call parks the ask IN THE DRIVER — the card is the
// assembler's `lore/verdict-ask` node, the answer is POST /api/chat/verdicts,
// and the card settles on the held call's tool/result frame. There is no
// `paused` event and no resume: the driver owns the turn until its terminal
// frame.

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

function createTurnSink(
  get: () => ChatState,
  set: Set,
  ctx: TurnFramesCtx,
): { frame: (ev: Frame) => void; accept: (obj: unknown) => Frame | null; warnMalformed: (e: unknown) => void } {
  const opts = ctx;
  let warnedMalformed = false;  // one-shot per stream (see the drop site below)

  // DISPLAY work (the assembler feed, the messages buffer, the slot) belongs
  // to the SHOWN chat only — read at frame time, so a turn that outlives its
  // chat being shown stops touching the display the instant the user leaves.
  // ROW work (session_title, context_usage) and end-fact stamping key on
  // opts.sessionId and run always.
  const isShown = (): boolean => get().activeSessionId === opts.sessionId;

  const warnMalformed = (e: unknown): void => {
    console.warn('Malformed chat frame:', e);
    // WHY: a malformed KNOWN frame (or an unparseable line) is a protocol
    // breach, not forward-compat garbage — dropping it silently could lose a
    // card (no-silent-degradation); surface once per turn, never per frame.
    if (!warnedMalformed) {
      warnedMalformed = true;
      useAppStore.getState().showToast(t('chatStreamDegraded'), 'warning');
    }
  };

  // Frame handler map: the per-event-type logic lives in ONE record instead of a
  // long if/else chain. The handlers are dispatched by `event.type` below. Per-token batching is the FEED's job
  // now (conversation-feed coalesces its publications per animation frame), so
  // no delta accumulator lives here.

  const handlers: Record<string, (ev: any) => void> = {
    ids(ev) {
      // DISPLAY work: the rows land in the shown chat's buffer only. A turn
      // whose chat is not shown keeps running without rows here — the reload
      // replays them on return.
      if (!isShown()) return;
      const userId: string = ev.user_message_id;
      // INVARIANT: the user row is matched by the browser-minted user_msg_id,
      // never by "the send this registration was opened for". Why: dsh runs
      // the queue in order, so the claim a registration sees may be another
      // send's (a queued message of another tab ahead of an idle send judged
      // idle) — matching by id replaces only the row that IS this claim.
      const existing = get().messages.find(m => m.message_id === userId);
      const queued = queuedSends.get(userId);
      queuedSends.delete(userId);
      // ARCH: the `ids` event carries no author info, so the reconciled user
      // message would show "unknown" until reload. Stamp the current user's
      // id/name here too (mirrors insertOptimisticUser) — every claim in an
      // owner-only chat is the owner's.
      const currentUser = useAppStore.getState().currentUser;
      const userMsg: ChatMessage = {
        message_id: userId,
        chat_id: opts.sessionId,
        // The tail at claim, exactly as the backend mints it — also for an
        // optimistic row that a claim of another send overtook.
        parent_id: claimParent(get().messages.filter(m => m.message_id !== userId)),
        role: 'user',
        content: existing?.content ?? queued?.content ?? (isNonEmptyStr(ev.user_text) ? ev.user_text : ''),
        images: existing?.images ?? queued?.images,
        ...((existing?.files ?? queued?.files) ? { files: existing?.files ?? queued?.files } : {}),
        created_at: existing?.created_at ?? new Date().toISOString(),
        ...(currentUser ? { author_id: currentUser.user_id, author_name: currentUser.name } : {}),
      };
      const assistantMsg: ChatMessage = {
        message_id: ev.assistant_message_id,
        chat_id: opts.sessionId,
        parent_id: ev.user_message_id,
        role: 'assistant',
        content: '',
        created_at: new Date().toISOString(),
      };
      const baseMessages = existing
        ? get().messages.map(m => m.message_id === userId ? userMsg : m)
        : [...get().messages, userMsg];
      const newMessages = [...baseMessages, assistantMsg];
      // ARCH: no sibling selection is written —
      // a branch's rows are a linear chain and the freshest-lineage walk
      // picks the new pair on its own (they are the newest rows).
      set({
        messages: newMessages,
        streaming: {
          // Preserve the controller created at send time; reset the per-message
          // accumulators for the (possibly resumed) turn.
          ...(get().streaming ?? emptyStreaming(opts.sessionId)),
          sessionId: opts.sessionId,
          messageId: ev.assistant_message_id,
        },
      });
    },
    error(ev) {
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
      if (ctx.end.aborted) return;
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
      if (!isShown()) return;
      const mid = get().streaming?.messageId ?? null;
      set(s => ({
        messages: s.messages.map(m =>
          mid && m.message_id === mid ? { ...m, content: (m.content ?? '') + errMsg } : m,
        ),
      }));
    },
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
    session_title(ev) {
      const title = typeof ev.title === 'string' ? ev.title : '';
      if (!title) return;
      set(s => ({
        sessions: s.sessions.map(ss =>
          ss.session_id === opts.sessionId && !ss.title_user_set
            ? { ...ss, title }
            : ss,
        ),
      }));
    },
    context_warning(ev) { useAppStore.getState().showToast(contextWarningText(ev), 'warning'); },
    // A live harness signal with no dedicated UI. `model_update` is persisted on
    // the message by the backend reducer, so the frontend renders it from the row
    // on reload; the seat here is documentation, not a guard — a type with NO
    // handler is ignored just as silently (see the dispatch below).
    model_update() { /* persisted server-side; no live UI yet */ },
    // The turn's text, as the BACKEND accumulated it (driver_frames: the row's
    // `content` column is ours, the dsh log holds the trace). The bubble renders
    // the assembler's nodes, so this is not what draws the reply — it is what
    // the chat-list preview, a copy action and a frameless fallback read, and
    // without it they stay empty until a reload re-fetches the row.
    done(ev) {
      if (!isShown()) return;
      const mid = get().streaming?.messageId ?? null;
      if (!mid || !isNonEmptyStr(ev.content)) return;
      const content = ev.content as string;
      set(s => ({
        messages: s.messages.map(m => (m.message_id === mid ? { ...m, content } : m)),
      }));
    },
    // The compaction mint OUTCOME rides the timeline as `lore/compaction-mint`
    // (the frame is ALSO fed to the assembler — the dispatch below does both).
    // The toast is LIVE-only beside the feed (a reload shows the minted card,
    // and re-toasting it would lie about when the summarize happened).
    'lore/compaction-mint'(ev) {
      const { showToast } = useAppStore.getState();
      if (ev.data?.mintFailed === true) {
        showToast(t('chatCompactionArchiveFailed'), 'warning');
        return;
      }
      showToast(t('chatContextSummarized'), 'info');
    },
    // Per-turn context occupation: one update per turn (not per token) onto the
    // ACTIVE session row in sessions[] — the gauge is session-bound (above the
    // input), and a reload rehydrates the used figure from the persisted row.
    // ev.cap becomes the row's LIVE context_window: the frame's denominator is
    // the harness projection + threaded window (the model's real context
    // length), so it self-corrects a stale /models fallback on every turn.
    context_usage(ev) {
      set(s => ({
        sessions: s.sessions.map(ss =>
          ss.session_id === opts.sessionId
            ? { ...ss, context_tokens_used: ev.used, context_window: ev.cap }
            : ss,
        ),
      }));
    },
  };

  const frame = (event: Frame): void => {
    // The feed FIRST: a verbatim dsh event or a lore mint is the
    // assembler's input (the components render its published nodes); the
    // handler table below is the LIVE-ONLY work beside the feed (toasts,
    // the title row, the context gauge). A feed frame may also carry an
    // arm (lore/compaction-mint's toast). The engine renders the SHOWN
    // chat only — a frame for a chat that is not shown never reaches it
    // (the return path is the reload's replay), so it cannot reset the
    // engine out from under the displayed timeline.
    if (isFeedFrame(event) && isShown()) feedFrame(event as Record<string, unknown>, opts.sessionId, set);
    // Handler exceptions are NOT protocol breaches — they propagate to the
    // transport's own error path (the dispatch loop's catch; the WS dispatch
    // lets them throw into the socket handler's console.warn).
    const handler = handlers[event.type];
    if (handler) handler(event);
  };

  const accept = (obj: unknown): Frame | null => {
    let event: Frame | null;
    try {
      event = validateFrame(obj);
    } catch (e) {
      warnMalformed(e);
      return null;
    }
    if (!event) {
      warnMalformed(obj);
      return null;
    }
    frame(event);
    return event;
  };

  return { frame, accept, warnMalformed };
}

// ─── the transport ───────────────────────────────────────────────────────────
//
// ARCH: every chat session's turn is DRIVER-owned. The POST
// /completions answers JSON {accepted, …} and returns while the turn runs; the
// frames ride the PROJECT lifecycle WS as `{type:'chat_frame', session_id,
// frame}` (SYSTEM: chat-fanout) and enter through dispatchChatFrame — the SAME
// sink, the same assembler, the same handlers. streamCompletion
// for a harness session resolves only when the turn ENDS: the terminal frame
// (`turn_closed` — the ONLY terminal; the plugin pushes it after the turn's
// last mapped frame, the replay carries it for a session with no registered
// turn, the channel mints it on a deadline breach, the setup-failure tail
// carries it after `error`) settles it, so
// runCompletion's catch/finally see the turn's lifecycle end (the
// transport terminal), not the POST's return. `done` is a CONTENT frame — the
// backend's text fold for the row.
//
// The registration is per CHAT session id (the WS envelope's session_id — the
// fan-out keys it by the chat id even for continuation chats). It is opened by
// an idle send (before its POST), by the reload's adoption of an open turn,
// and by an `ids` frame of the ACTIVE chat that finds none — the claim of a
// queued message (dsh runs the queue turn after turn; each claim opens with
// `ids`). Other frames for a session with NO registration are ignored
// (another chat's turn returns through the reload).

interface _HarnessTurn {
  sink: ReturnType<typeof createTurnSink>;
  settled: boolean;
  settle: () => void;
  /** The turn's end facts (see TurnEndFacts) — shared by reference with the
   * sink that stamps them and stopGeneration that aborts them. */
  end: TurnEndFacts;
  /** The assistant row the turn writes — from its `ids` frame (or the open
   * row it was adopted on), recorded whether or not the chat is shown, so a
   * return seats the slot before the reload lands. */
  messageId: string | null;
}

const harnessTurns = new Map<string, _HarnessTurn>();
/** Sessions already warned for a malformed DETACHED lore frame (the no-turn
 *  arm of dispatchChatFrame) — one chatStreamDegraded per session until chat
 *  reset, the same one-shot discipline as the turn sink's warnMalformed. */
const noTurnWarnedSessions = new Set<string>();

/** Whether THIS tab holds an open harness turn registration for the session —
 * the browser-WS-gap resync's trigger (a reconnect reloads the session when
 * this is true: frames lost in the socket gap recover through the reload's
 * replay + re-adoption), and one clause of sendMessage's busy test (the
 * return window: the slot is null, the registration still open). */
export function hasOpenHarnessTurn(sessionId: string): boolean {
  return harnessTurns.has(sessionId);
}

/** The slot for a chat being opened: seated at once from its open
 * registration (Stop and the busy composer show before the reload lands —
 * a send in that window queues in dsh, see sendMessage), null when the chat
 * has no open turn in this tab. The reload's adoption re-seats it on the
 * open row. */
export function registeredTurnSlot(sessionId: string): StreamingState | null {
  const turn = harnessTurns.get(sessionId);
  if (!turn) return null;
  return { ...emptyStreaming(sessionId), controller: new AbortController(), messageId: turn.messageId };
}

/** Stop's stamp: the ACTIVE chat's registration is marked aborted BEFORE the
 * controller aborts — the end facts live on the registration (a turn that
 * ends while its chat is not shown has no slot to read), and a trailing
 * `error` frame of the deliberate stop must not surface as a failure. */
export function markHarnessTurnAborted(sessionId: string): void {
  const turn = harnessTurns.get(sessionId);
  if (turn) turn.end.aborted = true;
}

/**
 * Reload-mid-turn ADOPTION.
 *
 * The messages GET marks the row whose turn is still open (`open_turn`,
 * backend _mark_open_turn). For a harness session the reload ADOPTS that
 * turn: the streaming slot re-seats on the open row (it
 * renders streaming, never a settled partial that flips on the next frame)
 * and the WS registration exists, so live frames CONTINUE into the same
 * assembler window the reload just rebuilt.
 *
 * The browser-WS-gap twins ride the same entry point (a reconnect re-runs
 * loadMessages → this):
 * - an EXISTING registration is KEPT — its settle promise is awaited by this
 *   tab's runCompletion, and replacing it would hang that await forever;
 * - a reload that shows the turn ENDED (no open mark) while a registration
 *   still waits closes it: the terminal frame died with the socket, and
 *   nothing else will ever settle it.
 */
export function adoptOpenTurn(
  get: () => ChatState,
  set: Set,
  sessionId: string,
  rows: ReadonlyArray<{
    message_id?: string; open_turn?: boolean; assistant_stream?: unknown;
  }>,
): void {
  const reg = harnessTurns.get(sessionId);
  const open = rows.find(r => r.open_turn === true);
  if (!open || typeof open.message_id !== 'string' || !open.message_id) {
    if (reg && !reg.settled) {
      // The turn ended inside our gap: close what the lost terminal cannot.
      // (No registration + no open row: nothing to do — plain reload.)
      if (get().activeSessionId === sessionId) {
        endTurn(sessionId, get().streaming?.messageId ?? null, set);
        set(flushStreaming);
      }
      harnessTurns.delete(sessionId);
      reg.settled = true;
      reg.settle();
    }
    return;
  }
  // Seat the slot with a controller: Stop on an adopted turn routes through
  // stopGeneration's cancel POST exactly like a live one.
  set({ streaming: { ...emptyStreaming(sessionId), controller: new AbortController(), messageId: open.message_id } });
  // The boundary is the OPEN window's min (replaceWindowFromRows just
  // published it) — the whole open turn renders in the streaming slot.
  beginTurn(sessionId, set, get().turnRanges[open.message_id]?.min);
  // The reload's streamed text: the open row carries the plugin's fold of the
  // live stream (`assistant_stream`) — seat the attempt and replay its
  // compact records so the already-streamed text is on screen immediately;
  // the next live chunk continues the same band series.
  if (open.assistant_stream !== undefined) {
    adoptStreamBaseline(open.assistant_stream, sessionId, set);
  }
  if (!reg) registerUnawaitedTurn(get, set, sessionId, open.message_id);
}

/** A registration nobody awaits — an adopted open turn, or a claimed queued
 * message. It still carries a settle so the terminal path stays uniform. */
function registerUnawaitedTurn(get: () => ChatState, set: Set, sessionId: string, messageId: string | null): _HarnessTurn {
  const end: TurnEndFacts = { aborted: false };
  const turn: _HarnessTurn = {
    sink: createTurnSink(get, set, { sessionId, end }),
    settled: false,
    settle: () => {},
    end,
    messageId,
  };
  harnessTurns.set(sessionId, turn);
  return turn;
}

/** The claim of a queued message in the ACTIVE chat — its `ids` found no
 * registration: seat the slot (Stop, the busy composer, the streaming row)
 * and the assembler boundary exactly as a send does, then register. */
function openClaimedTurn(get: () => ChatState, set: Set, sessionId: string): _HarnessTurn {
  if (!get().streaming) {
    set({ streaming: { ...emptyStreaming(sessionId), controller: new AbortController() } });
  }
  beginTurn(sessionId, set);
  return registerUnawaitedTurn(get, set, sessionId, null);
}

/** The frame type that ENDS a turn on the WS transport: `turn_closed` —
 * pushed by the plugin after the turn's last mapped frame (graceful and
 * errored ends), carried by the replay for a session with no registered
 * driver-owned turn (a resync gap re-delivers it — a duplicate after a
 * delivered live push reaches a registration that no longer exists and
 * drops, see streaming.turn-terminal.test.ts), minted by the channel on a
 * deadline breach, and emitted as the setup-failure tail (error +
 * turn_closed).
 * `done` is NOT in the set: it is a content frame — the backend's text fold
 * for the row.
 * INVARIANT: `turn_closed` closes the registration, and the NEXT turn's
 * `ids` opens a fresh one. Why: the plugin pushes `turn_closed` per claimed
 * turn before dsh claims the next queued message, so a queue of N renders as
 * N consecutive registrations — a `done`-terminal would close the turn while
 * its last frames still stream. */
const TERMINAL_FRAME_TYPES: ReadonlySet<string> = new Set(['turn_closed']);

/** One project-WS chat_frame envelope, dispatched into the open harness turn.
 * Project-connection stays transport-dumb: this is the store-side sink. */
export function dispatchChatFrame(
  get: () => ChatState,
  set: Set,
  sessionId: string,
  frame: unknown,
): void {
  const raw = frame as { type?: unknown; assistant_message_id?: unknown; chat_id?: unknown } | null;
  // The per-session running set folds for ANY chat (the chat list marks the
  // working chats); the queue and the status below stay the ACTIVE chat's —
  // folded whether or not a turn is registered (a splice lands between turns too).
  if (raw?.type === 'dsh_status') applyRunningStatus(get, set, sessionId, frame);
  // ARCH: a reparent is a ROW fact of the chat list, not of a turn — the server
  // pushes `session_parent` for ANY of the user's chats (the agent's move_chat,
  // the header picker in another tab), so it folds HERE, ahead of the no-turn
  // drop below: an arm in a turn's row-work table would miss a moved chat that
  // is not running in THIS tab. LIVE-only — a reload reads the row.
  if (raw?.type === 'session_parent') { applySessionParentFrame(set, frame); return; }
  if (sessionId === get().activeSessionId) applyInboxFrame(set, frame);
  let turn = harnessTurns.get(sessionId);
  // WHY chat_id: every chat on one driver session (a compaction source and
  // its continuation) receives that session's frames, but a claim's pair is
  // minted into ONE chat — only that chat renders the claimed turn.
  if (!turn && raw?.type === 'ids' && sessionId === get().activeSessionId && raw.chat_id === sessionId) {
    turn = openClaimedTurn(get, set, sessionId);
  }
  if (!turn) {
    // No registration: another tab's turn, a reload that adopted nothing —
    // or a DETACHED RUN. Its facts ride the chat channel as lore/image-gen
    // frames with no open turn; one for the ACTIVE session feeds the
    // assembler (the card renders live), everything else keeps dropping (a
    // non-active session shows its card on return through the reload).
    // WHY lore/image-gen only: the other lore kinds (verdict-ask, halt,
    // compaction-mint) belong to a TURN — a tab already open on the chat has
    // no registration while another tab runs one (adoption is on
    // loadMessages), and feeding them here renders orphan cards without it.
    if (sessionId !== get().activeSessionId) return;
    if ((frame as { type?: unknown } | null)?.type !== 'lore/image-gen') return;
    const validated = validateFrame(frame);
    if (!validated) {
      console.warn('Chat frame handler failed: malformed lore frame', frame);
      // WHY once per session: a detached run has no turn state to hang a
      // one-shot on, and a burst of bad frames must not toast per frame.
      // Cleared with the module's other per-session state on chat reset.
      // (Today the lore/image-gen type carries no GUARD, so this arm fires
      // only once a guard exists — kept loud for that day rather than dropped.)
      if (!noTurnWarnedSessions.has(sessionId)) {
        noTurnWarnedSessions.add(sessionId);
        useAppStore.getState().showToast(t('chatStreamDegraded'), 'warning');
      }
      return;
    }
    feedFrame(validated, sessionId, set);
    return;
  }
  if (raw?.type === 'ids' && isNonEmptyStr(raw.assistant_message_id)) {
    turn.messageId = raw.assistant_message_id;
  }
  let event: Frame | null = null;
  try {
    event = turn.sink.accept(frame);
  } catch (e) {
    // WHY: a handler exception must not kill the socket's dispatch loop — mirror
    // dispatch loop's catch (which surfaces through runCompletion) with a
    // loud console line; the terminal frame still closes the turn.
    console.error('Chat frame handler failed:', e);
    // Surface ONCE per turn through the sink's own one-shot — the user sees
    // the same chatStreamDegraded toast a malformed frame raises, while the
    // loop keeps dispatching.
    turn.sink.warnMalformed(e);
  }
  // WHY registered turns only: every tab of the user receives the frames, but only
  // the tab that owns the turn chimes — one sound per turn, not one per open tab.
  if (raw?.type === 'lore/verdict-ask') playNotifySound();
  if (event && TERMINAL_FRAME_TYPES.has(event.type)) {
    // A deliberate Stop is the user's own act — nothing to announce. A non-empty
    // queue means dsh claims the next message right after this frame (see the
    // turn_closed INVARIANT above), so the agent is not done yet — chime on the last.
    // WHY active chat only: the queue fold exists for the shown chat alone; a turn
    // of a chat the user left chimes on every close.
    const moreQueued = sessionId === get().activeSessionId && get().inboxQueue.length > 0;
    if (!turn.end.aborted && !moreQueued) playNotifySound();
    // The turn's transport end. The DISPLAY half — binding the fed nodes to
    // the streaming row, flushing the slot — belongs to the SHOWN chat only:
    // endTurn's ensureEngine would reset the module engine off whichever chat
    // is displayed, and the slot of another chat is never this terminal's to
    // flush. A turn that ends while its chat is not shown settles through
    // here and re-seats from the reload on return.
    if (get().activeSessionId === sessionId) {
      endTurn(sessionId, get().streaming?.messageId ?? null, set);
      set(flushStreaming);
    }
    harnessTurns.delete(sessionId);
    turn.settled = true;
    turn.settle();
  }
}

/** The send's turn options: the POST body, the abort signal, and the
 * reply's dsh message id handed back (the chip of an idle send is hidden by
 * it — QueuedChips). */
interface CompletionOpts {
  sessionId: string;
  body: Record<string, unknown>;
  signal: AbortSignal;
  onAccepted?: (messageId: string) => void;
}

/** The turn warning's toast text by its `code` (the frame is
 * `{type: 'context_warning', code, id, detail}`). WHY per code: one text for
 * every code read "Some context documents failed to load" — a person would
 * read a failed or switched-off auto-recall as a document failure. A code this
 * client does not know keeps the generic text: the server may add codes. */
export function contextWarningText(ev: { code?: unknown; detail?: unknown }): string {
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

/** The send reply's `memory` and `recall` (the row's records after the turn)
 * onto the session row — the header's brain and the list's memory and recall
 * rows read them. A reply without a key (an older server) changes nothing. */
export function applyReplyRecords(set: Set, sessionId: string, reply: unknown): void {
  const records = replyRecords(reply);
  if (!records) return;
  set(s => ({
    sessions: s.sessions.map(ss => (ss.session_id === sessionId ? { ...ss, ...records } : ss)),
  }));
}

function replyRecords(reply: unknown): Pick<ChatSession, 'memory' | 'recall'> | null {
  if (!reply || typeof reply !== 'object') return null;
  const out: Pick<ChatSession, 'memory' | 'recall'> = {};
  if ('memory' in reply) out.memory = (reply as { memory?: ChatMemoryRecord | null }).memory;
  if ('recall' in reply) out.recall = (reply as { recall?: ChatRecallRecord | null }).recall;
  return Object.keys(out).length ? out : null;
}

async function _harnessCompletion(
  get: () => ChatState,
  set: Set,
  opts: CompletionOpts,
): Promise<void> {
  const { sessionId } = opts;
  const endpoint = `/chat/sessions/${sessionId}/completions`;
  let resolveEnd!: () => void;
  const turnEnded = new Promise<void>(r => { resolveEnd = r; });
  const end: TurnEndFacts = { aborted: false };
  const turn: _HarnessTurn = {
    sink: createTurnSink(get, set, { sessionId, end }),
    settled: false,
    settle: () => resolveEnd(),
    end,
    messageId: null,
  };
  // Seat the assembler BEFORE the POST: dsh claims an idle send at once, so
  // its `ids` can beat the HTTP response — the registration and the boundary
  // must both stand first. The streaming slot itself was claimed by
  // runCompletion before this call, so the ids handler finds the controller
  // waiting.
  beginTurn(sessionId, set);
  harnessTurns.set(sessionId, turn);
  try {
    const reply = await apiClient.post(endpoint, opts.body, { signal: opts.signal });
    if (isNonEmptyStr(reply?.message_id)) opts.onAccepted?.(reply.message_id);
    applyReplyRecords(set, sessionId, reply);
  } catch (e) {
    if (turn.settled) return;
    // Nothing was queued (a refused send emits no frames — the HTTP status
    // is the signal): un-register, and let runCompletion's catch surface it.
    // The assembler window binds only for the chat it renders — endTurn for
    // a chat that is not shown would reset the module engine off the
    // displayed timeline.
    if (harnessTurns.get(sessionId) === turn) harnessTurns.delete(sessionId);
    if (get().activeSessionId === sessionId) {
      endTurn(sessionId, get().streaming?.messageId ?? null, set);
    }
    throw e;
  }
  await turnEnded;
}

/** Start a /completions turn, mutating store state via set/get.
 * The POST returns while the turn runs; the frames (and the turn's end)
 * arrive as chat_frame envelopes through the registration above. */
export async function streamCompletion(
  get: () => ChatState,
  set: Set,
  opts: CompletionOpts,
): Promise<void> {
  await _harnessCompletion(get, set, opts);
}

// Chat reset (project switch / logout): settle every pending harness turn so
// no runCompletion stays suspended on a turn whose frames will never come,
// then drop the registrations (late frames find no sink — see dispatch).
registerChatResetHandler(() => {
  for (const turn of harnessTurns.values()) {
    turn.settled = true;
    turn.settle();
  }
  harnessTurns.clear();
  noTurnWarnedSessions.clear();
});
