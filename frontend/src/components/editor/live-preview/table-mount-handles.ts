/**
 * Table mount — the frame box and the column resize handles (see SYSTEM: table-block in
 * `table-block-widget.ts`, per-DOM state in `table-mount.ts`).
 */
import { canEditView } from './widgets';
import { cellKey, type ColId } from './table-block-model';
import { bindColumnHandle, bindScaleControl, type ResizeHost } from './table-column-resize';
import type { TableMount } from './table-mount';

/**
 * Horizontal scroller around the TABLE only. WHY: fixed px widths that sum
 * past the document column must scroll INSIDE the
 * block, never widen the page. overflow-y is explicit — with only overflow-x
 * set it computes to auto and adds an inner vertical scrollbar, which breaks
 * widget height measurement. The frame and its controls stay OUTSIDE.
 */
function buildScroller(table: HTMLTableElement): HTMLElement {
  const scroller = document.createElement('div');
  scroller.className = 'cm-table-block-scroll';
  scroller.appendChild(table);
  return scroller;
}

/** The table's frame box: scroller + selection frame + whole-table scale control. The
 * frame sits outside the scroller, which would clip it. */
export function buildBox(m: TableMount, table: HTMLTableElement): HTMLElement {
  const box = document.createElement('div');
  box.className = 'cm-table-block-box';
  box.appendChild(buildScroller(table));
  if (m.readOnly) return box;
  const frame = document.createElement('div');
  frame.className = 'cm-table-block-frame';
  const control = document.createElement('div');
  control.className = 'cm-image-resize-handle cm-image-resize-corner-top cm-table-block-scale';
  bindScaleControl(control, resizeHost(m));
  frame.appendChild(control);
  box.appendChild(frame);
  return box;
}

/** The mount state a column/scale drag reads, each read at gesture time. */
function resizeHost(m: TableMount): ResizeHost {
  return {
    tableId: m.tableId,
    doc: () => m.doc,
    view: () => m.view,
    canEdit: () => canEditView(m.view),
    endResize: () => m.endResize,
    setEndResize: (end) => { m.endResize = end; },
  };
}

/** A header cell's column-border handle (drag resizes, double-click fits). */
export function buildColResizeHandle(m: TableMount, colId: ColId, header: HTMLElement): HTMLElement {
  const handle = document.createElement('div');
  handle.className = 'cm-image-resize-handle cm-table-block-col-resize';
  bindColumnHandle(handle, resizeHost(m), colId, header);
  // The lit edge of a placed handle is its column's boundary inside the anchor cell.
  handle.addEventListener('pointerenter', () => {
    if (handle.dataset.edge) handle.parentElement?.style.setProperty('--placed-edge', handle.dataset.edge);
  });
  m.colHandles.set(colId, handle);
  return handle;
}

/**
 * Keep every column of a merged header resizable on its own: the handles of the area's
 * columns move into the anchor cell, each on its column's right boundary; an unmerge or a
 * rebuild puts them back. WHY: a covered header cell is hidden with its handle, and the
 * anchor's own handle would sit on the area's right edge while resizing its first column.
 */
export function placeHeaderHandles(m: TableMount): void {
  // Desired spot of every handle inside a merged header: the anchor cell, and a `left`
  // (null = the default right-edge spot, the area's last column).
  const want = new Map<HTMLElement, { colId: ColId; anchor: HTMLElement; x: number | null }>();
  const head = m.rowIds[0];
  for (const a of m.areas) {
    if (a.r0 !== 0 || a.c1 === a.c0) continue;
    const anchor = m.cells.get(cellKey(head, a.anchorColId))?.el;
    if (!anchor) continue;
    let x = 0;
    for (let c = a.c0; c <= a.c1; c++) {
      const colId = m.colIds[c];
      x += parseFloat(m.colEls.get(colId)?.style.width ?? '') || 0;
      const handle = m.colHandles.get(colId);
      if (handle) want.set(handle, { colId, anchor, x: c === a.c1 ? null : x });
    }
  }
  for (const [handle, colId] of m.placedHandles) {
    if (want.has(handle)) continue;
    const own = m.colHandles.get(colId) === handle && m.headRowId
      ? m.cells.get(cellKey(m.headRowId, colId))?.el : undefined;
    handle.classList.remove('cm-table-block-col-resize--placed');
    handle.style.left = '';
    delete handle.dataset.edge;
    if (own) own.appendChild(handle); else handle.remove();
    m.placedHandles.delete(handle);
  }
  for (const [handle, { colId, anchor, x }] of want) {
    // INVARIANT: a handle is re-parented only when its cell changes, never on a width write.
    // Why: this runs on every pointer move of a width drag; moving the dragged element in
    // the DOM drops its pointer capture and the drag stalls under the cursor.
    if (handle.parentElement !== anchor) anchor.appendChild(handle);
    handle.classList.toggle('cm-table-block-col-resize--placed', x !== null);
    handle.style.left = x === null ? '' : `${x - 5}px`;
    if (x === null) delete handle.dataset.edge; else handle.dataset.edge = `${x}px`;
    if (x !== null && handle.matches(':hover, .cm-table-block-resize--active')) {
      anchor.style.setProperty('--placed-edge', `${x}px`);
    }
    m.placedHandles.set(handle, colId);
  }
}
