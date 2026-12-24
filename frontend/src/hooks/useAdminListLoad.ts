/** Loading of an admin section's list: once on mount and on `reload`, a failure shown as a toast and as `loadFailed`. */

import { useCallback, useEffect, useRef, useState } from 'react';
import { useAppStore } from '../store/app-store';
import { useTranslation } from '../i18n';

/** `load` fetches and commits the section's own state; a throw is the failure. */
export function useAdminListLoad(load: () => Promise<void>) {
  const { t } = useTranslation();
  const [loadFailed, setLoadFailed] = useState(false);
  // WHY refs: the mount effect depends on reload, so a new `load` closure or a language
  // switch must not change its identity — either would refetch the list.
  const loadRef = useRef(load);
  loadRef.current = load;
  const tRef = useRef(t);
  tRef.current = t;

  const reload = useCallback(async () => {
    try {
      await loadRef.current();
      setLoadFailed(false);
    } catch {
      setLoadFailed(true);
      useAppStore.getState().showToast(tRef.current('adminListLoadFailed'), 'error');
    }
  }, []);

  useEffect(() => { void reload(); }, [reload]);

  return { loadFailed, reload };
}
