/**
 * Per-entity Y.Doc mirror in the browser's IndexedDB.
 *
 * The Y.Doc lives in tab memory only (see SYSTEM: collab). During a long outage
 * — 15% of measured outages run past 30s — the tab gets closed and everything
 * typed since the drop is gone. The mirror is what survives that close: reopening
 * the document restores the local state, and the collab sync carries it up.
 *
 * // SYSTEM: local-doc-persistence — IndexedDB mirror of each entity's Y.Doc
 * // ARCH: one IndexedDB database per owner+project+entity, written by y-indexeddb.
 * //       Per-entity, not per-project, so a single revoked/deleted entity is
 * //       dropped without touching the rest of the project's copies. The owner
 * //       (the signed-in user_id) is in the name, so another user's session can
 * //       never open the mirror by name, and purgeForeignLocalDocs finds it.
 */

import type * as Y from 'yjs';
import { IndexeddbPersistence, clearDocument, storeState } from 'y-indexeddb';
import { registerLogoutHandler } from '../store/logout-handlers';
import { useAppStore } from '../store/app-store';
import { hasIndexedDb } from '../utils/indexed-db';

const DB_PREFIX = 'lore-doc:';
const PROBE_DB = `${DB_PREFIX}probe`;
/** localStorage key holding `{ [dbName]: lastOpenedMs }` — the sweeper's ledger. */
const INDEX_KEY = 'lore-doc-mirrors';
/** A mirror nobody has opened for this long is not an outage copy anyone is coming back for. */
const MAX_AGE_MS = 30 * 24 * 60 * 60 * 1000;

/** Database name for one entity's mirror: `lore-doc:<owner>:<project>:<entity>`. The
 *  prefix is what clearAllLocalDocs matches. Null with no signed-in user (a guest viewer,
 *  or after a soft logout) — a mirror is never built or addressed without an owner. */
function localDocDbName(projectId: string, entityId: string): string | null {
  const ownerId = useAppStore.getState().currentUser?.user_id;
  return ownerId ? `${DB_PREFIX}${ownerId}:${projectId}:${entityId}` : null;
}

export interface LocalDocHandle {
  /**
   * Resolves once the stored state has been applied to the Y.Doc.
   *
   * INVARIANT: this settles — it never rejects and never hangs. Why: the collab join
   * waits on it, so a browser that refuses IndexedDB (private mode, quota, a corrupt
   * store) would otherwise leave the document permanently unjoined; the mirror's failure
   * would become an editor outage. A dead mirror costs the offline safety net, nothing else.
   */
  whenReady: Promise<void>;
  /**
   * True for updates the mirror itself replayed into the doc. The provider skips those on
   * its update observer — the restored state reaches the server as the sync step2, not as
   * a stream of replayed updates.
   */
  isOwnOrigin: (origin: unknown) => boolean;
  /** Force everything applied so far out to IndexedDB and wait for the write. */
  flush: () => Promise<void>;
  /**
   * Stop mirroring, KEEP the data. Deletion goes through clearLocalDoc and its siblings,
   * which detach first — see the invariant on liveMirrors.
   */
  detach: () => Promise<void>;
}

/** Report and swallow — every mirror operation is best-effort by the invariant above. */
function bestEffort<T>(p: Promise<T>, what: string): Promise<void> {
  return p.then(() => undefined).catch((e) => {
    // WHY: log only — the mirror is a local copy; the server document is the source of truth.
    console.error(`local document mirror: ${what} failed`, e);
  });
}

/**
 * Every mirror currently attached to a live Y.Doc, by database name.
 *
 * INVARIANT(security): a deletion path detaches the live handle BEFORE deleting the
 * database. Why: `deleteDatabase` against an open connection fires `onblocked` and does
 * not complete, and a provider still attached to a live Y.Doc stores the text again on
 * its next tick — the deletion would report success and leave the data. In the app the
 * logout navigation happens to tear the provider down first, so this is the module's own
 * guarantee rather than a reproduced leak: any caller may delete a mirror that is open.
 */
const liveMirrors = new Map<string, LocalDocHandle>();

/** Detach — without deleting — every live mirror whose database name matches. */
async function detachMatching(matches: (name: string) => boolean): Promise<void> {
  const targets = Array.from(liveMirrors.entries()).filter(([name]) => matches(name));
  await Promise.all(targets.map(([, handle]) => handle.detach()));
}

let probedFactory: IDBFactory | null = null;
let probeResult: Promise<boolean> | null = null;

/**
 * Can this browser actually give us a database?
 *
 * WHY: probe before constructing the y-indexeddb provider rather than reacting to its
 * failure. Why: that provider chains off its own open promise internally, and when the
 * open fails those chains reject with nobody holding them — an unhandled rejection we
 * cannot reach from here, on top of a whenSynced that never settles at all. A throwaway
 * database answers the same question with a promise we own. Cached per factory, so it
 * costs one open per session.
 */
function indexedDbUsable(): Promise<boolean> {
  if (probeResult === null || probedFactory !== indexedDB) {
    probedFactory = indexedDB;
    probeResult = new Promise<boolean>((resolve) => {
      let request: IDBOpenDBRequest;
      try {
        request = indexedDB.open(PROBE_DB);
      } catch {
        resolve(false);
        return;
      }
      request.onsuccess = () => {
        request.result.close();
        indexedDB.deleteDatabase(PROBE_DB);
        resolve(true);
      };
      request.onerror = () => resolve(false);
      request.onblocked = () => resolve(false);
    });
  }
  return probeResult;
}

function readIndex(): Record<string, number> {
  try {
    const raw = localStorage.getItem(INDEX_KEY);
    const parsed: unknown = raw === null ? null : JSON.parse(raw);
    if (parsed === null || typeof parsed !== 'object') return {};
    // WHY: anything but a number is an entry of another shape — read as missing, so the sweep
    // takes its mirror; compared with the cutoff it would never count as old.
    return Object.fromEntries(Object.entries(parsed as Record<string, unknown>)
      .filter((entry): entry is [string, number] => typeof entry[1] === 'number'));
  } catch {
    return {};
  }
}

function writeIndex(index: Record<string, number>): void {
  try {
    localStorage.setItem(INDEX_KEY, JSON.stringify(index));
  } catch {
    // A full or disabled localStorage costs the sweeper, not the mirror.
  }
}

/** Detach and delete every mirror whose database name matches. Returns how many went. */
async function deleteMirrors(matches: (name: string) => boolean, what: string): Promise<number> {
  if (!hasIndexedDb() || typeof indexedDB.databases !== 'function') return 0;
  await detachMatching(matches);
  const names = (await indexedDB.databases())
    .map(d => d.name)
    .filter((n): n is string => typeof n === 'string' && n.startsWith(DB_PREFIX) && n !== PROBE_DB && matches(n));
  await Promise.all(names.map(async (n) => { await bestEffort(clearDocument(n), what); forget(n); }));
  return names.length;
}

let swept = false;

/**
 * Delete mirrors nobody is coming back for: too old, or not in the ledger at all.
 *
 * ARCH: the primary cleanup is deletion on a clean exit (see _dropMirrorIfFullySynced in
 * yjs-provider) — a mirror whose document ended synced has no job left. This sweep is the
 * backstop for what that path cannot reach: a tab killed mid-write, a browser that
 * dropped the unload handler, a mirror written by a build that predates the ledger.
 * Runs once per session, on the first attach.
 */
async function sweepLocalDocs(): Promise<void> {
  if (!hasIndexedDb() || typeof indexedDB.databases !== 'function') return;
  const index = readIndex();
  const cutoff = Date.now() - MAX_AGE_MS;
  const names = (await indexedDB.databases())
    .map(d => d.name)
    .filter((n): n is string => typeof n === 'string' && n.startsWith(DB_PREFIX) && n !== PROBE_DB);

  const stale = names.filter(n => !(n in index) || index[n] < cutoff);
  await Promise.all(stale.map(n => bestEffort(clearDocument(n), 'sweep')));

  // Keep the ledger to what actually exists, so it cannot grow without bound either.
  const kept = new Set(names.filter(n => !stale.includes(n)));
  writeIndex(Object.fromEntries(Object.entries(index).filter(([n]) => kept.has(n))));
}

/**
 * Start mirroring `ydoc` under project+entity.
 *
 * Returns null when the browser has no IndexedDB at all (SSR, an old browser). A browser
 * that HAS the API but refuses to open a database returns a handle whose whenReady still
 * settles — see the invariant on LocalDocHandle; either way the editor works exactly as it
 * did before the mirror existed, it just has nothing to survive a closed tab with.
 */
export function attachLocalDoc(projectId: string, entityId: string, ydoc: Y.Doc): LocalDocHandle | null {
  if (!hasIndexedDb()) return null;

  const name = localDocDbName(projectId, entityId);
  if (name === null) return null;
  let persistence: IndexeddbPersistence | null = null;
  let detached = false;

  // Stamp BEFORE sweeping, so the document being opened right now can never be swept.
  writeIndex({ ...readIndex(), [name]: Date.now() });
  if (!swept) {
    swept = true;
    void sweepLocalDocs();
  }

  const whenReady = bestEffort(
    indexedDbUsable().then(async (usable) => {
      if (detached) return;
      if (!usable) {
        console.error(`local document mirror: IndexedDB unavailable, ${name} will not be kept`);
        return;
      }
      const opened = new IndexeddbPersistence(name, ydoc);
      persistence = opened;
      await opened.whenSynced;
      // INVARIANT(data-loss): a mirror whose database another tab deleted stops at once.
      // Why: the deletion closes this connection, and the provider then THROWS inside every
      // keystroke's Y update — nothing is stored, and the editor's sync plugin dies with it.
      opened.db?.addEventListener('versionchange', () => {
        if (persistence !== opened) return;
        persistence = null;
        void bestEffort(opened.destroy(), 'stop after deletion');
      });
    }),
    'load',
  );

  const handle: LocalDocHandle = {
    whenReady,
    isOwnOrigin: (origin) => persistence !== null && origin === persistence,
    flush: () => (persistence === null ? Promise.resolve() : bestEffort(storeState(persistence, true), 'flush')),
    detach: async () => {
      detached = true;
      liveMirrors.delete(name);
      if (persistence !== null) await bestEffort(persistence.destroy(), 'detach');
    },
  };
  liveMirrors.set(name, handle);
  return handle;
}

/** Drop a name from the ledger — its database is gone. */
function forget(name: string): void {
  const index = readIndex();
  if (name in index) {
    delete index[name];
    writeIndex(index);
  }
}

/** Delete one entity's mirror — used when no handle is attached (entity deleted elsewhere). */
export async function clearLocalDoc(projectId: string, entityId: string): Promise<void> {
  if (!hasIndexedDb()) return;
  const name = localDocDbName(projectId, entityId);
  if (name === null) return;
  await detachMatching(n => n === name);
  await bestEffort(clearDocument(name), 'clear');
  forget(name);
}

/**
 * Delete every mirror belonging to one project.
 *
 * INVARIANT(security): the unit of an access refusal is the PROJECT, not the document the
 * user happened to have open. Why: a user whose access was revoked never opens the document
 * again — the app refuses it — so nothing per-entity ever runs, and a live drive found the
 * revoked text still readable straight out of IndexedDB
 * (`" CONTROL-X- OUTAGE-B-DURING SECRET-DURING-OUTAGE"`).
 */
export async function clearProjectLocalDocs(projectId: string): Promise<void> {
  const ownerId = useAppStore.getState().currentUser?.user_id;
  // No user ⇒ the soft logout already ran clearAllLocalDocs; nothing of this project is left.
  if (!ownerId) return;
  const prefix = `${DB_PREFIX}${ownerId}:${projectId}:`;
  await deleteMirrors(n => n.startsWith(prefix), 'clear');
}

/**
 * Delete the signed-in user's mirror of an entity without knowing its project — the bare
 * `/docs/:id` route learns the refusal before it ever learns which project the document
 * belongs to.
 *
 * WHY: only the current owner's copy — the refusal is about this user; copies of other
 * users are purgeForeignLocalDocs' job.
 */
export async function clearLocalDocsForEntity(entityId: string): Promise<void> {
  const ownerId = useAppStore.getState().currentUser?.user_id;
  if (!ownerId) return;
  await deleteMirrors(n => n.startsWith(`${DB_PREFIX}${ownerId}:`) && n.endsWith(`:${entityId}`), 'clear');
}

/**
 * Delete every mirror this app wrote. Called on logout — a shared machine must not keep
 * the previous user's document text readable in the next session.
 */
export async function clearAllLocalDocs(): Promise<void> {
  await deleteMirrors(() => true, 'clear');
}

/**
 * Delete every mirror not owned by `userId` — legacy 3-part names included. Called by
 * AuthGuard once per confirmed session, before any document can attach.
 */
export async function purgeForeignLocalDocs(userId: string): Promise<void> {
  const own = `${DB_PREFIX}${userId}:`;
  const dropped = await deleteMirrors(n => !n.startsWith(own), 'purge');
  if (dropped > 0) console.warn(`[local-doc-persistence] dropped ${dropped} foreign mirrors`);
}

// INVARIANT(security): a soft logout deletes every mirror, or when the next confirmed
// session belongs to another user (a session that died without a logout runs no
// handler) — purgeForeignLocalDocs. Why: the mirror is document text at rest on the
// machine, and the next user in the same browser profile must not be able to read the
// previous user's project content out of it.
registerLogoutHandler(() => {
  void clearAllLocalDocs();
});
