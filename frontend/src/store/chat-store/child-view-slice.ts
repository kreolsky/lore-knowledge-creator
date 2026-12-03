/** The read-only view of a subagent child's own run — a SECOND feed instance
 * over the child's replayed log.
 *
 * // ARCH: the child's feed is this module's own instance of the factory the
 * //   parent chat's exports drive (conversation-feed.ts createFeed), never
 * //   the parent's engine: a child's seq space overlaps its parent's and its
 * //   frames must never enter the parent's assembler (map.ts's child-session
 * //   note). Its publication lands in the store's `childView` slot only, in
 * //   the load's own write — a reply that outlived its view (a late reply
 * //   after "back" or after another child opened) is dropped, never written
 * //   over a newer view. The view's lifetime is its owner's: "back" drops
 * //   it, the chat reset drops it with the store, and a session switch drops
 * //   it because the plate it was opened from belongs to the chat left
 * //   behind (chat-store.ts's ownership watcher).
 * //   No live stream: the run loads on open and reloads when the child's
 * //   `subagent-settled` notice reaches the parent (ChildRunView watches the
 * //   parent's published nodes for it).
 */
import { apiClient, HttpError } from '../../api/client';
import { createFeed, type FeedPublication } from './conversation-feed';
import { registerChatResetHandler } from './reset-registry';
import type { ChildViewState, ChatState, Set, Get } from './types';

/** The child's feed — module-level like the parent's, owned by this module.
 * Dropped on "back" and on the chat reset (the registry handler: a logout
 * must not keep the prior user's child run in memory). */
const childFeed = createFeed();

/** The load counter: a reply that outlived the load that superseded it (a
 * refresh, "back", another child opened, a reset) belongs to nobody. */
let loadSeq = 0;

registerChatResetHandler(() => {
  childFeed.reset();
  loadSeq += 1;
});

/** One replayed turn off the wire — the driver's ReplayedTurn (entries.ts):
 * `frames` is the turn's relay-frame list; `end_seq` is absent while the turn
 * is still open. */
interface ReplayedTurn {
  frames?: unknown;
  end_seq?: unknown;
}

type ChildViewSlice = Pick<
  ChatState,
  'openChildView' | 'closeChildView' | 'refreshChildView'
>;

/** `[seq, time]` of the replayed frames that carry both (dsh stamps every log
 * event with epoch ms; the relay carries it as the frame's `time`), by seq. */
function frameTimesOf(turns: readonly ReplayedTurn[]): Array<[number, number]> {
  const out: Array<[number, number]> = [];
  for (const turn of turns) {
    if (!Array.isArray(turn.frames)) continue;
    for (const frame of turn.frames) {
      const { seq, time } = (frame ?? {}) as { seq?: unknown; time?: unknown };
      if (typeof seq === 'number' && typeof time === 'number') out.push([seq, time]);
    }
  }
  return out.sort((a, b) => a[0] - b[0]);
}

/** The failed load's reason as the view shows it: the HTTP error's detail (the
 * backend's own sentence for a 503), else the error's message. */
function loadErrorText(e: unknown): string {
  if (e instanceof HttpError) return e.detail || e.message;
  if (e instanceof Error) return e.message;
  return String(e);
}

export function createChildViewSlice(set: Set, get: Get): ChildViewSlice {
  /** Read the child's log through the backend's relay (GET …/children/{id}
   * /entries — the driver proves the child is cataloged in THIS parent's
   * log) and re-window the child feed with its turns. Rows without a
   * `message_id` bind no turn range and contribute their frames, which is
   * all the view needs: it renders the whole conversation, no per-row
   * placement. A child whose last turn is open is still RUNNING — the view
   * says so and reloads on the settle notice. */
  async function load(childId: string): Promise<void> {
    const sessionId = get().activeSessionId;
    const before = get().childView;
    if (!sessionId || !before || before.childId !== childId) return;
    const seq = ++loadSeq;
    // The view this reply may still write to: the same load, the same open child.
    const open = (): ChildViewState | null => {
      const now = get().childView;
      return seq === loadSeq && now?.childId === childId ? now : null;
    };
    try {
      const reply = await apiClient.get(
        `/chat/sessions/${sessionId}/children/${childId}/entries`,
      );
      const view = open();
      if (!view) return;
      const turns: ReplayedTurn[] = Array.isArray(reply?.turns) ? reply.turns : [];
      // The feed publishes into a local patch; the ONE store write below lands
      // the publication and the status together.
      let patch: FeedPublication = {};
      childFeed.replaceWindowFromRows(
        turns.map(turn => ({ frames: turn.frames })),
        childId,
        p => { patch = p; },
      );
      set({
        childView: {
          ...view,
          conversation: patch.conversation ?? [],
          frameTimes: frameTimesOf(turns),
          todos: patch.todos ?? null,
          status: 'ready',
          running: turns.length > 0 && turns[turns.length - 1].end_seq === undefined,
          error: null,
        },
      });
    } catch (e) {
      const view = open();
      if (!view) return;
      // 410: the child ran, but its log is gone (dsh retention) — the explicit
      // "run unavailable", never an empty run. Every other failure is an error
      // with a retry (the driver down answers 503; a refused socket throws a
      // TypeError) — never a blank view either.
      if (e instanceof HttpError && e.status === 410) {
        set({ childView: { ...view, status: 'unavailable', running: false, error: null } });
        return;
      }
      set({ childView: { ...view, status: 'error', running: false, error: loadErrorText(e) } });
    }
  }

  return {
    openChildView(childId, name) {
      set({
        childView: {
          childId, name, status: 'loading', running: false,
          conversation: [], frameTimes: [], todos: null, error: null,
        },
      });
      void load(childId);
    },

    closeChildView() {
      // A load in flight belongs to the view being closed.
      loadSeq += 1;
      childFeed.reset();
      set({ childView: null });
    },

    async refreshChildView() {
      const view = get().childView;
      if (!view) return;
      // A retry from the error state shows the read in flight — a click that
      // changes nothing until the reply reads as a dead button. A refresh of
      // a READY run keeps it on screen until the new read lands.
      if (view.status === 'error') set({ childView: { ...view, status: 'loading', error: null } });
      await load(view.childId);
    },
  };
}
