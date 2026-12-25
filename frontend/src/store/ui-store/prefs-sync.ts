/** Per-project preferences sync: sends only what changed since the last state the server confirmed. */
import { apiClient } from '../../api/client';
import type { PersistedUIState } from '../ui-store';

interface PrefsPatch {
  values: Record<string, unknown>;
  documents: Record<string, unknown>;
  removed_documents: string[];
  collapse: string[];
  expand: string[];
}

interface Channel {
  confirmed: PersistedUIState;
  latest: PersistedUIState;
  /** What a sent save carried, while its outcome is unknown: in flight, or failed. */
  unsure: Set<string>;
  timer: ReturnType<typeof setTimeout> | null;
  sending: boolean;
}

const SAVE_DEBOUNCE_MS = 200;
const channels = new Map<string, Channel>();

const same = (a: unknown, b: unknown) => a === b || JSON.stringify(a) === JSON.stringify(b);

// WHY: folds travel as operations, never as the list. Why: a second tab holds its own
// copy of the list, and sending it whole would unfold what the first tab folded.
// INVARIANT(data-loss): anything in `unsure` is sent again even when it equals `confirmed`.
// Why: a save can reach the server and lose its reply; a fold toggled back after that looks
// unchanged from here, while the server holds the opposite.
function diffPrefs({ confirmed, latest, unsure }: Channel): PrefsPatch | null {
  const { documents: baseDocs = {}, collapsedDocIds: baseFolds = [], ...baseValues } = confirmed;
  const { documents: nextDocs = {}, collapsedDocIds: nextFolds = [], ...nextValues } = latest;
  const known = baseValues as Record<string, unknown>;
  const was = new Set(baseFolds);
  const now = new Set(nextFolds);
  const unsureOf = (kind: string) =>
    [...unsure].filter(k => k.startsWith(kind)).map(k => k.slice(kind.length));
  const patch: PrefsPatch = {
    values: Object.fromEntries(Object.entries(nextValues)
      .filter(([k, v]) => v !== undefined && (unsure.has(`value:${k}`) || !same(known[k], v)))),
    documents: Object.fromEntries(Object.entries(nextDocs)
      .filter(([id, doc]) => unsure.has(`doc:${id}`) || !same(baseDocs[id], doc))),
    removed_documents: [...new Set([...Object.keys(baseDocs), ...unsureOf('doc:')])].filter(id => !(id in nextDocs)),
    collapse: nextFolds.filter(id => !was.has(id) || unsure.has(`fold:${id}`)),
    expand: [...new Set([...baseFolds, ...unsureOf('fold:')])].filter(id => !now.has(id)),
  };
  return Object.values(patch).some(part => Object.keys(part).length > 0) ? patch : null;
}

function markUnsure(channel: Channel, patch: PrefsPatch): void {
  for (const k of Object.keys(patch.values)) channel.unsure.add(`value:${k}`);
  for (const id of [...Object.keys(patch.documents), ...patch.removed_documents]) channel.unsure.add(`doc:${id}`);
  for (const id of [...patch.collapse, ...patch.expand]) channel.unsure.add(`fold:${id}`);
}

function applyPatch(state: PersistedUIState, patch: PrefsPatch): PersistedUIState {
  const gone = new Set(patch.removed_documents);
  const opened = new Set(patch.expand);
  const documents = { ...state.documents, ...patch.documents } as NonNullable<PersistedUIState['documents']>;
  return {
    ...state,
    ...patch.values,
    documents: Object.fromEntries(Object.entries(documents).filter(([id]) => !gone.has(id))),
    collapsedDocIds: [...new Set([...(state.collapsedDocIds ?? []), ...patch.collapse])].filter(id => !opened.has(id)),
  };
}

function channelFor(key: string): Channel {
  const existing = channels.get(key);
  if (existing) return existing;
  const created: Channel = { confirmed: {}, latest: {}, unsure: new Set(), timer: null, sending: false };
  channels.set(key, created);
  return created;
}

/**
 * The server's state just arrived: later saves are measured against it. Returns what to show —
 * that state plus anything changed here on an earlier visit and never confirmed, which stays
 * unsaved and leaves with the next save or the unload flush.
 */
export function confirmPrefs(key: string, server: PersistedUIState): PersistedUIState {
  const old = channels.get(key);
  if (old?.timer) clearTimeout(old.timer);
  const pending = old ? diffPrefs(old) : null;
  const latest = pending ? applyPatch(server, pending) : server;
  const channel: Channel = { confirmed: server, latest, unsure: new Set(), timer: null, sending: false };
  if (pending) markUnsure(channel, pending);
  channels.set(key, channel);
  return latest;
}

export const latestPrefs = (key: string): PersistedUIState => channelFor(key).latest;

async function send(channel: Channel, projectId: string, onError: () => void): Promise<void> {
  // INVARIANT(data-loss): one save per project in flight at a time.
  // Why: on a slow uplink two parallel saves can land in reverse order, and the older one wins.
  if (channel.sending) return;
  const next = channel.latest;
  const patch = diffPrefs(channel);
  if (!patch) return;
  markUnsure(channel, patch);
  channel.sending = true;
  try {
    await apiClient.patch(`/preferences/${projectId}`, patch);
    channel.confirmed = next;
    channel.unsure.clear();
  } catch {
    // Still in `unsure`, so the next save carries this change again.
    onError();
    return;
  } finally {
    channel.sending = false;
  }
  if (channel.latest !== next && !channel.timer) void send(channel, projectId, onError);
}

export function queuePrefs(key: string, projectId: string, blob: PersistedUIState, onError: () => void): void {
  const channel = channelFor(key);
  channel.latest = blob;
  if (channel.timer) clearTimeout(channel.timer);
  channel.timer = setTimeout(() => {
    channel.timer = null;
    void send(channel, projectId, onError);
  }, SAVE_DEBOUNCE_MS);
}

/** Page unload: everything unconfirmed goes out at once, a save still in flight included. */
export function flushPrefs(key: string, projectId: string, blob: PersistedUIState): void {
  const channel = channelFor(key);
  if (channel.timer) clearTimeout(channel.timer);
  channel.timer = null;
  channel.latest = blob;
  const patch = diffPrefs(channel);
  if (!patch) return;
  // WHY: keepalive outlives the page but caps the body at 64 KB; the difference stays far
  // under it, while the whole blob of a large project does not and was rejected.
  fetch(`/api/preferences/${projectId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify(patch),
    keepalive: true,
  }).catch(() => { /* unload — a toast cannot render */ });
}

export function clearPrefsChannels(): void {
  for (const { timer } of channels.values()) if (timer) clearTimeout(timer);
  channels.clear();
}
