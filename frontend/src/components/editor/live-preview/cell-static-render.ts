/**
 * Lazy table-cell placeholder rendered by the live-preview pipeline itself.
 *
 * WHY one shared offscreen EditorView: a placeholder must render markdown exactly like the
 * cell's editor (links collapsed, wiki-links, bare URLs, ligatures) or the cell visibly
 * changes on its first click — a second, hand-written markdown renderer drifted from the
 * editor that way. One read-only view built from `staticCellExtensions()` renders each cell
 * text synchronously on dispatch; the placeholder takes a copy of its LINE CONTENT only.
 * WHY not the whole `.cm-editor` clone: thousands of cloned editor wrappers (editor →
 * scroller → content → line) made the browser's style recalc dominate opening a large table;
 * the inline marks are already styled by the host document editor's theme, and the cell box
 * (padding, wrapping) comes from `.cm-table-block-cell-lazy` in styles/editor-tables-math.css.
 */
import { EditorView } from '@codemirror/view';
import { EditorState } from '@codemirror/state';
import { staticCellExtensions } from '../render-bundle';
import { LIGATURE_RULES } from '../ligature-plugin';
import { noteHighlightExtension, notesChanged, type NoteAnchorRange } from '../../../editor/note-highlight';
import { setCellMatches, type MatchRange } from '../find-matches';

let renderer: EditorView | null = null;
// INVARIANT: the shared renderer paints exactly the note ranges handed to the CURRENT
// render, reset on every call. Why: one view renders every cell in turn — a range left
// over from the previous call would paint one cell's note in another.
let renderNotes: NoteAnchorRange[] = [];

function getRenderer(): EditorView {
  if (renderer) return renderer;
  const host = document.createElement('div');
  host.setAttribute('aria-hidden', 'true');
  host.style.cssText = 'position:fixed;left:-10000px;top:0;width:600px;visibility:hidden;pointer-events:none';
  document.body.appendChild(host);
  renderer = new EditorView({ parent: host, state: EditorState.create({ extensions: [staticCellExtensions(), noteHighlightExtension(() => renderNotes)] }) });
  return renderer;
}

// Characters that can never start markdown or a link: letters, digits, spaces and a few
// neutral punctuation marks.
const NEUTRAL_RE = /^[\p{L}\p{N} .,;?%"'«»№]*$/u;
// Neutral characters that still parse as markdown: an ordered-list marker (`1.`) and a
// leading indent (4 spaces = code block).
const NEUTRAL_BUT_MARKDOWN_RE = /^(\d+\.(\s|$)|\s)/;

/**
 * True when `text` renders as itself: no character in it can start markdown or a link and it
 * holds no ligature pattern (checked against the live rule list), so the full render would
 * only wrap it in the cell skin.
 */
export function isPlainCellText(text: string): boolean {
  return text !== ''
    && NEUTRAL_RE.test(text)
    && !NEUTRAL_BUT_MARKDOWN_RE.test(text)
    && !LIGATURE_RULES.some((r) => text.includes(r.pattern));
}

/** `stampOffsets`: stamp each top-level rendered element with `data-src-off`, its start
 *  offset in the cell text — opt-in, read by click-to-source mapping (table-widget.ts). */
export interface CellRenderOptions {
  stampOffsets?: boolean;
  /** Note ranges in this cell's text (offsets into `text`), painted as `.cm-note-anchor`. */
  notes?: NoteAnchorRange[];
  /** Find-match ranges in this cell's text (offsets into `text`), painted as
   *  `.cm-searchMatch` — the Find panel's cell marks (see find-matches.ts). */
  marks?: readonly MatchRange[];
}

/**
 * Render cell markdown through the cell's live-preview pipeline: one plain `<div>` per line
 * holding a copy of the line's rendered content. Line-level decoration (classes other than
 * `cm-line`, inline style such as list indent) is carried over; `cm-line` itself is not, so
 * the document's line padding and `:has()` heading rules never match placeholder lines.
 */
export function renderCellThroughEditor(text: string, opts: CellRenderOptions = {}): DocumentFragment {
  const view = getRenderer();
  renderNotes = opts.notes ?? [];
  // Marks ride the transaction (not module state like renderNotes): the effect
  // carries this render's ranges, so a range left from the previous cell cannot
  // paint into the next one.
  view.dispatch({
    changes: { from: 0, to: view.state.doc.length, insert: text },
    annotations: notesChanged.of(true),
    effects: setCellMatches.of(opts.marks ?? []),
  });
  const frag = document.createDocumentFragment();
  for (const line of view.contentDOM.children) {
    const div = document.createElement('div');
    const classes = [...line.classList].filter((c) => c !== 'cm-line');
    if (classes.length) div.className = classes.join(' ');
    const style = line.getAttribute('style');
    if (style) div.setAttribute('style', style);
    for (const node of line.childNodes) {
      const copy = node.cloneNode(true);
      // WHY stamped from the source node: the copy is detached, so only the renderer can
      // still say which cell-text offset a rendered element starts at.
      if (opts.stampOffsets && copy instanceof HTMLElement) {
        copy.dataset.srcOff = String(view.posAtDOM(node, 0));
      }
      div.appendChild(copy);
    }
    frag.appendChild(div);
  }
  return frag;
}

/**
 * Placeholder content for a cell. WHY a plain-text fast path: a full render costs a CM6
 * dispatch per cell, which makes a large imported CSV (mostly numbers and plain words) slow
 * to open; plain text renders as itself, so it is a bare text node.
 */
export function renderCellStatic(text: string, opts: CellRenderOptions = {}): Node {
  // WHY a noted/marked cell skips the fast path: a bare text node carries no
  // note or search-match mark.
  return isPlainCellText(text) && !opts.notes?.length && !opts.marks?.length
    ? document.createTextNode(text)
    : renderCellThroughEditor(text, opts);
}
