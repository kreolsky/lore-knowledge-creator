/** Which entities hold sent edits the server has not confirmed yet (see SYSTEM: collab). */

/** How soon after an edit the client asks the server to confirm it. */
const EDIT_PROBE_MS = 1_000;

export interface EditConfirmation {
  /** An edit of this entity went into the socket. Asks for a confirmation shortly after. */
  sent: (entityId: string) => void;
  /** Number of the last sent edit — every heartbeat and flush carries it, the server echoes it. */
  lastSeq: () => number;
  /** The server echoed `seq`: every edit numbered up to it has arrived. */
  confirm: (seq: unknown) => void;
  /** The document closes: stop tracking it. True when its last edit is not confirmed yet. */
  leave: (entityId: string) => boolean;
  /** The server refused an edit of this entity — the echo that follows is not its delivery. */
  refused: (entityId: string) => void;
  /** Stop tracking every entity; returns the open ones with an unconfirmed edit. */
  takeAll: () => string[];
  cancelProbe: () => void;
}

export function createEditConfirmation(sendProbe: () => void): EditConfirmation {
  const unconfirmed = new Map<string, number>();
  let seq = 0;
  let probeTimer: ReturnType<typeof setTimeout> | null = null;

  return {
    sent: (entityId) => {
      unconfirmed.set(entityId, ++seq);
      probeTimer ??= setTimeout(() => { probeTimer = null; sendProbe(); }, EDIT_PROBE_MS);
    },
    lastSeq: () => seq,
    // INVARIANT(data-loss): only this echo counts as delivery, never a successful send.
    // Why: a dead socket reads OPEN and accepts frames until the liveness deadline (up to
    // 40s), and text typed in that time was not pushed on reconnect.
    // An edit the server refuses is echoed too; `refused` arrives before that echo.
    confirm: (echoed) => {
      if (typeof echoed !== 'number') return;
      for (const [entityId, edit] of unconfirmed) {
        if (edit <= echoed) unconfirmed.delete(entityId);
      }
    },
    leave: (entityId) => unconfirmed.delete(entityId),
    refused: (entityId) => { unconfirmed.delete(entityId); },
    takeAll: () => {
      const ids = [...unconfirmed.keys()];
      unconfirmed.clear();
      return ids;
    },
    cancelProbe: () => {
      if (probeTimer) clearTimeout(probeTimer);
      probeTimer = null;
    },
  };
}
