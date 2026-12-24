/** The app store's project-scoped data: its initial values and what leaving a project returns it to. */
import type { AppState } from '../app-store';

// INVARIANT: every field that belongs to one project is declared here and nowhere else;
// setCurrentProject spreads this object when a project is left or swapped.
// Why: the two hand-kept lists it replaces drifted silently — a field missing from one keeps
// showing the previous project's data. accessLevel is absent on purpose: it starts 'full'
// and a project switch drops it to 'readonly'.
export const PROJECT_SCOPED_STATE = {
  currentDocument: null,
  currentReference: null,
  currentTable: null,
  currentTableLabel: null,
  pendingReference: null,
  referenceSourceDocId: null,
  documents: [],
  documentTree: [],
  references: [],
  referencesReloadKey: 0,
  snapshotPreview: null,
} satisfies Partial<AppState>;
