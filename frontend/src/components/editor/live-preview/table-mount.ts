/**
 * Table mount — the per-DOM state of one rendered table (see SYSTEM: table-block in
 * `table-block-widget.ts`): built by the widget's toDOM, found by its wrap through
 * `mountsByWrap`, released by destroy() of THAT wrap. Structure, cells and handles live in
 * `table-mount-structure.ts`, `table-mount-cells.ts`, `table-mount-handles.ts`.
 */
import type { EditorView } from '@codemirror/view';
import * as Y from 'yjs';
import { subscribeEntityHandle } from '../../../collab/active-handle-registry';
import { getActiveHandle, getViewEntity } from '../../../editor/active-editor';
import { registerCellCaretHost } from './table-cell-undo';
import { canEditView } from './widgets';
import { useNoteChatStore } from '../../../store/note-chat-store';
import { atomicRangeAt } from './atomic-delete-guard';
import { tableDocSource } from './table-doc-source';
import { currentCellMatchField } from '../find-matches';
import { t } from '../../../i18n';
import {
  getTablesMap,
  tableFormatUnknown,
  orderedRowIds,
  orderedColIds,
  readColumnWidths,
  resolveMerges,
  type MergeArea,
  type RowId,
  type ColId,
} from './table-block-model';
import { deleteTableFromDoc } from './table-document-ops';
import { mountsByWrap, rowCountByTable, takeTableFocus } from './table-widget-registry';
import { createCellSelectionMode, type CellSelectionMode } from './table-cell-selection-mode';
import { createPlaceholderPainter, type CellSlot, type PlaceholderPainter } from './table-cell-placeholders';
import { ensureCellEditor, focusCell, focusedCaret, restoreCaret, slotText } from './table-mount-cells';
import { applyColumnWidths, applyMerges, buildFresh, patchStructure, resetTable } from './table-mount-structure';
import { placeHeaderHandles } from './table-mount-handles';

/** One rendered table: its wrap, bound doc, subscriptions and cached DOM. */
export interface TableMount {
  readonly tableId: string;
  readonly label: string;
  readonly view: EditorView;
  /** The mount's wrap; null once released. */
  wrap: HTMLElement | null;
  doc: Y.Doc | null;
  /** True on a read-only host (snapshot preview) → static cells, no write affordances. */
  readOnly: boolean;
  unobserve: (() => void) | null;
  /** Entity-handle late-bind subscription — dropped on release. */
  unsubEntity: (() => void) | null;
  /** Note-list subscription — repaints noted placeholders; dropped on release. */
  unsubNotes: (() => void) | null;
  /** Registration as a cell-caret host of the undo stack (see table-cell-undo); dropped on release. */
  unregisterCaret: (() => void) | null;
  tableEl: HTMLTableElement | null;
  colgroupEl: HTMLElement | null;
  theadEl: HTMLElement | null;
  tbodyEl: HTMLElement | null;
  boxEl: HTMLElement | null;
  /** Row / column ids in the order last rendered (the model's cached arrays). */
  rowIds: RowId[];
  colIds: ColId[];
  /** The row rendered as the header (`th` cells) — the first row in order. */
  headRowId: RowId | null;
  rowEls: Map<RowId, HTMLTableRowElement>;
  colEls: Map<ColId, HTMLTableColElement>;
  /** Every rendered cell, keyed by `cellKey(rowId, colId)`. */
  cells: Map<string, CellSlot>;
  /** One nested EditorView per MOUNTED cell, keyed by `cellKey`. Lazily mounted (see ensureCellEditor). */
  cellViews: Map<string, EditorView>;
  /** Accepted merged areas as last rendered, their signature, and the cells they styled. */
  areas: MergeArea[];
  mergeSig: string;
  spanned: Set<string>;
  /** Each header column's resize handle, and those currently placed inside a merged header. */
  colHandles: Map<ColId, HTMLElement>;
  placedHandles: Map<HTMLElement, ColId>;
  /** Remaining synchronous markdown renders for the table being built. */
  eagerRendersLeft: number;
  /** Last focused cell — the undo caret's source; null = none yet. */
  activeCell: { rowId: RowId; colId: ColId } | null;
  /** Closer of the column/scale drag in progress (idempotent); null when none. */
  endResize: (() => void) | null;
  /** Closer of the open cell context menu; null when none. */
  closeMenu: (() => void) | null;
  /** Unmounted cells' placeholder painting (table-cell-placeholders.ts). */
  readonly painter: PlaceholderPainter;
  /** Cell selection mode (table-cell-selection-mode.ts). */
  readonly selection: CellSelectionMode;
}

/** Build the mount of a fresh wrap for `view` and bind its doc — the widget's toDOM. */
export function mountTable(view: EditorView, tableId: string, label: string): HTMLElement {
  const wrap = document.createElement('div');
  wrap.className = 'cm-table-block-wrap';
  wrap.setAttribute('data-table-id', tableId);
  const m = createMount(view, tableId, label, wrap);
  mountsByWrap.set(wrap, m);
  m.unregisterCaret = registerCellCaretHost({
    tableId,
    boundDoc: () => m.doc,
    focusedCaret: (changed) => focusedCaret(m, changed),
    restoreCaret: (caret) => restoreCaret(m, caret),
    isVisible: () => !!m.wrap?.isConnected && m.wrap.getClientRects().length > 0,
  });
  wireWrap(m, wrap);
  bindDoc(m);
  if (takeTableFocus(tableId)) {
    requestAnimationFrame(() => {
      const rowId = m.rowIds[0];
      const colId = m.colIds[0];
      if (rowId && colId) focusCell(m, rowId, colId);
    });
  }
  return wrap;
}

function createMount(view: EditorView, tableId: string, label: string, wrap: HTMLElement): TableMount {
  const cells = new Map<string, CellSlot>();
  const cellViews = new Map<string, EditorView>();
  const painter = createPlaceholderPainter({
    tableId,
    view: () => view,
    doc: () => m.doc,
    readOnly: () => m.readOnly,
    cells,
    cellViews,
    slotText: (slot) => slotText(m, slot),
  });
  // WHY seeded: the panel's current cell match outlives this DOM (eviction, scroll-back),
  // and the relay only pushes it when it changes.
  const current = view.state.field(currentCellMatchField, false);
  if (current?.tableId === tableId) painter.applyCurrentCellMatch(current);
  const selection = createCellSelectionMode({
    tableId,
    wrap: () => m.wrap,
    doc: () => m.doc,
    canEdit: () => canEditView(view),
    order: () => ({ rowIds: m.rowIds, colIds: m.colIds }),
    areas: () => m.areas,
    activeCell: () => m.activeCell,
    cellEl: (key) => cells.get(key)?.el,
    cellView: (key) => cellViews.get(key),
    ensureCellEditor: (rowId, colId) => ensureCellEditor(m, rowId, colId),
    focusCell: (rowId, colId) => focusCell(m, rowId, colId),
    placeCaretAfterTable: () => placeCaretAfterTable(m),
    repaintLazy: (keys) => painter.repaintLazy(keys),
  });
  const m: TableMount = {
    tableId, label, view, wrap,
    doc: null, readOnly: false,
    unobserve: null, unsubEntity: null, unsubNotes: null, unregisterCaret: null,
    tableEl: null, colgroupEl: null, theadEl: null, tbodyEl: null, boxEl: null,
    rowIds: [], colIds: [], headRowId: null,
    rowEls: new Map(), colEls: new Map(), cells, cellViews,
    areas: [], mergeSig: '', spanned: new Set(),
    colHandles: new Map(), placedHandles: new Map(),
    eagerRendersLeft: 0, activeCell: null, endResize: null, closeMenu: null,
    painter, selection,
  };
  return m;
}

function wireWrap(m: TableMount, wrap: HTMLElement): void {
  wrap.addEventListener('mousedown', (e) => placeCaretBeside(m, e));
  wrap.addEventListener('keydown', (e) => m.selection.onKey(e));
  for (const type of ['copy', 'cut'] as const) wrap.addEventListener(type, (e) => m.selection.onClipboard(e));
  // WHY capture: an ancestor's capture listener runs before the edited cell's CM6 paste
  // handler, so a consumed table paste never lands in the cell as text first.
  wrap.addEventListener('keydown', (e) => m.selection.onKeyCapture(e), { capture: true });
  wrap.addEventListener('paste', (e) => m.selection.onPasteCapture(e), { capture: true });
  wrap.addEventListener('focusout', (e) => {
    if (e.target !== wrap || !m.selection.active()) return;
    // WHY deferred: a window switch blurs the wrap but leaves it the active element — the
    // selection survives that; focus moving anywhere else ends it.
    setTimeout(() => { if (document.activeElement !== wrap && !m.selection.ownsFocus()) m.selection.leave(); }, 0);
  });
}

function bindDoc(m: TableMount): void {
  const view = m.view;
  // WHY: prefer the facet doc (snapshot preview's captured tables) over the live
  // handle so a preview renders ITS table state, not the editor's current one.
  m.doc = view.state.facet(tableDocSource);
  m.readOnly = view.state.readOnly;

  if (m.doc) {
    attachDoc(m, m.doc);
    return;
  }
  // ARCH (split view): resolve the view's OWN entity — the focused slot may be
  // null or hold the OTHER column's handle at this moment. Late-bind: subscribe
  // to the entity's handle; the FIRST non-null ENTITY handle binds.
  // INVARIANT: never bind the first non-null SLOT value. Why: in split view the
  // slot routinely holds the primary's handle while this widget lives in the
  // secondary column — binding it renders this table against the wrong ydoc
  // (shape miss → the destructive "remove anchor?" affordance on a healthy
  // table).
  const entityId = getViewEntity(view);
  if (entityId) {
    // WHY: the subscription lives for the MOUNT's lifetime, not just until the
    // first bind — a REPLACED entity handle (re-join landing a new ydoc for the
    // same entity) must re-bind. releaseMount() drops the subscription.
    m.unsubEntity = subscribeEntityHandle(entityId, (handle) => {
      if (!handle?.ydoc || m.doc === handle.ydoc) return;
      if (m.doc) {
        // Replacement: drop the old map observer AND the DOM built from the old
        // ydoc — its ids name the old doc's rows, so a patch would mix the two.
        m.unobserve?.();
        resetTable(m);
      }
      attachDoc(m, handle.ydoc);
    });
  } else {
    // No `viewEntity` provider (PublicEditor, nested transclusion views): one-shot
    // slot read — blank until a remount if the handle has not landed yet.
    const ydoc = getActiveHandle()?.ydoc ?? null;
    if (ydoc) attachDoc(m, ydoc);
  }
  render(m); // no-op without a doc; observer attaches via the subscription
}

/**
 * A press on the wrap's empty part (its padding) places the document's caret
 * beside the table: before it from above the box, after it otherwise.
 * WHY by hand: `ignoreEvent` is true, so CM6 drops this press.
 * WHY the whole scroller is excluded: it holds the cells, which take their own presses,
 * and its own scrollbar, whose drag must not move the caret.
 */
function placeCaretBeside(m: TableMount, e: MouseEvent): void {
  const view = m.view;
  if (e.button !== 0 || !canEditView(view)) return;
  if ((e.target as HTMLElement).closest('.cm-table-block-scroll, .cm-image-resize-handle, button')) return;
  const range = atomicRangeAt(view.state, view.posAtDOM(e.currentTarget as HTMLElement));
  if (!range) return;
  e.preventDefault();
  const above = m.boxEl && e.clientY < m.boxEl.getBoundingClientRect().top;
  view.focus();
  view.dispatch({ selection: { anchor: above ? range.from : range.to } });
}

/** The host caret right after the table, host focused. */
function placeCaretAfterTable(m: TableMount): void {
  const view = m.view;
  if (!m.wrap) return;
  const range = atomicRangeAt(view.state, view.posAtDOM(m.wrap));
  view.focus();
  if (range) view.dispatch({ selection: { anchor: range.to } });
}

/** Editability dropped: mounted cells go back to placeholders. A no-op if it returned. */
export function dropCellEditors(m: TableMount): void {
  if (canEditView(m.view) || m.cellViews.size === 0) return;
  resetTable(m); // WHY a fresh build: render() otherwise sees the same ids and keeps the dead hosts.
  render(m);
}

/** Re-queue every unmounted markdown placeholder for a deferred re-render — its embeds
 *  may resolve differently now (see cellLinkContextRelay). */
export function rerenderLazyCells(m: TableMount): void {
  if (!m.doc) return;
  m.painter.requeueMarkdown();
}

/** The `cells` keys of `tableId` whose text was edited, created, replaced or removed. */
function changedCellKeys(events: readonly Y.YEvent<Y.AbstractType<unknown>>[], tableId: string): string[] {
  const keys = new Set<string>();
  for (const event of events) {
    const [id, part, key] = event.path;
    if (id !== tableId || part !== 'cells') continue;
    if (key !== undefined) keys.add(String(key));
    else event.changes.keys.forEach((_, changed) => keys.add(changed));
  }
  return [...keys];
}

/** Bind the live ydoc: attach the whole-map observer, then render. */
function attachDoc(m: TableMount, doc: Y.Doc): void {
  m.doc = doc;
  // Watch the WHOLE tables map: the anchor and the model can sync in separate ticks,
  // and structural ops (add/remove/move row/col) must patch the cells.
  const tables = getTablesMap(doc);
  // WHY render first: it rebuilds what moved; the repaint then covers the cells it kept.
  const cb = (events: Y.YEvent<Y.AbstractType<unknown>>[]) => {
    render(m);
    m.painter.repaintLazy(changedCellKeys(events, m.tableId));
  };
  tables.observeDeep(cb);
  m.unobserve = () => tables.unobserveDeep(cb);
  m.unsubNotes ??= useNoteChatStore.subscribe((next, prev) => {
    if (next.sessions !== prev.sessions) m.painter.refreshNotedPlaceholders();
  });
  render(m);
}

/** Render (build or patch) the table from the current model. */
function render(m: TableMount): void {
  const wrap = m.wrap;
  const doc = m.doc;
  if (!wrap || !doc) return; // mount race — observer attaches; re-render later.

  // INVARIANT(data-loss): an existing table in an unreadable format renders an explicit
  // error, never an empty grid. Why: see `tableFormatUnknown` — an empty table is a lie
  // the user would "fix" by typing into it.
  const entry = getTablesMap(doc).get(m.tableId);
  if (entry !== undefined && tableFormatUnknown(entry)) {
    resetTable(m);
    rowCountByTable.set(m.tableId, 0);
    wrap.replaceChildren(renderError(t('tableBlockUnknownFormat')));
    return;
  }

  const rowIds = orderedRowIds(doc, m.tableId);
  const colIds = orderedColIds(doc, m.tableId);
  if (!rowIds || !colIds || rowIds.length === 0) {
    resetTable(m);
    rowCountByTable.set(m.tableId, 0);
    // Readonly (preview): a missing model means the checkpoint did not capture this
    // table's state (legacy) — show a distinct, non-actionable placeholder, not the
    // editable "remove anchor?" affordance (a preview can't edit).
    wrap.replaceChildren(m.readOnly ? renderError(t('tableBlockSnapshotMissing')) : renderMissing(m));
    return;
  }

  // Same arrays → a cell-text edit: yCollab patches a mounted cell, the observer in
  // `attachDoc` repaints an unmounted one. The order cache
  // hands back new arrays on any axis write (a width drag included), so this is exact.
  // Merged areas resolve over the order; a merge/unmerge changes no axis, so its
  // signature is checked beside the arrays.
  const areas = resolveMerges(doc, m.tableId);
  const mergeSig = areas.map((a) => `${a.anchorRowId}:${a.anchorColId}:${a.r1}:${a.c1}:${a.r0}:${a.c0}`).join('|');
  const sameOrder = rowIds === m.rowIds && colIds === m.colIds;
  if (m.tableEl && sameOrder && mergeSig === m.mergeSig) return;

  if (!m.tableEl) buildFresh(m);
  const patched = patchStructure(m, rowIds, colIds);
  const mergesChanged = patched || mergeSig !== m.mergeSig;
  if (mergesChanged) applyMerges(m, areas, mergeSig);
  if (!sameOrder) applyColumnWidths(m, readColumnWidths(doc, m.tableId) ?? []);
  if (mergesChanged || !sameOrder) placeHeaderHandles(m);
  if (!patched) {
    if (mergesChanged) { m.selection.repaint(); m.view.requestMeasure(); }
    return; // widths-only or merges-only change
  }
  // The menu names rows/columns of the shape it opened on.
  m.closeMenu?.();
  rowCountByTable.set(m.tableId, rowIds.length);
  // A patch may have recreated the current cell's host (a header swap) — re-apply the
  // panel's current cell match; idempotent on untouched cells.
  const current = m.painter.currentMatch();
  if (current) m.painter.applyCurrentCellMatch(current);
  // Rebuilt cells lose their classes; a removed anchor/head row or column ends the selection.
  m.selection.repaint();
  m.painter.scheduleDeferredRenders();
  // New cell hosts lay out over the next frame — re-measure so CM6 reserves the
  // table's real height (see the cellMeasureListener WHY on overflow/clicks).
  requestAnimationFrame(() => m.view.requestMeasure());
}

/** Orphan anchor (no model / broken model) → explicit inline error + remove affordance. */
function renderMissing(m: TableMount): HTMLElement {
  const box = renderError(`${t('tableBlockMissing')} — ${t('tableBlockMissingHint')}`);
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'cm-table-block-remove';
  btn.textContent = t('tableBlockRemove');
  btn.addEventListener('mousedown', (e) => {
    e.preventDefault();
    if (m.doc && canEditView(m.view)) deleteTableFromDoc(m.doc, m.tableId, m.label);
  });
  box.appendChild(btn);
  return box;
}

/**
 * A non-actionable inline error: the snapshot-preview missing-model state (the
 * checkpoint did not capture this table) and the "unknown format" state. Distinct
 * from `renderMissing` — no "remove anchor?" button — and a message that names the
 * real cause, so it is visibly different from an empty table (no-silent-degradation).
 */
function renderError(message: string): HTMLElement {
  const box = document.createElement('div');
  box.className = 'cm-table-block-error';
  const msg = document.createElement('span');
  msg.textContent = message;
  box.appendChild(msg);
  return box;
}

/** Drop every subscription and the cached table DOM of this mount — destroy() of its wrap. */
export function releaseMount(m: TableMount): void {
  m.unobserve?.();
  m.unobserve = null;
  m.unsubEntity?.();
  m.unsubEntity = null;
  m.unsubNotes?.();
  m.unsubNotes = null;
  m.unregisterCaret?.();
  m.unregisterCaret = null;
  // INVARIANT(data-loss): subscriptions and the cached table DOM belong to ONE wrap (its
  // mount), released only by destroy() of THAT wrap via `mountsByWrap`, in either CM6 order.
  // Why: no per-DOM state may live on the widget instance — with a stale tableEl, render() takes the same-ids fast path against the STALE node
  // and appends nothing to the new wrap; and a late destroy of the old DOM would reset the
  // table and drop the NEW wrap's subscriptions — either way the anchor line renders blank,
  // i.e. the table vanishes. The two orders: destroy(dom) BEFORE the next toDOM (viewport
  // eviction, then reuse on scroll-back when eq matches), and toDOM AGAIN on the same
  // instance BEFORE destroy of the old DOM (a line re-render, e.g. a remote presence line
  // decoration on the anchor's line). And CM6's findWidget hands an EXISTING DOM to a
  // different eq() instance without toDOM, so a later destroy(dom) reaches an instance that
  // never built it. The cache exists to keep cell editors alive across keystrokes (see the
  // structural-patch INVARIANT in table-mount-structure.ts); it is only valid while ITS DOM is
  // mounted.
  // `rowCountByTable` is deliberately NOT cleared: estimatedHeight reads it precisely for
  // widgets whose DOM is gone — zeroing it would collapse an evicted table's height estimate
  // to the padding and make the scrollbar jump on scroll-back.
  resetTable(m);
  if (m.wrap) mountsByWrap.delete(m.wrap);
  m.wrap = null;
}
