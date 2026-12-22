/**
 * Editable table block — CM6 inline replace-decoration widget.
 *
 * SYSTEM: table-block — frontend render entry point. Replaces a `![label](table:id)`
 * transclusion anchor with a table whose CELLS are each a nested, editable CM6 EditorView
 * bound (via `createYjsExtension`) to that cell's per-cell `Y.Text` in the doc-local
 * `tables` Yjs subtree (see `table-block-model.ts`).
 *
 * ARCH: each cell is a nested EditorView running `editableCellExtensions()` — the SAME
 * live-preview markdown rendering as the document, plus the native thick caret. yCollab keeps each cell's content
 * synced to its Y.Text, so the widget itself only manages table STRUCTURE
 * (rows/columns/widths), never cell text.
 *
 * ARCH (id-keyed DOM): every row `tr`, `col` and cell is keyed by the model's ids
 * (`data-row-id`/`data-col-id`, cell maps keyed `cellKey(rowId, colId)`), and a structural
 * change is a PATCH: an inserted row/column creates only its cells, a removed one destroys
 * only its cells, a moved one is one DOM move per row (`reconcileChildren`). Every other
 * cell — including a focused, mounted cell editor — survives a peer's add/remove/move.
 *
 * INVARIANT: the widget creates or destroys cell editors ONLY for the rows/columns a
 * structural change added or removed (plus the old and new header rows when the first
 * row changes — `th` vs `td`). Content edits flow through yCollab in place.  Why: rebuilding
 * cell editors on every keystroke would destroy the focused editor (cursor/selection lost);
 * only structural changes touch cells, and only the cells they name. The observer watches
 * the whole `tables` map (so a model that syncs in after the anchor still mounts), but
 * `render()` returns at once when the ordered ids are unchanged (the model's order cache
 * hands back the same arrays until an axis changes, so a keystroke costs two identity
 * checks).
 *
 * INVARIANT: the live Y.Doc is resolved by the view's ENTITY, never the focused slot
 * (getViewEntity → subscribeEntityHandle; hosts without a `viewEntity` provider get a
 * one-shot slot read). Why: the slot follows FOCUS, so in split view at read time it is
 * null or the OTHER column's handle — binding it renders the wrong ydoc; identity is the
 * only correct address here. A null handle (mount race) renders a transient empty state,
 * never a crash. The subscription lives until destroy(): the first non-null ENTITY handle
 * binds AND a REPLACED handle re-binds (a widget left bound to the old ydoc renders stale
 * and its cell edits stop reaching peers).
 *
 * INVARIANT (snapshot preview): the doc source is `state.facet(tableDocSource)` first,
 * falling back to the live handle ONLY when no facet is provided. A snapshot-preview
 * Editor instance provides a preview-local Y.Doc seeded from the checkpoint's
 * `tables_json`, so the preview renders THAT captured table state — never the live
 * editor's. When `state.readOnly` is true (preview), the widget renders STATIC cells:
 * no nested cell EditorViews, no column-resize handles, no cell menu, and no
 * `claimNestedView` — every write path is closed so a preview can never mutate state.
 * A viewer or commentator has `readOnly` false: their gate is the editable facet (`canEdit`).
 */
import { WidgetType, type EditorView } from '@codemirror/view';
import { ESTIMATED_ROW_HEIGHT, TABLE_WRAP_PADDING } from './table-widget';
import { mountsByWrap, rowCountByTable } from './table-widget-registry';
import { mountTable, releaseMount } from './table-mount';

/** The anchor's widget: identity only. Every per-DOM field lives in its `TableMount`
 *  (table-mount.ts), reached from a DOM through `mountsByWrap` — see the
 *  INVARIANT(data-loss) in releaseMount. */
export class TableBlockWidget extends WidgetType {
  constructor(readonly tableId: string, readonly label: string) {
    super();
  }

  eq(other: TableBlockWidget): boolean {
    return other.tableId === this.tableId && other.label === this.label;
  }

  ignoreEvent(): boolean { return true; }

  /** WHY: the caret stands beside the table, its height, not the wrap's, which also holds
   * its vertical padding. CM6's own hook, so the caret layer needs no table knowledge. */
  coordsAt(dom: HTMLElement, pos: number): { left: number; right: number; top: number; bottom: number } | null {
    const box = mountsByWrap.get(dom)?.boxEl?.getBoundingClientRect();
    if (!box) return null;
    const x = pos > 0 ? box.right : box.left;
    return { left: x, right: x, top: box.top, bottom: box.bottom };
  }

  toDOM(view: EditorView): HTMLElement {
    return mountTable(view, this.tableId, this.label);
  }

  destroy(dom: HTMLElement): void {
    const mount = mountsByWrap.get(dom);
    if (mount) releaseMount(mount);
  }

  get estimatedHeight(): number {
    // WHY cached, not readTableModel: CM6's height map invokes this getter
    // (and requestMeasure re-runs it). Materializing the full model (all cell strings) here
    // would allocate O(cells) per pass. The row count is cached at render time and is all the
    // estimate needs; before first render it falls back to 2 rows.
    return (rowCountByTable.get(this.tableId) ?? 2) * ESTIMATED_ROW_HEIGHT + TABLE_WRAP_PADDING;
  }
}
