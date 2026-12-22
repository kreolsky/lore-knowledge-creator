/** Right-panel tab resolution: which tabs a role × tier × PIN lock × reference scope
 * may reach, which one renders, and which one a stale stored tab falls back to.
 * SYSTEM: capability-tiers (tab gate) — consumed by ProjectPage. Pure: no store reads. */
import type { AccessLevel } from '../types';
import type { RightTab } from '../store/ui-store';
import { isRememberedTab } from '../store/ui-store/documents-slice';
import { PAGE_BOUND_TABS } from './page-lock';

/**
 * Allowed right-panel tabs per access role × account tier.
 * INVARIANT: Right-panel tab visibility is gated by project access × account
 * tier (see SYSTEM: capability-tiers). Why: access roles must not reach privileged
 * panels via hidden UI, and a non-ai account must not reach the chat panel —
 * the server 403 (tier_required:ai) on session create/turn is the guarantee,
 * the tab list only removes the trigger, and the rendered entries are built from
 * the same set (operator 2026-12-20). Allowed sets:
 *   - full:        notes, refs, checkpoint, chat, search, links, settings, access, find
 *   - commentator: notes, refs, chat, search, links, find (no checkpoint/settings)
 *   - readonly:    refs, search, links, find (no chat/notes)
 * 'chat' drops from every set when the account's tier flag denies ai
 * (can_ai === false). Order defines the fallback when a persisted tab is no
 * longer permitted — the first REMEMBERED entry (chat/refs/notes) wins; a technical
 * tab can never be the stored tab (documents-slice INVARIANT).
 * INVARIANT: 'find' is allowed for every role so the find overlay passes the same
 * allowedTabs validation as every other tab. Why: the replace row is gated by accessLevel
 * inside FindReplacePanel, not by tab visibility — search is available to all roles.
 * It must NOT be allowedTabs[0] (the fallback), so it is appended last.
 */
function allowedRightTabs(accessLevel: AccessLevel, canAi = true): RightTab[] {
  const withTier = (tabs: RightTab[]): RightTab[] =>
    canAi ? tabs : tabs.filter(tab => tab !== 'chat');
  switch (accessLevel) {
    case 'full':
      // 'access' is full-only AND hidden when a reference is open (see `visible` below);
      // it sits beside 'checkpoint' as a document-scoped management surface.
      return withTier(['notes', 'refs', 'checkpoint', 'chat', 'search', 'links', 'settings', 'access', 'find']);
    case 'commentator':
      return withTier(['notes', 'refs', 'chat', 'search', 'links', 'find']);
    case 'readonly':
      return ['refs', 'search', 'links', 'find'];
  }
}

/** Render order of the tab bar (ProjectPage builds one entry per visible tab). */
const RENDER_ORDER: readonly RightTab[] = ['chat', 'refs', 'notes', 'checkpoint', 'links', 'access', 'find', 'search', 'settings'];

export interface RightTabsInput {
  accessLevel: AccessLevel;
  canAi: boolean;
  pageLocked: boolean;
  isReference: boolean;
  stored: RightTab | null | undefined;
  overlay: RightTab | null;
}

export interface RightTabs {
  allowed: RightTab[];
  /** Tabs with a rendered entry, in render order. */
  visible: RightTab[];
  fallback: RightTab | null;
  stored: RightTab;
  /** The rendered tab before the prefs-ready gate. */
  effective: RightTab;
}

export function resolveRightTabs(i: RightTabsInput): RightTabs {
  // INVARIANT(security): a PIN-locked page not yet opened by PIN offers only the
  // project-level tabs (chat, search, settings); every page-bound tab drops and a stored
  // one falls back like a role-forbidden tab. Why: operator request — everything bound
  // to the page (notes, refs, history, links, access, find) stays behind the PIN like its text.
  const allowed = allowedRightTabs(i.accessLevel, i.canAi)
    .filter(tab => !(i.pageLocked && (PAGE_BOUND_TABS as readonly string[]).includes(tab)));
  // A reference open in the main area hides the doc-scoped checkpoint/access; the find
  // tab is ephemeral — rendered only while it is the live overlay.
  const visible = RENDER_ORDER.filter(tab => allowed.includes(tab)
    && !(i.isReference && (tab === 'checkpoint' || tab === 'access'))
    && (tab !== 'find' || i.overlay === 'find'));
  // The fallback for a stored tab this role no longer permits: the first allowed REMEMBERED
  // tab, null when role × PIN lock leave none (a readonly role on a locked page keeps only
  // search). Why: the fallback is persisted (ProjectPage effect) and only a remembered tab is
  // storable — a technical one would be taken as an overlay and the effect would re-fire.
  const fallback = allowed.find(isRememberedTab) ?? null;
  // INVARIANT: validate persisted rightPanelTab against the role-allowed set. Why: a persisted
  // tab can become disallowed by a role change; validating against the allowed set prevents
  // rendering a tab the user can't access — the saved tab falls back to the fallback tab (or
  // the first allowed one when no remembered tab is permitted).
  const stored = i.stored && allowed.includes(i.stored) ? i.stored : (fallback ?? allowed[0]);
  // The rendered tab: the live technical overlay when its entry is rendered, else the
  // stored tab. Why resolve against the entries: a reference open in the main area hides
  // checkpoint/access and a PIN-locked page hides the page-bound tabs — an overlay whose
  // entry vanished must fall back to the stored tab, not mount an empty right panel.
  const effective = i.overlay && visible.includes(i.overlay) ? i.overlay : stored;
  return { allowed, visible, fallback, stored, effective };
}
