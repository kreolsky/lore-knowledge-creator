/** The document tree's folds: the stored list, its two actions, and whether the list is known yet. */
import { useShallow } from 'zustand/react/shallow';
import { useUIStore } from '../store/ui-store';

export function useTreeFolds() {
  return useUIStore(useShallow(s => ({
    collapsedDocIds: s.collapsedDocIds,
    toggleDocExpanded: s.toggleDocExpanded,
    expandDocs: s.expandDocs,
    // INVARIANT: rows render only once the stored folds are known.
    // Why: an empty fold list means "everything open", so an early render shows the whole
    // tree unfolded and then snaps shut. The public page stores no folds and never waits.
    foldsKnown: s.isPublicShare || s.projectPrefsLoaded,
  })));
}
