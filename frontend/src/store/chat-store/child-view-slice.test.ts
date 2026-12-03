/** The child run view's slice — the second feed over a subagent child's
 * replayed log (plan subagent-conversation-view): the load's states, the
 * publication into the childView slot, and the replies that outlive their
 * view. The HTTP boundary is `fetch` itself (stubbed), so the real apiClient
 * — its status map, its typed errors — is part of what these bind. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { create } from 'zustand';

import { createChildViewSlice } from './child-view-slice';
import type { ChatState } from './types';

// The relay frames the plugin emits (map.ts toRelayFrame) — the child's log.
const DSH = (kind: string, seq: number, data: unknown = {}, extra: Record<string, unknown> = {}) =>
  ({ type: 'dsh_event', kind, seq, time: 1000 + seq, data, ...extra });
const ASSISTANT = (seq: number, text: string) =>
  DSH('assistant/message', seq, {
    turn: 0, step: 0, message: { id: `m${seq}`, role: 'assistant', content: [{ type: 'text', text }], source: { kind: 'model', provider: 'lore', model: 'test' } }, stream: [],
  }, { surfaceOp: 'append' });

const SETTLED_TURN = {
  end_seq: 6,
  frames: [
    DSH('user/message', 1, { id: 'task', content: [{ type: 'text', text: 'scout the repo' }], source: { kind: 'user' } }, { surfaceOp: 'append' }),
    DSH('turn/start', 2, { turn: 0 }),
    DSH('step/start', 3, { turn: 0, step: 0 }),
    ASSISTANT(4, 'Looked around'),
    DSH('turn/end', 6, { turn: 0, reason: { kind: 'completed' } }),
    // The replay closes a non-live session's turn with the transport terminal
    // (plugin entries.ts `terminals`): no `data`, never assembler input.
    { type: 'turn_closed', seq: 6.9 },
  ],
};
const OPEN_TURN = {
  frames: [
    DSH('turn/start', 7, { turn: 1 }),
    DSH('step/start', 8, { turn: 1, step: 0 }),
    DSH('todo/write', 9, { todos: [{ content: 'read the feed', status: 'completed' }, { content: 'write the view', status: 'in_progress' }] }),
    DSH('tool/call', 10, { turn: 1, step: 0, callId: 'c1', name: 'read', arguments: '{}' }),
  ],
};

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), {
  status, headers: { 'Content-Type': 'application/json' },
});

/** A minimal store: the slice + the parent id the load resolves the route by. */
function buildStore() {
  return create<ChatState>((set, get) => ({
    ...createChildViewSlice(set, get),
    activeSessionId: 'parent-1',
    childView: null,
  } as unknown as ChatState));
}

const lastUrl = (fetchMock: ReturnType<typeof vi.fn>): string =>
  fetchMock.mock.calls[fetchMock.mock.calls.length - 1][0];

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('the child run view — load', () => {
  // TEST-WHY: pure-logic-edge — the route names the parent chat the driver's catalog check reads; a running child's last replayed turn has no end_seq and its view must publish the child's OWN task list; 410 (the log is gone) and a failed read are two different answers; a reply that lands after "back" must reach no slot.
  it('loads the child\'s run on the parent\'s route (running mark, own task list), answers 410 and a failed read distinctly, and drops a reply that outlived its view', async () => {
    const store = buildStore();

    // A child whose log is gone (retention): the explicit "unavailable".
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ detail: 'child session log is gone' }), { status: 410 }));
    store.getState().openChildView('child-gone', 'agent-2');
    expect(store.getState().childView).toMatchObject({ status: 'loading', running: false, name: 'agent-2' });
    await vi.waitFor(() => expect(store.getState().childView?.status).toBe('unavailable'));
    expect(store.getState().childView).toMatchObject({ running: false, conversation: [] });

    // A failed read: a retryable error carrying the reason.
    fetchMock.mockResolvedValue(new Response('driver exploded', { status: 500 }));
    await store.getState().refreshChildView();
    expect(store.getState().childView).toMatchObject({ status: 'error', error: 'driver exploded' });

    // A late reply: the view closes before the fetch resolves — nothing comes back.
    let resolveLate!: (r: Response) => void;
    fetchMock.mockReturnValue(new Promise<Response>(r => { resolveLate = r; }));
    store.getState().openChildView('child-late', 'agent-3');
    store.getState().closeChildView();
    resolveLate(json(200, { turns: [SETTLED_TURN], tail_seq: 6 }));
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    await new Promise(r => setTimeout(r, 20));
    expect(lastUrl(fetchMock)).toBe('/api/chat/sessions/parent-1/children/child-late/entries');
    expect(store.getState().childView).toBeNull();

    // The run itself: two turns, the last one still open.
    fetchMock.mockResolvedValue(json(200, { turns: [SETTLED_TURN, OPEN_TURN], tail_seq: 10 }));
    store.getState().openChildView('child-1', 'agent-1');
    await vi.waitFor(() => expect(store.getState().childView?.status).toBe('ready'));
    expect(lastUrl(fetchMock)).toBe('/api/chat/sessions/parent-1/children/child-1/entries');
    const view = store.getState().childView!;
    expect(view).toMatchObject({ name: 'agent-1', running: true, error: null });
    expect(view.conversation.map(n => n.kind)).toEqual(expect.arrayContaining(['user', 'assistant-step', 'tool-call']));
    expect(view.todos).toEqual([
      { content: 'read the feed', status: 'completed' },
      { content: 'write the view', status: 'in_progress' },
    ]);

    // A reload that finds the turn closed: the running mark goes, the run stays.
    fetchMock.mockResolvedValue(json(200, { turns: [SETTLED_TURN, { ...OPEN_TURN, end_seq: 11 }], tail_seq: 11 }));
    await store.getState().refreshChildView();
    expect(store.getState().childView).toMatchObject({ status: 'ready', running: false });
    expect(store.getState().childView?.conversation.map(n => n.kind)).toEqual(expect.arrayContaining(['tool-call']));

    // Back: the slot is gone.
    store.getState().closeChildView();
    expect(store.getState().childView).toBeNull();
  });
});
