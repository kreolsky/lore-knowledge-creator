/**
 * usePublicDocSocket — the public share's liveness channel (see SYSTEM:
 * public-share, backend routes/public_ws.py).
 *
 * One anonymous change-ping WebSocket per viewed document, open whether or not
 * the share allows comments: the server sends {"type":"changed","what":"document"}
 * when the text or tables of THAT document change, and {…,"what":"notes"} when
 * its notes (or the share's settings) change. This hook re-reads just that part:
 * a document run re-reads text + tables in place (refreshText), plus the notes
 * when comments are on; a notes run reloads the list, then the text if the list
 * was resolved against newer text. No timer: an idle tab costs one heartbeat
 * per 30 s.
 *
 * ARCH: a per-document socket, deliberately NOT a multiplexed one (unlike the
 * member collab socket). Why: the guest already pays a full document GET per
 * in-subtree click, so a WS handshake beside it is noise, and a per-document
 * socket keeps the server's access re-proof per document.
 *
 * Coalescing is the client's (the server sends every flush): at most one
 * refetch in flight and ONE trailing run queued, the pings in between merged
 * into a pending set. A hidden tab defers — a ping while hidden only adds to
 * the set; one visibilitychange listener runs a single refetch on return. Without it a member typing would
 * make every background guest tab GET per flush — more than the old poll.
 *
 * Catch-up on (re)open and on every non-intentional, non-permanent close:
 * events during the gap are not replayed, and a network that refuses
 * WebSockets (or a guest held off by the 4029 cap) still refreshes at the
 * reconnect rate instead of freezing until give-up. A permanent close
 * (4001/4003/4004 — isAuthCloseCode: the share is gone) runs one last refetch,
 * never reconnects and sets the store's liveLost flag; give-up sets it too. The
 * page renders it as a banner above the document, comments on or off.
 *
 * Store access (`usePublicNotesStore.getState()`, `publicDocIsBehind`) happens
 * ONLY inside effects/callbacks, never at render time — PublicSharePage.test
 * mocks the store module with a minimal surface.
 */
import { useEffect, useRef } from 'react';
import { ReconnectController } from '../collab/reconnect-controller';
import { isAuthCloseCode } from '../collab/ws-close-codes';
import { publicDocIsBehind, usePublicNotesStore } from '../store/public-notes-store';

const HEARTBEAT_INTERVAL_MS = 30_000;

/** What a ping says changed; a catch-up marks both (events in a gap are lost). */
type Changed = 'document' | 'notes';
const BOTH: readonly Changed[] = ['document', 'notes'];

/** One coalesced run: re-read what changed, for THIS socket's document. */
async function rereadPublicDoc(docId: string, what: ReadonlySet<Changed>): Promise<void> {
  const store = usePublicNotesStore.getState;
  if (store().documentId !== docId) return;
  if (what.has('document')) {
    await store().refreshText(docId);
    // Anchors re-resolve against the new text; a comments-off page has no list.
    if (store().allowComments) await store().load(docId);
    return;
  }
  await store().load(docId);
  // The list came back resolved against newer text (a member edited):
  // re-read the text in place so the highlights land on the right words.
  if (publicDocIsBehind()) await store().refreshText(docId);
}

class PublicDocSocket {
  private ws: WebSocket | null = null;
  private documentId: string;
  private onLost: () => void;
  private onChanged: () => void;
  private reconnect = new ReconnectController();
  private heartbeat: ReturnType<typeof setInterval> | null = null;
  private running = false;
  // What changed since the last run started: queued while a run is in flight
  // or the tab is hidden, drained by the next run.
  private pending = new Set<Changed>();
  private firstOpen = true;

  constructor(documentId: string, onLost: () => void, onChanged: () => void = () => {}) {
    this.documentId = documentId;
    this.onLost = onLost;
    this.onChanged = onChanged;
  }

  connect() {
    if (this.ws && this.ws.readyState <= WebSocket.OPEN) return;
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    this.ws = new WebSocket(`${proto}//${location.host}/ws/public/doc/${this.documentId}`);

    this.ws.onopen = () => {
      // A healthy open resets the backoff: this socket outlives its reconnects
      // (one ReconnectController for the whole lifetime, unlike
      // ProjectConnection's fresh-connection-per-open shape), so without the
      // reset each drop's attempts accumulate and a long-lived tab gives up
      // early on transient drops.
      this.reconnect.resetBackoff();
      this.startHeartbeat();
      // Catch-up on every (re)open after the first: frames pushed during the
      // outage are gone for this client.
      const reopened = !this.firstOpen;
      this.firstOpen = false;
      if (reopened) this.refetch(BOTH);
    };

    this.ws.onmessage = (event: MessageEvent) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg?.type === 'changed') this.refetch(msg.what === 'notes' ? ['notes'] : ['document']);
      } catch {
        // A malformed frame refreshes nothing; the next ping re-triggers.
      }
    };

    this.ws.onclose = (event: CloseEvent) => {
      this.clearHeartbeat();
      if (this.reconnect.intentional) return;
      // Permanent (auth/lifecycle) closes cannot be reconnected out of: the
      // share is gone — one last refetch, say so, and stop.
      if (isAuthCloseCode(event.code)) {
        this.refetch(BOTH);
        this.onLost();
        return;
      }
      // Transient drop: catch up now, reconnect on the shared backoff.
      this.refetch(BOTH);
      const result = this.reconnect.schedule(() => this.connect());
      if (result === 'gave_up') this.onLost();
    };

    this.ws.onerror = () => {
      // onclose follows every failed open; nothing to do here.
    };
  }

  disconnect() {
    this.clearHeartbeat();
    this.reconnect.markIntentional();
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
  }

  /** Coalesced re-read: one in flight, one trailing, hidden defers. */
  refetch(what: readonly Changed[] = []) {
    what.forEach(w => this.pending.add(w));
    if (this.running || this.pending.size === 0 || document.visibilityState !== 'visible') return;
    const run = this.pending;
    this.pending = new Set();
    this.running = true;
    // An html page refreshes its frame off the same coalesced document run.
    if (run.has('document')) this.onChanged();
    void (async () => {
      try {
        await rereadPublicDoc(this.documentId, run);
      } finally {
        this.running = false;
        this.refetch();
      }
    })();
  }

  /** One visibilitychange → visible: run what was deferred, if anything. */
  onVisible() {
    this.refetch();
  }

  private startHeartbeat() {
    this.clearHeartbeat();
    this.heartbeat = setInterval(() => {
      if (this.ws?.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify({ type: 'heartbeat' }));
      }
    }, HEARTBEAT_INTERVAL_MS);
  }

  private clearHeartbeat() {
    if (this.heartbeat) {
      clearInterval(this.heartbeat);
      this.heartbeat = null;
    }
  }
}

/**
 * Open the change-ping socket for `documentId`, for as long as it is viewed.
 * `onChanged` runs on every coalesced document run (the html frame's reload
 * signal). Re-runs on a documentId change: a close + open per in-subtree click.
 * StrictMode-safe: the re-entry guard in connect() plus the intentional
 * disconnect in cleanup leave exactly one open socket after a double mount.
 */
export function usePublicDocSocket(documentId: string, onChanged?: () => void): void {
  const onChangedRef = useRef(onChanged);
  onChangedRef.current = onChanged;
  useEffect(() => {
    const sock = new PublicDocSocket(documentId, () => {
      usePublicNotesStore.getState().setLiveLost(true);
    }, () => onChangedRef.current?.());
    // A fresh connection is a fresh chance: clear the give-up banner state.
    usePublicNotesStore.getState().setLiveLost(false);
    sock.connect();
    const onVisibility = () => {
      if (document.visibilityState === 'visible') sock.onVisible();
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
      sock.disconnect();
    };
  }, [documentId]);
}
