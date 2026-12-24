// SYSTEM: page-live-data (FE) — carries a framed page's `lore.query` calls to the backend.
/**
 * usePageLiveData — the Lore side of `lore.query` (backend/artifact_lib/lore.js has
 * the page side and the message shapes). `connect` hands the frame one MessagePort;
 * every query that arrives on it goes through `runQuery` (member or guest route).
 *
 * Refusals are returned as notices for the frame's owner to draw: the page is
 * written by an agent and could hide them. A `not_connected` query is repeated
 * until someone approves the connection card, so the charts fill in by themselves.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { HttpError } from '../../api/client';
import type { TranslationKey } from '../../i18n';

export interface PageQuery {
  name: string;
  vars: Record<string, unknown>;
}

export interface PageAnswer {
  data: unknown;
  fetchedAt: string;
}

export type RunPageQuery = (query: PageQuery, signal: AbortSignal) => Promise<PageAnswer>;

export interface PageDataNotice {
  key: TranslationKey;
  params?: Record<string, string | number>;
}

interface Refusal {
  code: string;
  message: string;
  notice: PageDataNotice;
}

const PERMISSION_POLL_MS = 5000;
// The approval card's own lifetime (LORE_APPROVAL_MAX_S on the harness).
const PERMISSION_WAIT_MS = 10 * 60 * 1000;

const NOTICE_BY_CODE: Record<string, TranslationKey> = {
  bad_query: 'pageDataBadQuery',
  not_connected: 'pageDataNotConnected',
  key_unavailable: 'pageDataKeyUnavailable',
  too_many: 'pageDataTooMany',
};

const NOTICE_BY_REASON: Record<string, TranslationKey> = {
  timeout: 'pageDataSourceTimeout',
  too_large: 'pageDataSourceTooLarge',
  address_refused: 'pageDataSourceAddressRefused',
  unreachable: 'pageDataSourceUnreachable',
};

/** The backend's `{code, detail, status?, reason?}`, or null when the failure is not one. */
function refusalBody(err: unknown): Record<string, unknown> | null {
  if (!(err instanceof HttpError)) return null;
  try {
    const detail = (JSON.parse(err.detail) as { detail?: unknown } | null)?.detail;
    return typeof detail === 'object' && detail !== null ? detail as Record<string, unknown> : null;
  } catch {
    return null;
  }
}

function readRefusal(err: unknown): Refusal {
  const body = refusalBody(err);
  const code = typeof body?.code === 'string' ? body.code : 'failed';
  const message = typeof body?.detail === 'string' ? body.detail : 'Lore could not load the data';
  if (code === 'source_error') {
    const notice: PageDataNotice = typeof body?.status === 'number'
      ? { key: 'pageDataSourceStatus', params: { status: body.status } }
      : { key: NOTICE_BY_REASON[String(body?.reason)] ?? 'pageDataSourceUnreachable' };
    return { code, message, notice };
  }
  return { code, message, notice: { key: NOTICE_BY_CODE[code] ?? 'pageDataFailed' } };
}

/** A message from the page, or null when it is not a query (the page is untrusted). */
function readRequest(raw: unknown): (PageQuery & { id: number }) | null {
  if (typeof raw !== 'object' || raw === null) return null;
  const { id, name, vars } = raw as Record<string, unknown>;
  if (typeof id !== 'number' || typeof name !== 'string') return null;
  if (typeof vars !== 'object' || vars === null || Array.isArray(vars)) return null;
  return { id, name, vars: vars as Record<string, unknown> };
}

interface NoticeEntry extends PageDataNotice {
  /** Position in the order of query starts and failures. */
  at: number;
}

export function usePageLiveData(runQuery: RunPageQuery) {
  const [entries, setEntries] = useState<ReadonlyMap<string, NoticeEntry>>(new Map());
  const closeRef = useRef<(() => void) | null>(null);

  const disconnect = useCallback(() => {
    closeRef.current?.();
    closeRef.current = null;
    setEntries(new Map());
  }, []);
  useEffect(() => () => closeRef.current?.(), []);

  const connect = useCallback((frame: Window) => {
    closeRef.current?.();
    const { port1: port, port2 } = new MessageChannel();
    const abort = new AbortController();
    const { signal } = abort;
    let order = 0;

    const put = (key: string, notice: PageDataNotice) => {
      const entry = { ...notice, at: ++order };
      setEntries(prev => new Map(prev).set(key, entry));
    };
    const drop = (key: string, startedAt = Infinity) => setEntries(prev => {
      const entry = prev.get(key);
      if (!entry || entry.at > startedAt) return prev;
      const next = new Map(prev);
      next.delete(key);
      return next;
    });

    const runUntilPermitted = async (query: PageQuery, waitKey: string): Promise<PageAnswer> => {
      const deadline = Date.now() + PERMISSION_WAIT_MS;
      let waiting = false;
      for (;;) {
        try {
          return await runQuery(query, signal);
        } catch (err) {
          if (signal.aborted || readRefusal(err).code !== 'not_connected' || Date.now() >= deadline) throw err;
        }
        if (!waiting) put(waitKey, { key: 'pageDataWaiting' });
        waiting = true;
        await new Promise(resolve => setTimeout(resolve, PERMISSION_POLL_MS));
        signal.throwIfAborted();
      }
    };

    port.onmessage = async ({ data: raw }: MessageEvent) => {
      const request = readRequest(raw);
      if (!request) {
        console.warn('page live data: a message that is not a query was dropped');
        return;
      }
      const { id, name, vars } = request;
      const startedAt = ++order;
      const failureKey = `failed:${name}`;
      const waitKey = `waiting:${startedAt}`;
      try {
        const { data, fetchedAt } = await runUntilPermitted({ name, vars }, waitKey);
        if (signal.aborted) return;
        // WHY: only a query started AFTER the failure clears its notice. Two charts may
        // run one query with different values, and one's success says nothing of the other.
        drop(failureKey, startedAt);
        port.postMessage({ id, ok: true, data, fetchedAt });
      } catch (err) {
        if (signal.aborted) return;
        const { code, message, notice } = readRefusal(err);
        console.warn('page live data: query failed', code, err);
        put(failureKey, notice);
        port.postMessage({ id, ok: false, code, message });
      } finally {
        if (!signal.aborted) drop(waitKey);
      }
    };

    closeRef.current = () => {
      abort.abort();
      port.close();
    };
    // '*': the sandboxed frame has an opaque origin, which no target origin can name.
    frame.postMessage({ type: 'lore:port' }, '*', [port2]);
  }, [runQuery]);

  // One line per distinct notice: ten charts waiting for one card say it once.
  const notices = [...new Map(
    [...entries.values()].map(({ key, params }) => [`${key}:${params?.status ?? ''}`, { key, params }]),
  ).values()] satisfies PageDataNotice[];

  return { connect, disconnect, notices };
}
