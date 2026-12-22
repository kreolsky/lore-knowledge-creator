/** Module-level registries of mounted tables: wrap → mount, row counts, lazy cell mounters, pending focus. */
import type { EditorView } from '@codemirror/view';
import type { TableMount } from './table-mount';

/** tableId queued by `insertTable` to receive focus when its widget first mounts. */
let pendingFocusTableId: string | null = null;
export function requestTableFocus(tableId: string): void {
  pendingFocusTableId = tableId;
}

/** True once for the widget of the table queued by `requestTableFocus`; clears the queue. */
export function takeTableFocus(tableId: string): boolean {
  if (pendingFocusTableId !== tableId) return false;
  pendingFocusTableId = null;
  return true;
}

/** Cell editor host → its click mount path (`ensureCellEditor`), so a drag hovering a
 * never-focused cell can mount it (drop-target.editorDropPoint). WeakMap: a structural
 * patch replaces the host, and the dead one must be collectable. */
export const lazyCellMounters = new WeakMap<HTMLElement, () => EditorView | null>();

/** Mount (or return) the cell editor of a placeholder host; null for a host that is
 * stale after a patch or belongs to no editable cell. */
export function mountLazyCell(host: Element): EditorView | null {
  const mount = lazyCellMounters.get(host as HTMLElement);
  return mount ? mount() : null;
}

/** Wrap → its mount — the ONLY way from a DOM to its per-DOM state (see the
 *  INVARIANT(data-loss) in table-mount.ts releaseMount). */
export const mountsByWrap = new WeakMap<HTMLElement, TableMount>();

/** Last rendered row count per table id — `estimatedHeight`, which CM6's height map reads
 *  for widgets with no DOM (evicted, or an eq() instance that never built one). */
export const rowCountByTable = new Map<string, number>();

/** The live mount for a table id, or null — CM6 renders a block widget's DOM
 *  only near the viewport, so a table scrolled out of view has no wrap in
 *  view.dom (and an unanchored/missing table never had one). */
export function findTableMount(view: EditorView, tableId: string): TableMount | null {
  const wrap = view.dom.querySelector<HTMLElement>(
    `.cm-table-block-wrap[data-table-id="${CSS.escape(tableId)}"]`);
  return wrap ? mountsByWrap.get(wrap) ?? null : null;
}
