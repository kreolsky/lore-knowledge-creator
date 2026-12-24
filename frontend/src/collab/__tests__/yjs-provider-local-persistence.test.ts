/**
 * Provider ↔ local-copy contract: the local Y.Doc is loaded BEFORE the socket sync,
 * the sync carries it up, and an auth-class close drops it.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import 'fake-indexeddb/auto';
import { IDBFactory } from 'fake-indexeddb';
import * as Y from 'yjs';
import type { DocCollabCallbacks } from '../doc-callbacks';
import { YjsProjectProvider } from '../yjs-provider';
import { MSG_SYNC, SYNC_STEP2, unwrapBinary, wrapBinary } from '../yjs-binary';
import { attachLocalDoc, clearAllLocalDocs } from '../local-doc-persistence';
import { useAppStore } from '../../store/app-store';
import type { User } from '../../types';

class MockWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  static instances: MockWebSocket[] = [];
  static OriginalWebSocket: typeof WebSocket | null = null;

  readyState = 1;
  url = '';
  binaryType = '';
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: ArrayBuffer | string }) => void) | null = null;
  onclose: ((e: { code: number; reason: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  sent: (string | ArrayBufferLike)[] = [];

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  send(data: string | ArrayBufferLike) { this.sent.push(data); }
  close() { this.readyState = 3; }

  simulateOpen() { this.readyState = 1; this.onopen?.(); }
  simulateBinary(data: Uint8Array) { this.onmessage?.({ data: data.buffer as ArrayBuffer }); }
  simulateClose(code = 1000, reason = '') { this.readyState = 3; this.onclose?.({ code, reason }); }

  static reset() { MockWebSocket.instances = []; }
  static latest() { return MockWebSocket.instances[MockWebSocket.instances.length - 1]; }
  static install() {
    MockWebSocket.OriginalWebSocket = globalThis.WebSocket;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (globalThis as any).WebSocket = MockWebSocket;
  }
  static restore() {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    if (MockWebSocket.OriginalWebSocket) (globalThis as any).WebSocket = MockWebSocket.OriginalWebSocket;
  }
}

function makeCallbacks(): DocCollabCallbacks {
  return {
    onPresenceUsers: vi.fn(),
    onUserJoined: vi.fn(),
    onUserLeft: vi.fn(),
    onDocDeleted: vi.fn(),
    onAccessChanged: vi.fn(),
    onAccessRevoked: vi.fn(),
    onStatusChange: vi.fn(),
    onSynced: vi.fn(),
    onError: vi.fn(),
    onEditRefused: vi.fn(),
    onBacklinksChanged: vi.fn(),
    onCheckpointCreated: vi.fn(),
    onDocumentHistoryAdded: vi.fn(),
    onSaveDegraded: vi.fn(),
    onSaveRecovered: vi.fn(),
  };
}

const localUser = { id: 'user1', name: 'User One', color: '#2563eb' };
const PROJECT = 'proj1';
const ENTITY = 'e1';

/** Poll until `predicate` holds — IndexedDB work resolves on real macrotasks. */
async function waitFor(predicate: () => boolean, timeoutMs = 5000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!predicate()) {
    if (Date.now() > deadline) throw new Error('timed out waiting for condition');
    await new Promise(r => setTimeout(r, 10));
  }
}

/** Poll an async predicate until it holds. */
async function waitForAsync(predicate: () => Promise<boolean>, timeoutMs = 5000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!(await predicate())) {
    if (Date.now() > deadline) throw new Error('timed out waiting for condition');
    await new Promise(r => setTimeout(r, 25));
  }
}

/** Text of every SYNC_STEP2 the client pushed for ENTITY, decoded through a fresh doc. */
function pushedStep2Text(ws: MockWebSocket): string {
  const doc = new Y.Doc();
  for (const frame of ws.sent) {
    if (typeof frame === 'string') continue;
    const unwrapped = unwrapBinary(frame as ArrayBuffer);
    if (!unwrapped || unwrapped.entityId !== ENTITY || unwrapped.msgType !== MSG_SYNC) continue;
    if (unwrapped.payload[1] !== SYNC_STEP2) continue;
    Y.applyUpdate(doc, unwrapped.payload.slice(2));
  }
  return doc.getText('content').toString();
}

function joinMessages(ws: MockWebSocket): unknown[] {
  return ws.sent
    .filter((f): f is string => typeof f === 'string')
    .map(f => JSON.parse(f))
    .filter(m => m.type === 'join');
}

/** Echo the client's latest heartbeat the way the server does; false while none was sent. */
function answerProbe(ws: MockWebSocket): boolean {
  const beat = ws.sent.filter((f): f is string => typeof f === 'string')
    .map(f => JSON.parse(f)).filter(m => m.type === 'heartbeat').pop();
  if (beat) ws.onmessage?.({ data: JSON.stringify({ ...beat, type: 'heartbeat_ack' }) });
  return beat !== undefined;
}

describe('YjsProjectProvider — local persistence', () => {
  beforeEach(async () => {
    // A mirror is owned by the signed-in user — no user, no mirror.
    useAppStore.setState({ currentUser: { user_id: 'u1' } as User });
    localStorage.clear();
    MockWebSocket.reset();
    MockWebSocket.install();
    await clearAllLocalDocs();
  });

  afterEach(async () => {
    MockWebSocket.restore();
    await clearAllLocalDocs();
  });

  it('joins the socket even when the local mirror cannot be opened', async () => {
    // A browser that refuses IndexedDB (quota, private mode, corrupt db) must cost the
    // safety net and nothing else — the join must not wait on a mirror that never loads.
    const refusing = {
      open: () => { throw new Error('idb unavailable'); },
      deleteDatabase: () => ({}),
      databases: async () => [],
    } as unknown as IDBFactory;
    globalThis.indexedDB = refusing;
    try {
      const provider = new YjsProjectProvider(PROJECT, 'user1');
      provider.connect();
      const ws = MockWebSocket.latest()!;
      ws.simulateOpen();
      provider.joinEntity('doc', ENTITY, makeCallbacks(), localUser);

      await waitFor(() => joinMessages(ws).length === 1);

      provider.disconnect();
    } finally {
      globalThis.indexedDB = new IDBFactory();
    }
  });

  it('pushes nothing extra on a reconnect that carries no offline edits', async () => {
    const provider = new YjsProjectProvider(PROJECT, 'user1');
    provider.connect();
    const first = MockWebSocket.latest()!;
    first.simulateOpen();
    provider.joinEntity('doc', ENTITY, makeCallbacks(), localUser);
    await waitFor(() => joinMessages(first).length === 1);

    // The server hands the document down; the client contributes nothing of its own.
    const serverDoc = new Y.Doc();
    serverDoc.getText('content').insert(0, 'server-side text');
    const state = Y.encodeStateAsUpdate(serverDoc);
    const step2 = new Uint8Array(2 + state.length);
    step2[0] = MSG_SYNC;
    step2[1] = SYNC_STEP2;
    step2.set(state, 2);
    first.simulateBinary(wrapBinary(ENTITY, MSG_SYNC, step2));

    first.simulateClose(1006, 'network blip');
    await waitFor(() => MockWebSocket.instances.length === 2, 8000);
    const second = MockWebSocket.latest()!;
    second.simulateOpen();
    await waitFor(() => joinMessages(second).length === 1);

    // A blind full-state push here would mark the doc dirty server-side, relay the whole
    // document to every peer and enqueue a handoff backup for an edit nobody made.
    expect(pushedStep2Text(second)).toBe('');

    provider.disconnect();
  }, 15000);

  it('typing in the join window is carried by the update stream, not re-pushed later', async () => {
    // Join sent, server step2 not back yet: the entity is joined, so the server DOES
    // receive these updates, and says so. Remembering them as unsynced would push the whole document
    // up on the next ordinary sync — the dirty-marking this contract exists to avoid.
    const provider = new YjsProjectProvider(PROJECT, 'user1');
    provider.connect();
    const first = MockWebSocket.latest()!;
    first.simulateOpen();
    const entity = provider.joinEntity('doc', ENTITY, makeCallbacks(), localUser);
    await waitFor(() => joinMessages(first).length === 1);

    entity.ydoc.getText('content').insert(0, 'typed before step2 came back');
    const serverDoc = new Y.Doc();
    serverDoc.getText('content').insert(0, 'typed before step2 came back');
    const state = Y.encodeStateAsUpdate(serverDoc);
    const step2 = new Uint8Array(2 + state.length);
    step2[0] = MSG_SYNC;
    step2[1] = SYNC_STEP2;
    step2.set(state, 2);
    first.simulateBinary(wrapBinary(ENTITY, MSG_SYNC, step2));
    await waitFor(() => answerProbe(first));

    first.simulateClose(1006, 'network blip');
    await waitFor(() => MockWebSocket.instances.length === 2, 8000);
    const second = MockWebSocket.latest()!;
    second.simulateOpen();
    await waitFor(() => joinMessages(second).length === 1);

    expect(pushedStep2Text(second)).toBe('');

    provider.disconnect();
  }, 15000);

  // TEST-WHY: data-loss — a dead socket reads OPEN for up to 40s; text typed then must go up on reconnect.
  it('text sent into a socket that never answers is pushed after the reconnect', async () => {
    const provider = new YjsProjectProvider(PROJECT, 'u1');
    provider.connect();
    const first = MockWebSocket.latest()!;
    first.simulateOpen();
    const entity = provider.joinEntity('doc', ENTITY, makeCallbacks(), localUser);
    await waitFor(() => joinMessages(first).length === 1);
    entity.ydoc.getText('content').insert(0, 'confirmed ');
    await waitFor(() => answerProbe(first));
    entity.ydoc.getText('content').insert(10, 'never answered');

    first.simulateClose(4009, 'client liveness deadline');
    await waitFor(() => MockWebSocket.instances.length === 2, 8000);
    const second = MockWebSocket.latest()!;
    second.simulateOpen();
    await waitFor(() => pushedStep2Text(second) === 'confirmed never answered');
    provider.disconnect();
  }, 15000);

  // TEST-WHY: data-loss — the server answers the flush behind an edit it refused; that answer must not count as delivery.
  it('a refused edit is offered again by the next connection, despite the flush_ack behind it', async () => {
    const provider = new YjsProjectProvider(PROJECT, 'u1');
    provider.connect();
    const first = MockWebSocket.latest()!;
    const callbacks = makeCallbacks();
    const entity = provider.joinEntity('doc', ENTITY, callbacks, localUser);
    entity.ydoc.getText('content').insert(0, 'typed offline');
    await waitFor(() => entity.localLoaded);
    first.simulateOpen();
    expect(pushedStep2Text(first)).toBe('typed offline');

    first.onmessage?.({ data: JSON.stringify({ type: 'edit_refused', entity_id: ENTITY }) });
    first.onmessage?.({ data: JSON.stringify({ type: 'flush_ack', entity_id: ENTITY, seq: 99 }) });
    expect(callbacks.onEditRefused).toHaveBeenCalledTimes(1);

    first.simulateClose(1006, 'network blip');
    await waitFor(() => MockWebSocket.instances.length === 2, 8000);
    const second = MockWebSocket.latest()!;
    second.simulateOpen();
    expect(pushedStep2Text(second)).toBe('typed offline');
    provider.disconnect();
  }, 15000);

  it('an auth close drops the mirror of a document this session never opened', async () => {
    // The revoked user never joins anything: the app refuses the document before any join.
    // A per-entity sweep would run over an empty map and leave the text on the machine.
    const stray = new Y.Doc();
    const handle = attachLocalDoc(PROJECT, 'never-opened', stray)!;
    await handle.whenReady;
    stray.getText('content').insert(0, 'text from an earlier session');
    await handle.flush();
    await handle.detach();

    const provider = new YjsProjectProvider(PROJECT, 'user1');
    provider.connect();
    const ws = MockWebSocket.latest()!;
    ws.simulateOpen();
    ws.simulateClose(4003, 'no access');

    await waitForAsync(async () => {
      const doc = new Y.Doc();
      const h = attachLocalDoc(PROJECT, 'never-opened', doc)!;
      await h.whenReady;
      const text = doc.getText('content').toString();
      await h.detach();
      doc.destroy();
      return text === '';
    });

    provider.disconnect();
  });

  // TEST-WHY: security — a reconnect after 4011 would save this user's text under the other user's name.
  it('after 4011 there is no reconnect', () => {
    const provider = new YjsProjectProvider(PROJECT, 'u1');
    provider.connect();
    const ws = MockWebSocket.latest()!;
    ws.simulateOpen();
    const callbacks = makeCallbacks();
    provider.joinEntity('doc', ENTITY, callbacks, localUser);

    ws.simulateClose(4011, 'Session user changed');
    expect(callbacks.onStatusChange).toHaveBeenLastCalledWith('user_changed');
    provider.connect();
    expect(MockWebSocket.instances.length).toBe(1);
    provider.disconnect();
  });

});
