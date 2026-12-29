/** Auth guard — bootstraps an ALREADY-verified session: seeds the user, loads global prefs, keeps the session cookie alive. Store: setCurrentUser, loadGlobalPrefs, showToast. */
import type React from 'react';
import { useEffect, useState } from 'react';
import { apiClient } from '../api/client';
import type { User } from '../types';
import { useAppStore } from '../store/app-store';
import { useUIStore } from '../store/ui-store';
import { startSessionRefresh } from '../hooks/useSessionRefresh';
import { t } from '../i18n';

interface Props {
  /** The verified session user, from SessionRoute's probe of /auth/me.
   *  INVARIANT: the guard never verifies the session itself — mounting it means
   *  the session is already proven. Why: the probe's 200 body IS /auth/me's user,
   *  so a fetch here would be a second, serial round-trip on every cold load. The
   *  prop is required precisely so it cannot be mounted where the session is
   *  unknown. */
  user: User;
  /** Rendered while prefs load, so a cold load keeps the spinner the session probe
   *  already showed instead of blanking the screen for one prefs round-trip. */
  fallback: React.ReactNode;
  children: React.ReactNode;
}

export function AuthGuard({ user, fallback, children }: Props) {
  const setCurrentUser = useAppStore(s => s.setCurrentUser);
  // No optimistic start: SessionRoute keeps this guard mounted across crossings, so
  // it runs once per session. Children wait for prefs so the theme never flashes
  // unstyled — that gate is what `checking` is for.
  const [checking, setChecking] = useState(true);

  useEffect(() => {
    let stopRefresh: (() => void) | undefined;
    // WHY: guard against unmount-while-prefs-in-flight — without this, if the
    // component unmounts while loadGlobalPrefs is pending, cleanup runs with
    // stopRefresh still undefined and the scheduler started afterwards would leak
    // (interval + listener).
    let cancelled = false;
    setCurrentUser(user);
    void (async () => {
      // INVARIANT(security): another user's cached takes are gone before children mount
      // (`checking`), so ProjectPage's restore only ever sees this user's. Why: a session
      // that died without a logout (401, token bump, closed browser) ran no logout
      // handler. Foreign doc mirrors are purged WITHOUT waiting: the owner is in the
      // mirror's name, so this session can never open one, and a mirror still held open
      // by another user's stale tab blocks its deletion until that tab closes — awaiting
      // it would hang this session on the spinner. Dynamic imports keep y-indexeddb out
      // of the entry chunk (App.tsx ARCH).
      void import('../collab/local-doc-persistence')
        .then(m => m.purgeForeignLocalDocs(user.user_id))
        .catch((e) => {
          // WHY log-only: a mirror is addressed by owner, so a failed purge leaves data at rest, not a leak.
          console.error('[AuthGuard] foreign doc-mirror purge failed', e);
        });
      await import('../utils/recording-cache')
        .then(m => m.purgeForeignRecordings(user.user_id))
        .catch((e) => {
          // WHY log-only: listRestorable still filters by owner, so a failed purge leaves data at rest, not a leak.
          console.error('[AuthGuard] foreign recording purge failed', e);
        });
      if (cancelled) return;
      await useUIStore.getState().loadGlobalPrefs();
      if (cancelled) return;
      if (useUIStore.getState().globalPrefsFailed) {
        useAppStore.getState().showToast(t('globalPrefsNotLoaded'), 'error', { persistent: true });
      }
      // ARCH: client owns timezone detection — browsers expose IANA tz directly via
      // Intl.DateTimeFormat, while server-side guessing (Accept-Language, IP geoip)
      // is unreliable. Synced once per session if it drifts from the stored value.
      const detected = Intl.DateTimeFormat().resolvedOptions().timeZone;
      if (detected && user.timezone !== detected) {
        // WHY: timezone sync is non-critical background telemetry — failure must not block session initialization
        apiClient.put(`/users/${user.user_id}`, { timezone: detected }).catch((e) => {
          console.warn('[AuthGuard] failed to sync timezone:', e);
        });
      }
      // WHY: start the sliding-window refresh only after a confirmed session —
      // polling /me before auth would just trigger a 401 redirect loop. The scheduler
      // re-issues the cookie every 6h and on tab regain so long-lived tabs never hit
      // the hard 14-day cap. t is a stable module-level import (not a hook), so it
      // is safe to reference inside the callback without listing it as an effect dep.
      stopRefresh = startSessionRefresh({
        // WHY: honest only while SessionRoute's /auth/me probe runs per mount of this
        // guard — the flag claims the window was JUST slid. If that probe is ever
        // memoized or hoisted across mounts, the scheduler starts on a stale window
        // and the session silently loses its first slide.
        skipInitialRefresh: true,
        onTransientFailure: () => useAppStore.getState().showToast(t('serverUnavailable')),
      });
      setChecking(false);
    })();
    return () => {
      cancelled = true;
      stopRefresh?.();
    };
  }, [setCurrentUser, user]);

  if (checking) return <>{fallback}</>;
  return <>{children}</>;
}
