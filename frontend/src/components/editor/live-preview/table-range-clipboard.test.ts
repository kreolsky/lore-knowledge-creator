/**
 * Table range clipboard: TSV round-trip and grid apply (growth, merges, one undo step).
 */
import { describe, it, expect } from 'vitest';
import * as Y from 'yjs';
import { createTable, readTableModel, readColumnWidths, resolveMerges, setMerge, orderedRowIds, orderedColIds, TABLE_LOCAL_ORIGIN } from './table-block-model';
import { createDocumentUndo } from '../../../collab/document-undo';
import { applyGrid, parseClipboardGrid, parseTsv, rangePayload } from './table-range-clipboard';

describe('range payload ↔ grid', () => {
  // TEST-WHY: pure-logic-edge — the TSV quoting Sheets/Excel read back is not drivable cheaply cell by cell.
  it('quotes tabs, newlines and quotes and parses them back', () => {
    const doc = new Y.Doc();
    const id = createTable(doc, [['h1', 'h2'], ['a\tb', 'two\nlines'], ['say "hi"', 'x | y']]);
    const payload = rangePayload(doc, id, { r0: 1, r1: 2, c0: 0, c1: 1 })!;
    expect(payload.plain).toBe('"a\tb"\t"two\nlines"\n"say ""hi"""\tx | y');
    expect(parseTsv(payload.plain)).toEqual([['a\tb', 'two\nlines'], ['say "hi"', 'x | y']]);
    expect(payload.html.startsWith('<table><tbody>')).toBe(true);
    expect(parseTsv('a\tb\r\nc\td\n')).toEqual([['a', 'b'], ['c', 'd']]);
    expect(parseClipboardGrid('', 'single')).toEqual({ rows: [['single']], areas: [], fromTable: false });
    expect(parseClipboardGrid('', '')).toBeNull();
  });

  // TEST-WHY: pure-logic-edge — which clipboard is a grid decides whether a paste replaces cells; a wrong rule drops or splits user text.
  it('splits only tabbed text; a table with prose around it is not a table grid', () => {
    expect(parseClipboardGrid('', 'line one\nline two\n')).toEqual({ rows: [['line one\nline two']], areas: [], fromTable: false });
    expect(parseClipboardGrid('', 'a\tb\nc\td')).toEqual({ rows: [['a', 'b'], ['c', 'd']], areas: [], fromTable: false });
    expect(parseClipboardGrid('<p>intro</p><table><tr><td>x</td></tr></table>', 'intro\nx')!.fromTable).toBe(false);
    const sheets = '<meta charset="utf-8"><style>td{color:red}</style><google-sheets-html-origin><table><tr><td>1</td><td>2</td></tr></table></google-sheets-html-origin>';
    expect(parseClipboardGrid(sheets, '1\t2')).toEqual({ rows: [['1', '2']], areas: [], fromTable: true });
  });
});

describe('applyGrid', () => {
  // TEST-WHY: pure-logic-edge — the grow/merge arithmetic of a paste is not drivable cheaply cell by cell.
  it('grows the table, dissolves target merges, re-applies clipboard merges, one undo step', () => {
    const doc = new Y.Doc();
    const undo = createDocumentUndo(doc, [TABLE_LOCAL_ORIGIN]);
    const id = createTable(doc, [['h1', 'h2', 'h3'], ['a', 'b', 'c'], ['d', 'e', 'f']]);
    const rows = orderedRowIds(doc, id)!;
    const cols = orderedColIds(doc, id)!;
    setMerge(doc, id, rows[1], cols[1], rows[2], cols[1]);
    undo.clear();
    const lastWidth = readColumnWidths(doc, id)!.at(-1)!.w;

    const grid = parseClipboardGrid('<table><tr><td colspan="2">M</td><td>3</td></tr><tr><td>4</td><td>5</td><td>6</td></tr></table>', '')!;
    const placed = applyGrid(doc, id, 2, 1, grid)!;

    expect(readTableModel(doc, id)!.rows).toEqual([
      ['h1', 'h2', 'h3', ''],
      ['a', 'b', 'c', ''],
      ['d', 'M', '', '3'],
      ['', '4', '5', '6'],
    ]);
    expect(readColumnWidths(doc, id)!.at(-1)!.w).toBe(lastWidth);
    expect(resolveMerges(doc, id).map((a) => [a.r0, a.c0, a.r1, a.c1])).toEqual([[2, 1, 2, 2]]);
    expect(placed.anchor).toEqual({ rowId: rows[2], colId: cols[1] });

    undo.undo();
    expect(readTableModel(doc, id)!.rows).toEqual([['h1', 'h2', 'h3'], ['a', 'b', 'c'], ['d', '', 'f']]);
    expect(resolveMerges(doc, id).map((a) => [a.r0, a.c0, a.r1, a.c1])).toEqual([[1, 1, 2, 1]]);
  });
});
