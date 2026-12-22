/** Right-panel tab matrix: role × AI tier × PIN lock × reference scope.
 * TEST-WHY: pure-logic-edge — the tab matrix decides which privileged panels a role can reach */
import { describe, it, expect } from 'vitest';
import { resolveRightTabs, type RightTabsInput } from './right-panel-tabs';

const base: RightTabsInput = {
  accessLevel: 'full', canAi: true, pageLocked: false, isReference: false, stored: null, overlay: null,
};
const visible = (over: Partial<RightTabsInput>) => resolveRightTabs({ ...base, ...over }).visible;

describe('resolveRightTabs', () => {
  // TEST-WHY: pure-logic-edge — the tab matrix decides which privileged panels a role can reach
  it.each([
    ['full', true, ['chat', 'refs', 'notes', 'checkpoint', 'links', 'access', 'search', 'settings']],
    ['full', false, ['refs', 'notes', 'checkpoint', 'links', 'access', 'search', 'settings']],
    ['commentator', true, ['chat', 'refs', 'notes', 'links', 'search']],
    ['commentator', false, ['refs', 'notes', 'links', 'search']],
    ['readonly', true, ['refs', 'links', 'search']],
  ] as const)('%s, canAi=%s → render entries', (accessLevel, canAi, want) => {
    expect(visible({ accessLevel, canAi })).toEqual(want);
  });

  // TEST-WHY: pure-logic-edge — the tab matrix decides which privileged panels a role can reach
  it('PIN lock, reference scope, fallback and overlay edges', () => {
    expect(visible({ pageLocked: true })).toEqual(['chat', 'search', 'settings']);
    expect(visible({ accessLevel: 'readonly', pageLocked: true })).toEqual(['search']);
    expect(visible({ pageLocked: true, overlay: 'find' })).toEqual(['chat', 'search', 'settings']);
    expect(visible({ isReference: true })).toEqual(['chat', 'refs', 'notes', 'links', 'search', 'settings']);
    const r = resolveRightTabs({ ...base, accessLevel: 'commentator', canAi: false, stored: 'checkpoint' });
    expect(r.stored).toBe('notes');
    expect(r.fallback).toBe('notes');
    const locked = resolveRightTabs({ ...base, accessLevel: 'readonly', pageLocked: true, stored: 'refs' });
    expect(locked.fallback).toBeNull();
    expect(locked.stored).toBe('search');
    expect(resolveRightTabs({ ...base, stored: 'chat', overlay: 'find' }).effective).toBe('find');
    expect(resolveRightTabs({ ...base, stored: 'chat', overlay: 'checkpoint', isReference: true }).effective).toBe('chat');
  });
});
