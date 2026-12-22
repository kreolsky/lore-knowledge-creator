/** Session slice — the signed-in user, the directory lists (users/projects), and toasts.

# ARCH (debt-paydown W6): `toast` lives with the session rather than in its own slice
# because `showToast` is the store's error channel — every other slice and the sibling-store
# reset path call it, so it must exist wherever the store does, not behind a feature slice.
#
# NOT here: `setCurrentProject` (the project-switch transition, owned by app-store.ts) and
# `accessLevel` (written by that transition).
*/
import { clearLastSavedBlobs } from '../ui-store';
import { clearUserScopedCaches } from '../logout-handlers';
import { sendTelemetry } from '../../telemetry/telemetry';
import type { AppState } from '../app-store';

export type SessionSlice = Pick<
  AppState,
  | 'currentUser'
  | 'users'
  | 'projects'
  | 'pinLocked'
  | 'unlockedDocIds'
  | 'pageLockLeftAt'
  | 'stampPageLockLeft'
  | 'clearPageLockLeft'
  | 'toast'
  | 'setUsers'
  | 'setProjects'
  | 'setCurrentUser'
  | 'setPinLocked'
  | 'addUnlockedDocId'
  | 'setUnlockedDocIds'
  | 'showToast'
  | 'clearToast'
>;

type AppSet = (
  partial: Partial<AppState> | ((state: AppState) => Partial<AppState> | AppState),
) => void;

// INVARIANT(security): the screen lock is a per-user flag in THIS browser's localStorage,
// `lore.screenLock.<user_id>`; it is set by setPinLocked(true) and removed only by
// setPinLocked(false) (the PIN screen's unlock) and the soft logout. Why: operator
// 2026-12-20 — a lock held in tab memory ended on F5 or a new tab, a casual-eyes action
// (backend/page_lock.py protection level). Per user, so another account signing in on
// this browser never reads someone else's flag; per browser, so it never locks the
// user's other devices (a stateless JWT has no session row to carry it).
const SCREEN_LOCK_PREFIX = 'lore.screenLock.';
const screenLockKey = (userId: string): string => SCREEN_LOCK_PREFIX + userId;

function writeScreenLock(userId: string | undefined, locked: boolean): void {
  if (!userId) return;
  try {
    if (locked) localStorage.setItem(screenLockKey(userId), '1');
    else localStorage.removeItem(screenLockKey(userId));
  } catch (e) {
    console.warn('[screen-lock] storage unavailable — the lock holds in this tab only', e);
  }
}

function readScreenLock(userId: string): boolean {
  try {
    return localStorage.getItem(screenLockKey(userId)) !== null;
  } catch (e) {
    console.warn('[screen-lock] storage unavailable — booting unlocked', e);
    return false;
  }
}

/**
 * Another tab changed this user's lock flag (`storage` fires only in OTHER tabs).
 *
 * INVARIANT(security): a remote flag REMOVAL reloads the tab and never calls
 * setPinLocked(false). Why: the removal also comes from a logout on another tab's PIN
 * screen; unlocking here would open the workspace with the previous store still in
 * memory. The reload re-runs the /auth/me probe: a dead session lands on the anonymous
 * page, a PIN-unlocked one boots unlocked because the flag is gone.
 */
export function applyRemoteScreenLock(e: StorageEvent, getState: () => AppState): void {
  const state = getState();
  const userId = state.currentUser?.user_id;
  if (!userId || e.key !== screenLockKey(userId)) return;
  if (e.newValue === null) {
    window.location.reload();
    return;
  }
  if (!state.pinLocked) state.setPinLocked(true);
}

export function createSessionSlice(set: AppSet, get: () => AppState): SessionSlice {
  return {
    currentUser: null,
    users: [],
    projects: [],
    // INVARIANT(security): must clear on logout. Why: a leftover pin lock would lock the next user out of the shared client.
    pinLocked: false,
    // INVARIANT(security): cleared on logout and on the app PIN lock. Why: a page opened
    // by PIN must not stay open for whoever finds the tab locked or signed out.
    unlockedDocIds: [],
    // INVARIANT(security): cleared on logout and on the app PIN lock, inline with
    // unlockedDocIds above. Why: a stamp only WIDENS what unlockedDocIds already exposes,
    // so it must never outlive that set's clears. This is the slice's OWN state — no
    // logout-handler registration (the registry is for other modules' caches).
    pageLockLeftAt: {},
    toast: null,

    setUsers: (users) => set({ users }),
    setProjects: (projects) => set({ projects }),

    // INVARIANT(security): setCurrentUser(null) is the SOFT-LOGOUT entry point — it must drop every
    // user-scoped cache, not just the user pointer.
    // Why: the tab survives a logout, so a same-tab re-login into a shared project would
    // otherwise flash the previous user's lists and saved UI blobs.
    // Adding a new user-scoped cache means registering it via registerLogoutHandler, NOT
    // adding a line here — clearUserScopedCaches fires the whole registry.
    setCurrentUser: (user) => {
      if (!user) {
        writeScreenLock(get().currentUser?.user_id, false);
        clearLastSavedBlobs();
        clearUserScopedCaches();
        set({ currentUser: null, pinLocked: false, unlockedDocIds: [], pageLockLeftAt: {} });
        return;
      }
      const flagged = readScreenLock(user.user_id);
      // WHY: a flag on a user with no PIN (the PIN was removed on another device) is
      // dropped, never honoured — the PIN screen would have no way to open.
      if (flagged && !user.has_pin) writeScreenLock(user.user_id, false);
      set(flagged && user.has_pin
        ? { currentUser: user, pinLocked: true, unlockedDocIds: [], pageLockLeftAt: {} }
        : { currentUser: user });
    },
    setPinLocked: (locked) => {
      // WHY: the lock replaces the whole tree, tearing down the collab provider — the
      // row names that trigger next to the provider's own `disconnect`.
      sendTelemetry({ category: 'collab', kind: 'pin-lock', detail: { locked } });
      writeScreenLock(get().currentUser?.user_id, locked);
      set(locked ? { pinLocked: true, unlockedDocIds: [], pageLockLeftAt: {} } : { pinLocked: false });
    },
    // PIN success is presence: besides opening the id, it ends the id's grace window
    // (a re-PIN after a lapsed window must open the page — the stamp never survives it).
    addUnlockedDocId: (docId) => set(s => {
      const hasId = s.unlockedDocIds.includes(docId);
      const hasStamp = s.pageLockLeftAt[docId] !== undefined;
      if (hasId && !hasStamp) return {};
      const pageLockLeftAt = { ...s.pageLockLeftAt };
      delete pageLockLeftAt[docId];
      return hasId ? { pageLockLeftAt } : { unlockedDocIds: [...s.unlockedDocIds, docId], pageLockLeftAt };
    }),
    setUnlockedDocIds: (docIds) => set({ unlockedDocIds: docIds }),
    // Stamp-if-ABSENT (the guard lives here, not in callers): a later navigation must not
    // freshen an already-running window — the window counts from the FIRST leave.
    stampPageLockLeft: ids => set(s => {
      let next: Record<string, number> | null = null;
      for (const id of ids) {
        if (s.pageLockLeftAt[id] !== undefined) continue;
        if (!next) next = { ...s.pageLockLeftAt };
        next[id] = Date.now();
      }
      return next ? { pageLockLeftAt: next } : {};
    }),
    clearPageLockLeft: ids => set(s => {
      let next: Record<string, number> | null = null;
      for (const id of ids) {
        if (s.pageLockLeftAt[id] === undefined) continue;
        if (!next) next = { ...s.pageLockLeftAt };
        delete next[id];
      }
      return next ? { pageLockLeftAt: next } : {};
    }),

    showToast: (message, type = 'error', options) =>
      set({ toast: { message, type, persistent: options?.persistent } }),
    clearToast: () => set({ toast: null }),
  };
}
