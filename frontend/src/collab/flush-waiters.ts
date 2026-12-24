/** Promises waiting for the server's flush_ack, by entity (see SYSTEM: collab). */
import { recordAckLatency } from '../telemetry/perf';

type FlushWaiter = {
  resolve: () => void;
  reject: (err: Error) => void;
  timer: ReturnType<typeof setTimeout>;
  sentTs: number;
};

export interface FlushWaiters {
  /** Resolves on the entity's next ack, rejects on the timeout or on rejectAll. */
  wait: (entityId: string, timeoutMs: number) => Promise<void>;
  acked: (entityId: string) => void;
  rejectAll: () => void;
}

export function createFlushWaiters(): FlushWaiters {
  // INVARIANT(data-loss): MULTIPLE concurrent waiters per entity.
  // Why: with one slot a second concurrent caller overwrote the
  // first, whose promise was never resolved (its 2s timer eventually rejected) → hung promise
  // + leaked timer. A list resolves/rejects all waiters on the single ack / on ws-close.
  const waiters = new Map<string, FlushWaiter[]>();

  return {
    wait: (entityId, timeoutMs) => new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        // Remove only THIS waiter from the list (others may still be pending).
        const rest = (waiters.get(entityId) ?? []).filter(w => w !== waiter);
        if (rest.length > 0) waiters.set(entityId, rest);
        else waiters.delete(entityId);
        reject(new Error('flush-ack-timeout'));
      }, timeoutMs);
      const waiter: FlushWaiter = { resolve, reject, timer, sentTs: Date.now() };
      waiters.set(entityId, [...(waiters.get(entityId) ?? []), waiter]);
    }),
    acked: (entityId) => {
      for (const w of waiters.get(entityId) ?? []) {
        clearTimeout(w.timer);
        // Edit→ack latency (the "does typing feel smooth" signal).
        recordAckLatency(entityId, Date.now() - w.sentTs);
        w.resolve();
      }
      waiters.delete(entityId);
    },
    rejectAll: () => {
      for (const w of [...waiters.values()].flat()) {
        clearTimeout(w.timer);
        w.reject(new Error('ws-closed'));
      }
      waiters.clear();
    },
  };
}
