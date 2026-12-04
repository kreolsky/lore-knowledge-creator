/**
 * Table range clipboard (see SYSTEM: table-block in `table-block-widget.ts`): the payload a
 * selected cell range copies (`text/html` table + `text/plain` TSV, Sheets/Excel convention),
 * the grid a clipboard pastes as, and the write of that grid into a table from its top-left
 * cell — growing the table and carrying merges. `table-cell-selection-mode.ts` wires events.
 */
import type * as Y from 'yjs';
import { beginUndoGroup } from '../../../collab/document-undo';
import { cellText, unfoldSpans } from '../../../editor/paste-handler';
import {
  addColumn, addRow, ensureCell, orderedColIds, orderedRowIds, readColumnWidths, readTableModel, resolveMerges,
  setMerge, unmerge, TABLE_LOCAL_ORIGIN, type ColId, type RowId,
} from './table-block-model';
import { modelToHtml } from './table-serialize';
import type { CellRect } from './table-cell-selection';

/** A clipboard as cells: `rows[r][c]` (ragged rows padded by readers), merged areas as
 *  `[r0, c0, r1, c1]` inclusive over that grid; `fromTable` = read from an HTML table. */
export interface ClipGrid { rows: string[][]; areas: number[][]; fromTable: boolean }

export interface RangePayload { html: string; plain: string }

const tsvCell = (text: string): string => (/[\t\n"]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text);

/** The copy payload of `rect` in table `id`; null when the table is gone. */
export function rangePayload(doc: Y.Doc, id: string, rect: CellRect): RangePayload | null {
  const model = readTableModel(doc, id);
  if (!model) return null;
  const rows = model.rows.slice(rect.r0, rect.r1 + 1).map((row) => {
    const out: string[] = [];
    for (let c = rect.c0; c <= rect.c1; c++) out.push(row[c] ?? '');
    return out;
  });
  // WHY whole areas only: the selection rect is grown over every area it touches.
  const areas = resolveMerges(doc, id)
    .filter((a) => a.r0 >= rect.r0 && a.r1 <= rect.r1 && a.c0 >= rect.c0 && a.c1 <= rect.c1)
    .map((a) => ({ r0: a.r0 - rect.r0, c0: a.c0 - rect.c0, r1: a.r1 - rect.r0, c1: a.c1 - rect.c0 }));
  const sub = { columns: model.columns.slice(rect.c0, rect.c1 + 1), rows };
  return {
    html: modelToHtml(sub, areas, rect.r0 === 0),
    plain: rows.map((row) => row.map(tsvCell).join('\t')).join('\n'),
  };
}

/** TSV (quote-aware: `"…"` may hold tabs/newlines, `""` is a quote) → rows; a trailing
 *  newline does not make an extra row. */
export function parseTsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = '';
  let quoted = false;
  let atStart = true;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') { cell += '"'; i++; }
      else if (ch === '"') quoted = false;
      else cell += ch;
      continue;
    }
    if (ch === '"' && atStart) { quoted = true; atStart = false; continue; }
    atStart = false;
    if (ch === '\t') { row.push(cell); cell = ''; atStart = true; continue; }
    if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && text[i + 1] === '\n') i++;
      row.push(cell); rows.push(row); row = []; cell = ''; atStart = true;
      continue;
    }
    cell += ch;
  }
  if (!atStart || cell !== '' || row.length > 0) { row.push(cell); rows.push(row); }
  return rows;
}

/** The clipboard's top-level HTML `<table>` when it is the HTML's ONLY text (markup such as
 *  Sheets' `<style>` and wrappers aside); prose around it ⇒ null, so nothing is dropped. */
function soleTable(html: string): { dom: Document; table: HTMLTableElement } | null {
  if (!/<table[\s>]/i.test(html)) return null;
  const dom = new DOMParser().parseFromString(html, 'text/html');
  const tables = [...dom.querySelectorAll('table')].filter((el) => !el.parentElement?.closest('table'));
  if (tables.length !== 1) return null;
  const rest = dom.body.cloneNode(true) as HTMLElement;
  for (const el of rest.querySelectorAll('table, style, script')) el.remove();
  return rest.textContent?.trim() ? null : { dom, table: tables[0] };
}

/** The grid a clipboard pastes as: a sole HTML table (spans unfolded); else tabbed text as
 *  TSV; else the whole text as one cell (trailing newline trimmed). Null = nothing usable. */
export function parseClipboardGrid(html: string, plain: string): ClipGrid | null {
  const found = soleTable(html);
  if (found) {
    const areas = unfoldSpans(found.dom, found.table);
    const rows = [...found.table.rows].map((tr) => [...tr.cells].map(cellText));
    if (rows.length > 0) return { rows, areas, fromTable: true };
  }
  if (plain === '') return null;
  if (!plain.includes('\t')) return { rows: [[plain.replace(/\r?\n$/, '')]], areas: [], fromTable: false };
  const rows = parseTsv(plain);
  return rows.length > 0 ? { rows, areas: [], fromTable: false } : null;
}

/** Replace a cell's text inside the caller's transaction (a missing cell is created —
 *  `ensureCell`'s transaction joins the caller's, so its origin is the caller's). */
function writeCell(doc: Y.Doc, id: string, rowId: RowId, colId: ColId, value: string): void {
  const text = ensureCell(doc, id, rowId, colId);
  if (!text || text.toString() === value) return;
  if (text.length > 0) text.delete(0, text.length);
  if (value) text.insert(0, value);
}

/**
 * Write `grid` into table `id` with its top-left at index `(r0, c0)`, as ONE undo step:
 * missing rows/columns are appended (a new column inherits the last column's width), every
 * area intersecting the target is dissolved, cells are written, the grid's areas re-applied.
 * Returns the target rectangle's corner ids, or null when the table is gone.
 */
export function applyGrid(
  doc: Y.Doc, id: string, r0: number, c0: number, grid: ClipGrid,
): { anchor: { rowId: RowId; colId: ColId }; head: { rowId: RowId; colId: ColId } } | null {
  const height = grid.rows.length;
  const width = Math.max(1, ...grid.rows.map((r) => r.length));
  const endUndo = beginUndoGroup(doc);
  try {
    let rowIds = orderedRowIds(doc, id);
    let colIds = orderedColIds(doc, id);
    if (!rowIds || !colIds) return null;
    const missingRows = r0 + height - rowIds.length;
    const missingCols = c0 + width - colIds.length;
    if (missingRows > 0 || missingCols > 0) {
      const lastWidth = readColumnWidths(doc, id)?.at(-1)?.w ?? 0;
      // WHY one outer transaction: one render for the whole growth. Rows first: `addRow`
      // reads the column order (unchanged here), `addColumn` then fills every live row.
      doc.transact(() => {
        for (let i = 0; i < missingRows; i++) addRow(doc, id);
        for (let i = 0; i < missingCols; i++) addColumn(doc, id, lastWidth);
      }, TABLE_LOCAL_ORIGIN);
      rowIds = orderedRowIds(doc, id);
      colIds = orderedColIds(doc, id);
      if (!rowIds || !colIds) return null;
    }
    const target = { r0, c0, r1: r0 + height - 1, c1: c0 + width - 1 };
    for (const a of resolveMerges(doc, id)) {
      if (a.r0 <= target.r1 && target.r0 <= a.r1 && a.c0 <= target.c1 && target.c0 <= a.c1) {
        unmerge(doc, id, a.anchorRowId, a.anchorColId);
      }
    }
    const [rows, cols] = [rowIds, colIds];
    doc.transact(() => {
      for (let r = 0; r < height; r++) {
        for (let c = 0; c < width; c++) writeCell(doc, id, rows[r0 + r], cols[c0 + c], grid.rows[r][c] ?? '');
      }
    }, TABLE_LOCAL_ORIGIN);
    for (const [ar0, ac0, ar1, ac1] of grid.areas) {
      if (ar1 >= height || ac1 >= width) continue;
      setMerge(doc, id, rows[r0 + ar0], cols[c0 + ac0], rows[r0 + ar1], cols[c0 + ac1]);
    }
    return {
      anchor: { rowId: rows[target.r0], colId: cols[target.c0] },
      head: { rowId: rows[target.r1], colId: cols[target.c1] },
    };
  } finally {
    endUndo();
  }
}
