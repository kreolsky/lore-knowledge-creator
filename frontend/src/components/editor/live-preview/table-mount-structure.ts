/**
 * Table mount — the structural patch: the id-keyed rows/columns/cells, merged areas and
 * column widths (see SYSTEM: table-block and its ARCH (id-keyed DOM) in
 * `table-block-widget.ts`, per-DOM state in `table-mount.ts`).
 */
import {
  cellKey,
  coveredCells,
  type MergeArea,
  type ColumnWidth,
  type RowId,
  type ColId,
} from './table-block-model';
import { reconcileChildren, sameIds } from './dom-reconcile';
import type { CellSlot } from './table-cell-placeholders';
import { buildCell, destroyCellView, focusCell } from './table-mount-cells';
import { buildBox } from './table-mount-handles';
import type { TableMount } from './table-mount';

/**
 * Markdown cells rendered synchronously when a table is built; the rest are upgraded from
 * raw text in time slices after the table is on screen. Plain-text cells never count (they
 * cost a text node). WHY a budget: a markdown placeholder costs a CM6 dispatch (~0.3ms), so a
 * large imported table rendered all at once delayed opening the document by seconds; the
 * top of the table (what is on screen first) is formatted immediately.
 */
const EAGER_MARKDOWN_RENDERS = 200;

/** An empty table skeleton (colgroup/thead/tbody) in its box; `patchStructure` then
 *  fills it. */
export function buildFresh(m: TableMount): void {
  m.painter.startBuild(); // WHY: the build may follow a remote sync that resolved pending anchors.
  m.eagerRendersLeft = EAGER_MARKDOWN_RENDERS;
  const table = document.createElement('table');
  table.className = 'cm-table-block';
  m.colgroupEl = table.appendChild(document.createElement('colgroup'));
  m.theadEl = table.appendChild(document.createElement('thead'));
  m.tbodyEl = table.appendChild(document.createElement('tbody'));
  m.tableEl = table;
  m.boxEl = buildBox(m, table);
  m.wrap!.replaceChildren(m.boxEl);
}

/**
 * Bring the DOM to `rowIds` × `colIds`: drop the cells of removed rows/columns, build
 * the cells of new ones, and move what moved (`reconcileChildren`). Returns false when
 * neither axis changed (a width write).
 */
export function patchStructure(m: TableMount, rowIds: RowId[], colIds: ColId[]): boolean {
  const colsChanged = !sameIds(colIds, m.colIds);
  const rowsChanged = !sameIds(rowIds, m.rowIds);
  m.rowIds = rowIds;
  m.colIds = colIds;
  if (!colsChanged && !rowsChanged) return false;

  const liveRows = new Set<string>(rowIds);
  const liveCols = new Set<string>(colIds);
  for (const rid of [...m.rowEls.keys()]) if (!liveRows.has(rid)) dropRow(m, rid);
  for (const [cid, col] of [...m.colEls]) {
    if (liveCols.has(cid)) continue;
    col.remove();
    m.colEls.delete(cid);
    m.colHandles.delete(cid);
    dropCells(m, (slot) => slot.colId === cid);
  }
  // The header is the first row in order: when it changes, the old header's cells must
  // become `td` and the new one's `th` (with resize handles) — both rows are rebuilt.
  const head = rowIds[0];
  if (m.headRowId !== null && m.headRowId !== head) {
    dropRow(m, m.headRowId);
    dropRow(m, head);
  }
  m.headRowId = head;

  reconcileChildren(m.colgroupEl!, colIds.map((cid) => colEl(m, cid)));
  const trs = rowIds.map((rid) => {
    const fresh = !m.rowEls.has(rid);
    const tr = rowEl(m, rid);
    if (fresh || colsChanged) {
      const tag = rid === head ? 'th' : 'td';
      reconcileChildren(tr, colIds.map((cid) => m.cells.get(cellKey(rid, cid))?.el ?? buildCell(m, tag, rid, cid)));
    }
    return tr;
  });
  reconcileChildren(m.theadEl!, trs.slice(0, 1));
  reconcileChildren(m.tbodyEl!, trs.slice(1));
  return true;
}

function colEl(m: TableMount, colId: ColId): HTMLTableColElement {
  let col = m.colEls.get(colId);
  if (!col) {
    col = document.createElement('col');
    col.dataset.colId = colId;
    m.colEls.set(colId, col);
  }
  return col;
}

function rowEl(m: TableMount, rowId: RowId): HTMLTableRowElement {
  let tr = m.rowEls.get(rowId);
  if (!tr) {
    tr = document.createElement('tr');
    tr.dataset.rowId = rowId;
    m.rowEls.set(rowId, tr);
  }
  return tr;
}

/** Remove one row's `tr` and every cell in it. */
function dropRow(m: TableMount, rowId: RowId): void {
  const tr = m.rowEls.get(rowId);
  if (!tr) return;
  dropCells(m, (slot) => slot.rowId === rowId);
  tr.remove();
  m.rowEls.delete(rowId);
}

/** Destroy the cells matching `pred`: their mounted editors, hosts and DOM. */
function dropCells(m: TableMount, pred: (slot: CellSlot) => boolean): void {
  for (const [key, slot] of [...m.cells]) {
    if (!pred(slot)) continue;
    const view = m.cellViews.get(key);
    if (view) destroyCellView(m, view);
    m.cellViews.delete(key);
    m.cells.delete(key);
    m.painter.forget(key);
    slot.el.remove();
  }
}

/**
 * Style the merged areas: the anchor spans its area, every covered cell is hidden
 * (`cm-table-cell-covered`) and loses a mounted editor, focus going to the anchor.
 * WHY hidden, not removed: the id-keyed patch keeps one element per (row, column); a
 * hidden cell leaves the table layout like an absent one.
 */
export function applyMerges(m: TableMount, areas: MergeArea[], sig: string): void {
  m.areas = areas;
  m.mergeSig = sig;
  for (const key of m.spanned) {
    const el = m.cells.get(key)?.el as HTMLTableCellElement | undefined;
    if (!el) continue;
    el.colSpan = 1;
    el.rowSpan = 1;
    el.classList.remove('cm-table-cell-covered');
  }
  m.spanned.clear();
  const order = { rowIds: m.rowIds, colIds: m.colIds };
  for (const a of areas) {
    const key = cellKey(a.anchorRowId, a.anchorColId);
    const el = m.cells.get(key)?.el as HTMLTableCellElement | undefined;
    if (!el) continue;
    el.colSpan = a.c1 - a.c0 + 1;
    el.rowSpan = a.r1 - a.r0 + 1;
    m.spanned.add(key);
  }
  const reveal: string[] = [];
  for (const [key, area] of coveredCells(areas, order)) {
    const slot = m.cells.get(key);
    if (!slot) continue;
    slot.el.classList.add('cm-table-cell-covered');
    m.spanned.add(key);
    const view = m.cellViews.get(key);
    if (!view) continue;
    const hadFocus = view.hasFocus;
    destroyCellView(m, view);
    m.cellViews.delete(key);
    slot.host.classList.add('cm-table-block-cell-lazy');
    reveal.push(key);
    if (hadFocus) focusCell(m, area.anchorRowId, area.anchorColId);
  }
  // A destroyed editor leaves its host empty — repaint it as a placeholder for an unmerge.
  m.painter.repaintLazy(reveal);
}

/** The one width rule: every column is px (no auto columns), table and box are `<sum>px`. */
export function applyColumnWidths(m: TableMount, widths: ColumnWidth[]): void {
  const table = m.tableEl;
  if (!table) return;
  for (const { id, w } of widths) {
    const col = m.colEls.get(id);
    if (col) col.style.width = `${w}px`;
  }
  const sum = widths.reduce((total, c) => total + c.w, 0);
  table.style.width = `${sum}px`;
  // WHY the extra px: collapsed outer borders render the table 1px past its columns. A
  // box of exactly `sum` would give every table a scrollbar.
  if (m.boxEl) m.boxEl.style.width = `${sum + 1}px`;
  // WHY min(): a plain px width enters .cm-content's min-content and widens the whole
  // document; the percentage drops that contribution, so the table scrolls inside itself.
  if (m.wrap) m.wrap.style.width = `min(100%, ${sum + 1}px)`;
}

/** Drop every cell and the table DOM state; the next render() builds fresh. */
export function resetTable(m: TableMount): void {
  m.endResize?.(); // a drag's handle goes with the DOM — see the startResize INVARIANT
  for (const view of m.cellViews.values()) destroyCellView(m, view);
  m.cellViews.clear();
  m.cells.clear();
  m.rowEls.clear();
  m.colEls.clear();
  m.colHandles.clear();
  m.placedHandles.clear();
  m.rowIds = [];
  m.colIds = [];
  m.areas = [];
  m.mergeSig = '';
  m.spanned.clear();
  m.headRowId = null;
  m.painter.reset();
  m.tableEl = null;
  m.colgroupEl = null;
  m.theadEl = null;
  m.tbodyEl = null;
  m.closeMenu?.();
  m.boxEl = null;
  m.selection.reset();
}
