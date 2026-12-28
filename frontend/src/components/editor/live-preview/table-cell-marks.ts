/** Find-mark values shared by the table relays and the cell placeholders (a leaf: both import it). */
import type { MatchRange } from '../find-matches';

/** Shared empty per-table marks entry — the relay's "this table has no match". */
export const NO_CELL_MARKS: ReadonlyMap<string, readonly MatchRange[]> = new Map();

/** True when two per-cell range lists paint identically (the change detector
 *  applyCellMarks skips re-renders on). */
export function sameRanges(a: readonly MatchRange[] | undefined, b: readonly MatchRange[] | undefined): boolean {
  if (a === b) return true;
  if (!a || !b || a.length !== b.length) return false;
  return a.every((r, i) => r.from === b[i].from && r.to === b[i].to);
}
