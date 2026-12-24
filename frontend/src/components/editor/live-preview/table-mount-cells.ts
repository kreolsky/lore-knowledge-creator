/**
 * Table mount — the cells: building a cell (static or live placeholder), the lazy cell
 * editor pool, focus/caret, find reveal, the cell menu (see SYSTEM: table-block in
 * `table-block-widget.ts`, per-DOM state in `table-mount.ts`).
 */
import { EditorView } from '@codemirror/view';
import { EditorState } from '@codemirror/state';
import * as Y from 'yjs';
import { claimNestedView, getEditorView } from '../../../editor/active-editor';
import { selectionFeedPlugin } from '../../../editor/editor-observer';
import { documentUndo } from '../../../collab/document-undo';
import { wireCellCaret, type CellCaret } from './table-cell-undo';
import { canEditView } from './widgets';
import { openNoteThread } from './link-types';
import { renderCellStatic, isPlainCellText } from './cell-static-render';
import { setCellCurrentMatch, setCellMatches, type MatchRange } from '../find-matches';
import { openCellMenu } from './table-cell-menu';
import { getCellText, ensureCell, cellKey, coveredCells, type RowId, type ColId } from './table-block-model';
import { lazyCellMounters } from './table-widget-registry';
import { cellEditorExtensions } from './table-cell-editor';
import {
  backspaceRow as backspaceRowOp,
  cellMenuEntries,
  deleteWholeTable,
  liveOrder,
  tabTarget,
  type CellOp,
  type CellOrder,
} from './table-cell-actions';
import { sameCell } from './table-cell-selection';
import type { CellSlot } from './table-cell-placeholders';
import { buildColResizeHandle } from './table-mount-handles';
import type { TableMount } from './table-mount';

/** The cell's live Y.Text, null when it was never created (reads empty). */
export function slotText(m: TableMount, slot: CellSlot): Y.Text | null {
  return m.doc ? getCellText(m.doc, m.tableId, slot.rowId, slot.colId) : null;
}

/** Build a cell hosting a nested editor bound to the cell's Y.Text. */
export function buildCell(m: TableMount, tag: 'th' | 'td', rowId: RowId, colId: ColId): HTMLElement {
  const key = cellKey(rowId, colId);
  const cell = document.createElement(tag);
  cell.dataset.rowId = rowId;
  cell.dataset.colId = colId;
  const ytext = m.doc ? getCellText(m.doc, m.tableId, rowId, colId) : null;
  const text = ytext?.toString() ?? '';
  const marks = m.painter.cellMarksFor(key);
  m.painter.trackMarks(key, marks);

  // INVARIANT (snapshot preview): a read-only host renders the captured cell TEXT
  // statically — no nested EditorView, no focus routing, no resize handle, no
  // claimNestedView. Why: every one of those is a write path (or re-points the shared
  // view registry at a preview cell); a preview is a pure viewer, so all of them are
  // closed here. The text is read from the facet-selected (preview-local) doc.
  if (m.readOnly) return buildStaticCell(m, cell, key, rowId, colId, text, marks);
  buildLiveCell(m, cell, key, rowId, colId, ytext, text, marks);
  if (tag === 'th') cell.appendChild(buildColResizeHandle(m, colId, cell));
  return cell;
}

/** Read-only host: the cell's text rendered statically (see buildCell's INVARIANT). */
function buildStaticCell(
  m: TableMount, cell: HTMLElement, key: string, rowId: RowId, colId: ColId, text: string,
  marks: readonly MatchRange[] | undefined,
): HTMLElement {
  const body = document.createElement('div');
  body.className = 'cm-table-block-cell-editor cm-table-block-cell-static';
  // Render through the SAME live-preview pipeline as the editable placeholder
  // (links collapsed, marks, ligatures) — textContent would show the raw
  // `[label](url)` source in a public share / history preview. The renderer is
  // read-only and the fragment is cloned without listeners, so this write-path
  // INVARIANT above still holds.
  body.append(renderCellStatic(text, { marks }));
  cell.appendChild(body);
  // WHY registered: a late embed-map refresh re-renders it (rerenderLazyCells) — a pure
  // static re-render, no mount path (no mousedown, no lazyCellMounters entry).
  m.cells.set(key, { rowId, colId, el: cell, host: body });
  return cell;
}

/** Editable host: focus/menu/click routing and the lazy placeholder of a live cell. */
function buildLiveCell(
  m: TableMount, cell: HTMLElement, key: string, rowId: RowId, colId: ColId,
  ytext: Y.Text | null, text: string, marks: readonly MatchRange[] | undefined,
): void {
  cell.addEventListener('focusin', () => { m.activeCell = { rowId, colId }; });
  cell.addEventListener('contextmenu', (e) => openMenu(m, e, rowId, colId));

  // INVARIANT: a click ANYWHERE in the cell goes to the cell's editor and NEVER to the
  // outer document. Why: the nested cell editors live inside the outer .cm-content, so a
  // cell mousedown bubbles up and the document editor ALSO handles it — a focus race that
  // drops the caret into the document. stopPropagation shields the outer editor.
  //
  // The cell editor is content-sized (it cannot fill a row made tall by a multi-line
  // SIBLING cell — percentage height does not resolve through a table cell whose row height
  // is content-determined), so a short cell in a tall row has dead <th>/<td> space below its
  // text. Two branches handle a click:
  //   - target inside the cell's OWN editor host (.cm-table-block-cell-editor) → already in
  //     the nested .cm-content, CM6 handles it natively (return).
  //   - target on the cell's dead space (the th/td itself) → route via posAtCoords.
  // WHY: the native branch checks `.cm-table-block-cell-editor`, NOT `.cm-content`.
  // Why: the cell lives INSIDE the outer document's .cm-content, so `closest('.cm-content')`
  // matches the OUTER content for a dead-space click (target = the th) and bails — leaving
  // the click for the outer editor, which stole focus and dropped the caret into the document
  // (the long-standing "click below text does nothing / focus leaks" bug). This focus
  // stability is also what makes the cell's thick caret render — it only draws on focus.
  cell.addEventListener('mousedown', (e) => m.selection.deferPress(e, key, { rowId, colId }), { capture: true });
  cell.addEventListener('mousedown', (e) => {
    const target = e.target as HTMLElement;
    // WHY here: a placeholder is a DOM copy with no CM6 handlers, so a press on its note
    // mark opens the thread from this listener — for a commentator too (no mount below).
    const noteId = e.button === 0 && !e.shiftKey && !e.altKey && !m.cellViews.has(key)
      ? target.closest<HTMLElement>('.cm-note-anchor')?.dataset.noteId : undefined;
    // WHY before stopPropagation: a link in a static cell reaches the host's link handler.
    if (e.button !== 0 || !canEditView(m.view)) { if (noteId) openNoteThread(noteId); return; }
    e.stopPropagation();
    if (target.closest('.cm-table-block-col-resize')) return;
    // Shift+press on ANOTHER cell (or any cell while selecting) selects; inside the focused
    // cell it stays CM6's native text-selection extend below.
    if (e.shiftKey && m.selection.shiftPressSelects({ rowId, colId })) { e.preventDefault(); return; }
    m.selection.leave();
    m.selection.armCellDrag(e, { rowId, colId });
    // Click inside an ALREADY-MOUNTED live cell editor → let CM6 handle it natively.
    // (The static placeholder also carries `.cm-table-block-cell-editor`, so guard on the
    // editor actually existing — otherwise a first click on a lazy cell would bail here.)
    if (m.cellViews.has(key) && target.closest('.cm-table-block-cell-editor')) return;
    // Dead space of the focused cell (any other cell's plain press is deferPress's) → route.
    const v = ensureCellEditor(m, rowId, colId);
    if (!v) return;
    e.preventDefault();
    const pos = v.posAtCoords({ x: e.clientX, y: e.clientY }, false) ?? v.state.doc.length;
    v.focus();
    v.dispatch({ selection: { anchor: pos } });
  });

  // ARCH (lazy editors): a cell is built as a CHEAP formatted placeholder (cell-static-render,
  // no EditorView of its own); the full nested CM6 editor — yCollab binding,
  // cell-nav keymap, reveal-at-caret — mounts ONLY on first focus (see ensureCellEditor).
  // Why: building N×M EditorViews upfront is the dominant cost of opening a table (each is
  // a CM6 state + compiled extensions + DOM); a viewed-but-unedited dataset (imported CSV)
  // mounts ~1 editor instead of N×M. The placeholder shows formatted markdown (matching the
  // "unfocused cell renders formatted" invariant), repainted when its text changes.
  const editorHost = document.createElement('div');
  editorHost.className = 'cm-table-block-cell-editor cm-table-block-cell-lazy';
  // Past the eager budget a markdown cell shows its raw text until its deferred render.
  const deferred = !isPlainCellText(text) && m.eagerRendersLeft-- <= 0;
  editorHost.append(deferred ? text : renderCellStatic(text, { notes: m.painter.cellNotes(ytext), marks }));
  if (deferred) m.painter.defer(key);
  cell.appendChild(editorHost);
  m.cells.set(key, { rowId, colId, el: cell, host: editorHost });
  lazyCellMounters.set(editorHost, () => (
    m.cells.get(key)?.host === editorHost ? ensureCellEditor(m, rowId, colId) : null
  ));
}

/**
 * Lazily mount a cell's nested CM6 editor, replacing its static placeholder. Returns the
 * existing view if already mounted, or null if the cell/host is gone (structural patch).
 *
 * INVARIANT: a placeholder always shows its cell's current text, and focusing the cell binds
 * its editor to the LIVE Y.Text.
 * Why: a peer's or an agent's edit to an unfocused cell must be seen without a click or a
 * reload. Per-cell Y.Text observers would reintroduce O(cells) wiring; the table's ONE
 * observer (`attachDoc` in `table-mount.ts`) names the changed cells and repaints only them.
 */
export function ensureCellEditor(m: TableMount, rowId: RowId, colId: ColId): EditorView | null {
  // INVARIANT(security): a host that is not editable never mounts a cell editor.
  // Why: a commentator's host has `readOnly` false and a nested editor is editable by
  // default, so a mounted cell accepts typing the server drops and the local mirror keeps.
  if (!canEditView(m.view)) return null;
  const key = cellKey(rowId, colId);
  const existing = m.cellViews.get(key);
  if (existing) return existing;
  if (!m.doc) return null;
  const host = m.cells.get(key)?.host;
  if (!host) return null; // cell dropped by a structural patch; render() owns the DOM.
  // Mounting IS the first write of a missing cell (the concurrent add-row × add-column
  // intersection) — `ensureCell` creates it outside the undo stack.
  const ytext = ensureCell(m.doc, m.tableId, rowId, colId);
  if (!ytext) return null;
  host.classList.remove('cm-table-block-cell-lazy');
  host.replaceChildren(); // drop the static markdown snapshot
  // The cell types onto the entity's document-wide undo stack (null: a doc with no entity).
  const undoManager = documentUndo(m.doc);
  if (undoManager) wireCellCaret(undoManager);
  const view = new EditorView({
    parent: host,
    state: EditorState.create({
      doc: ytext.toString(),
      extensions: cellEditorExtensions({
        cellText: ytext,
        undoManager,
        hostView: () => m.view,
        tabStep: (step) => tabStep(m, rowId, colId, step),
        backspaceRow: (cell) => backspaceRow(m, cell, rowId, colId),
        selectCell: () => m.selection.selectCell({ rowId, colId }),
      }),
    }),
  });
  m.cellViews.set(key, view);
  // The placeholder's find marks move into the live editor: mounting wiped the
  // static copy, and a mounted cell paints marks only from setCellMatches.
  const marks = m.painter.cellMarksFor(key);
  if (marks?.length) view.dispatch({ effects: setCellMatches.of(marks) });
  // The current-match class the placeholder era put on the host element dies
  // with the static copy — the live editor paints its own selected mark.
  host.classList.remove('cm-table-block-cell-current');
  const current = m.painter.currentMatch();
  if (current && current.rowId === rowId && current.colId === colId) {
    view.dispatch({ effects: setCellCurrentMatch.of({ from: current.from, to: current.to }) });
  }
  // A newly-mounted editor lays out over the next frame — re-measure so CM6 reserves the
  // cell's real height (see the cellMeasureListener WHY on overflow/clicks).
  m.view.requestMeasure();
  return view;
}

/** Tab / Shift-Tab from a cell — see `tabTarget`. Always handled (true). */
function tabStep(m: TableMount, rowId: RowId, colId: ColId, step: 1 | -1): boolean {
  const order = liveOrder(m.doc, m.tableId);
  if (!m.doc || !order) return true;
  const to = tabTarget(m.doc, m.tableId, order, rowId, colId, step, canEditView(m.view));
  if (to) focusCell(m, to.rowId, to.colId);
  return true;
}

export function focusCell(m: TableMount, rowId: RowId, colId: ColId): void {
  const area = coveredCells(m.areas, { rowIds: m.rowIds, colIds: m.colIds }).get(cellKey(rowId, colId));
  if (area) [rowId, colId] = [area.anchorRowId, area.anchorColId];
  const view = ensureCellEditor(m, rowId, colId);
  if (!view) return;
  view.focus();
  view.dispatch({ selection: { anchor: view.state.doc.length } });
}

/** The focused mounted cell as an undo caret, when its Y.Text is among `changed`. */
export function focusedCaret(m: TableMount, changed: ReadonlyMap<unknown, unknown>): CellCaret | null {
  const at = m.activeCell;
  const view = at ? m.cellViews.get(cellKey(at.rowId, at.colId)) : undefined;
  const ytext = at && view?.hasFocus && m.doc ? getCellText(m.doc, m.tableId, at.rowId, at.colId) : null;
  if (!at || !view || !ytext || !changed.has(ytext)) return null;
  const pos = Y.createRelativePositionFromTypeIndex(ytext, view.state.selection.main.head);
  return { tableId: m.tableId, rowId: at.rowId, colId: at.colId, pos };
}

/** Undo/redo of a step typed in a cell: mount it if it is a placeholder, caret back, focus. */
export function restoreCaret(m: TableMount, caret: CellCaret): void {
  const view = ensureCellEditor(m, caret.rowId, caret.colId);
  if (!view || !m.doc) return;
  const abs = Y.createAbsolutePositionFromRelativePosition(caret.pos, m.doc);
  const anchor = Math.min(abs?.index ?? view.state.doc.length, view.state.doc.length);
  view.focus();
  view.dispatch({ selection: { anchor }, scrollIntoView: true });
}

/**
 * Reach a find match inside this table — the Find panel's Next/Prev landing
 * path. Editable host: mount the cell (if not live) and select the match,
 * without focusing it, AFTER the mount's measure — a freshly mounted editor lays out over the next
 * frame, and a synchronous selection lands the caret at a stale position.
 * Where mounting is refused — viewer/commentator (canEdit false), snapshot
 * preview (static cells) — the table scrolls into view; the static cell's
 * current-mark class rides applyCurrentCellMatch (the relay's fan-out of the
 * panel's setCurrentCellMatch). False = the cell is gone (a peer removed its
 * row/column); the caller skips to the next live match.
 */
export function revealCellMatch(m: TableMount, rowId: RowId, colId: ColId, from: number, to: number): boolean {
  if (canEditView(m.view)) {
    const view = ensureCellEditor(m, rowId, colId);
    if (!view) return false;
    const key = cellKey(rowId, colId);
    requestAnimationFrame(() => {
      // Identity re-verify at fire time: a structural patch (or teardown)
      // destroyed this view after arming — never dispatch into it.
      if (m.cellViews.get(key) !== view) return;
      // WHY no view.focus(): the panel keeps focus on its Next/Previous button so
      // the next Enter cycles — a focused cell would take that Enter as a newline
      // typed into the table. The current-match mark shows where the walk landed.
      view.dispatch({ selection: { anchor: from, head: to }, scrollIntoView: true });
    });
    return true;
  }
  m.wrap?.scrollIntoView({ block: 'center' });
  return true;
}

/** The live editor of a MOUNTED cell, or null — the Find panel's single Replace
 *  goes through it so the edit is an ordinary, Ctrl+Z-undoable cell dispatch. */
export function mountedCellView(m: TableMount, rowId: RowId, colId: ColId): EditorView | null {
  return m.cellViews.get(cellKey(rowId, colId)) ?? null;
}

/** An active cell view about to die hands the slot to its host. WHY the plugin check:
 * a host mid-destroy (document switch) has dropped its plugins — never reactivate it. */
export function destroyCellView(m: TableMount, view: EditorView): void {
  if (getEditorView() === view && m.view.plugin(selectionFeedPlugin)) claimNestedView(m.view);
  view.destroy();
}

/**
 * Right-click on a cell of an editable table: insert / delete row / column / table, all
 * acting on the clicked cell. Shift+right-click keeps the native menu (spellcheck, paste).
 */
function openMenu(m: TableMount, e: MouseEvent, rowId: RowId, colId: ColId): void {
  if (e.shiftKey || !canEditView(m.view) || !m.doc) return;
  e.preventDefault();
  e.stopPropagation();
  // WHY: macOS Ctrl+click is a left press, then this — the press's deferred focus must not
  // move the caret again under the open menu.
  m.selection.endDrag();
  const order = liveOrder(m.doc, m.tableId);
  if (!order) return;
  // A right-click inside the selection keeps it; the entries still act on the clicked cell.
  const selected = m.selection.selectedCells();
  const inSelection = !!selected?.some((c) => sameCell(c, { rowId, colId }));
  if (!inSelection) m.selection.leave();
  // WHY: the menu acts on this cell — focus it (caret at the click) so the target is visible.
  const cell = inSelection ? null : ensureCellEditor(m, rowId, colId);
  if (cell) {
    const pos = cell.posAtCoords({ x: e.clientX, y: e.clientY }, false) ?? cell.state.doc.length;
    cell.focus();
    cell.dispatch({ selection: { anchor: pos } });
  }
  const run = (op: CellOp) => {
    const target = menuTarget(m, rowId, colId);
    const to = target && m.doc ? op(m.doc, target) : null;
    if (to) focusCell(m, to.rowId, to.colId);
  };
  const deleteTable = () => {
    if (m.doc && canEditView(m.view)) void deleteWholeTable(m.doc, m.tableId, m.label, m.view);
  };
  m.closeMenu = openCellMenu(e.clientX, e.clientY, cellMenuEntries(
    m.doc, m.tableId, order, rowId, colId, inSelection ? selected : null, run, deleteTable));
}

/**
 * The menu's live order when the clicked cell still exists and the user may still edit.
 * WHY null for a stale cell: a peer removed the row/column the user clicked — the row
 * they meant is already gone, so an insert/delete next to "whatever is there now" would
 * act on a row they never chose.
 */
function menuTarget(m: TableMount, rowId: RowId, colId: ColId): CellOrder | null {
  const order = canEditView(m.view) ? liveOrder(m.doc, m.tableId) : null;
  return order && order.rowIds.includes(rowId) && order.colIds.includes(colId) ? order : null;
}

/** Backspace at the start of an empty body row removes it — see `backspaceRow`. */
function backspaceRow(m: TableMount, cell: EditorView, rowId: RowId, colId: ColId): boolean {
  const order = canEditView(m.view) ? liveOrder(m.doc, m.tableId) : null;
  if (!order || !m.doc) return false;
  return backspaceRowOp(m.doc, m.tableId, order, cell, rowId, colId, (to) => focusCell(m, to.rowId, to.colId));
}
