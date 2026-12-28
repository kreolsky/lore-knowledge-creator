# CSS Map — CodeMirror-related styles

Maps every `.cm-*` CSS block to its source file and explains why it lives where it does.
Paths are relative to `frontend/src/`; `index.css` only imports the parts, in order.

## Editor Layout (styles/center.css)

| Selector | Why not in the theme |
|----------|----------------------|
| `.editor-cm` | Ancestor selector for height fill — requires wrapper class |
| `.editor-cm .cm-editor` | Cross-boundary: parent wrapper → CM6-generated element |
| `.editor-cm .cm-scroller` | Same — height fill |
| `.editor-content .cm-editor` | Ancestor selector — transparent bg, cursor |
| `.editor-content .cm-editor.cm-focused` | Ancestor + pseudo-class — cannot use EditorView.theme |
| `.editor-content .cm-editor .cm-scroller` | Font override via ancestor |
| `.editor-content .cm-editor .cm-content` | Padding + max-width via ancestor |

**Cannot migrate:** EditorView.theme() scopes to `.ͼXX` (instance-unique class). These rules
need ancestor selectors (`.editor-cm`, `.editor-content`) that exist outside CM6's DOM scope.

## Scrollbar (styles/editor-widgets.css)

| Selector | Why not in the theme |
|----------|----------------------|
| `.cm-scroller::-webkit-scrollbar` | `::placeholder` and `::-webkit-scrollbar` pseudo-elements are not supported by `EditorView.theme()` |

## Voice Widget (styles/controls.css)

| Selector | Why not in the theme |
|----------|----------------------|
| `.cm-voice-widget` | Inline alignment overrides for widget DOM. Could move to `EditorView.theme()` but widget is instance-independent DOM. |

**Source:** `editor/voice-widget.ts` → `VoiceRecordingWidget.toDOM()`

## Code Copy Button (styles/editor-widgets.css)

| Selector | Why not in the theme |
|----------|----------------------|
| `.cm-code-copy-btn` | Widget DOM styling — positioned absolutely within code fence line |
| `.cm-code-lang` | Fence language label, left side of the code block header |

**Source:** `live-preview/widgets.ts` → `CopyButtonWidget.toDOM()`

## Task Checkbox (styles/editor-widgets.css)

| Selector | Why not in the theme |
|----------|----------------------|
| `.cm-task-checkbox` | Widget DOM styling — `<input type="checkbox">` appearance |

**Source:** `live-preview/widgets.ts` → `CheckboxWidget.toDOM()`

## Atomic Selected Highlight (styles/editor-widgets.css)

| Selector | Why not in the theme |
|----------|------------------|
| `.cm-atomic-selected` | Mark over a whole-selected object; it does not reach the replaced widget |

**Source:** `live-preview/atomic-delete-guard.ts` → `atomicSelectedField`

## Image Embed + Resize Handle (styles/editor-widgets.css)

| Selector | Why not in the theme |
|----------|------------------|
| `.cm-image-embed` | Widget DOM styling — positioned wrapper for the bottom-edge resize handle |
| `.cm-image-embed--selected` (+ `::after`) | Image selection frame under the handles (3px radius — operator exception); class from `atomicImageSelectedPlugin` |
| `.cm-image-resize-handle` | Hover- or selection-revealed drag tab; `:hover`-chain on the wrapper (EditorView.theme can't cross the two elements) |

**Source:** `live-preview/widgets.ts` → `ImageWidget.toDOM()`

## Table Block Object (styles/editor-tables-math.css)

| Selector | Why not in the theme |
|----------|------------------|
| `.cm-table-block-box` | Table-sized box inside the wrap; inline width from `applyColumnWidths`, holds the scroller and the frame |
| `.cm-table-block-frame` | Same frame as the image's, 3px radius included: the accent line shows only on `--selected` (ViewPlugin in `atomic-delete-guard.ts`); hover and `:focus-within` show the controls only; holds the top-right scale control, which reuses `.cm-image-resize-handle` |
| `.cm-table-block-scroll` | Scroller around the table; `overflow-y: hidden` must be explicit (computed auto breaks widget height measurement) |
| `.cm-table-block` | `table-layout: fixed; width: 100%` while any column is auto; an all-px table gets its sum as inline width |
| `.cm-table-block-col-resize` | Square column control on the header cell's right border, reuses `.cm-image-resize-handle`; shown on hover, `:focus-within` and `--selected` |
| `.cm-table-block-resize--active` | Set on a column/scale control for its drag; with `:hover` it lights the edges the resize moves (column: its top + right border, "Г"; scale: the table's top + right) |

**Source:** `live-preview/table-mount.ts` → `mountTable()` (called by `TableBlockWidget.toDOM()`)

## Table Widget (styles/editor-widgets.css)

| Selector | Why not in the theme |
|----------|----------------------|
| `.cm-table-widget` | Widget DOM styling — rendered `<table>` element |

**Source:** `live-preview/table-widget.ts` → `TableWidget.toDOM()`

## Math Rendering (styles/editor-tables-math.css)

| Selector | Why not in the theme |
|----------|----------------------|
| `.cm-math-inline` | Inline math widget layout — neutralizes inherited hanging indent |
| `.cm-math-block` | Block math widget layout — same indent fix |
| `.cm-math-block .katex-display` | KaTeX display mode override |
| `.cm-math-error` | Error state styling for failed math rendering |

**Source:** `live-preview/widgets.ts` → `InlineMathWidget`, `BlockMathWidget.toDOM()`

## CM6 Theme (editor/theme.ts)

All scoped styles using `EditorView.theme()` — these live in `theme.ts`:
- Typography, colors, spacing for headings, emphasis, code, links, lists, blockquotes
- Selection highlight overrides
- Fenced code block backgrounds and fence line styling

**Why theme.ts:** `EditorView.theme()` generates instance-scoped CSS with high specificity,
avoiding `!important` and cross-instance leaks. Preferred for all styles that don't need
ancestor selectors or unsupported pseudo-elements.
