/**
 * PublicEditor — static-seed readonly CM6 viewer for /s/:token.
 *
 * Renders the SAME render-bundle extensions as the live editor (headings,
 * lists, code, transcludes, tables) with two differences:
 *   1. NO collab WS — no `useEditorCollab`, no `useEditorAutosave`, no
 *      `useEditorFileDrop`, no `ProjectCollabContext` consumer. The public page
 *      must NOT open a /ws/collab/project socket (the page is anonymous; opening
 *      one would 401+toast and waste a handshake).
 *   2. Table widgets read from a preview-local Y.Doc seeded by
 *      `currentDocument.tables_json` (captured server-side by /api/public/{token}/documents/{id})
 *      — mirrors the snapshot-preview path in Editor.tsx; a re-read (a member's
 *      edit) is applied onto the same doc in place. Null/missing tables_json
 *      → empty tables map → the widget's readonly missing-model state.
 *
 * Transclusions render inline because `usePublicTransclusionSync` seeds the
 * module-level `transcludeMap` directly from the public store (documents +
 * references), avoiding the authed lazy fetch that 401s anonymously. Image
 * refs embed via `ref-image` entries (carrying public-aware imageUrl);
 * text/doc refs embed via `ref-text`/`doc` entries (lazy-fetched for sibling
 * docs via publicDocumentByDoc).
 *
 * Notes: while the covering share has comments on, the viewer paints each note's
 * fragment from the offsets the public notes list resolved (no Y.Doc here), and a
 * selection offers the note-only bar + Mod-m (see SYSTEM: public-share's notes in
 * PublicSharePage). Taking a note never touches the text.
 *
 * INVARIANT(security): no write affordance — `EditorState.readOnly.of(true)` +
 *   `EditorView.editable.of(false)`. The CM6 state cannot be mutated from the UI.  Why: the public editor is read-only at the CM6 layer (readOnly + editable=false), so the document can't be mutated from the UI regardless of what the server allows.
 *
 * SYSTEM: editor (public-viewer variant) — readonly CM6 viewer for /s/:token.
 */
// ARCH: this component mirrors Editor.tsx's snapshot-preview render branch but
//       as a standalone viewer — no collab, no autosave, no file-drop, no split.
//       Kept separate from Editor.tsx to avoid touching its 670-line hook chain
//       (the plan's highest-risk task); the snapshot-preview branch already
//       proves this render path works without a live collab handle.

import { useEffect, useMemo, useRef } from 'react';
import { EditorState, Prec, type Extension } from '@codemirror/state';
import { EditorView } from '@codemirror/view';
import * as Y from 'yjs';
import CodeMirrorEditor from './editor/CodeMirrorEditor';
import { useAnchorScroll } from '../hooks/useAnchorScroll';
import { renderExtensions, editorExperience } from './editor/render-bundle';
import { scrollAnchorPlugin, revealAtCursor } from './editor/live-preview';
import { linkClickExtension } from '../editor/editor-plugins';
import { applyTablesJson } from './editor/live-preview/table-serialize';
import { tableDocSource } from './editor/live-preview/table-doc-source';
import { ReferenceViewerBanner } from './editor/ReferenceViewerBanner';
import { ReferenceMediaBar } from './editor/ReferenceMediaBar';
import { hasReferenceContent } from '../types';
import { useAppStore } from '../store/app-store';
import { useUIStore } from '../store/ui-store';
import { useImageReferenceNav } from '../hooks/useImageReferenceNav';
import { usePublicTransclusionSync } from '../hooks/usePublicTransclusionSync';
import { useScrollToLine } from '../hooks/useScrollToLine';
import { useTranslation } from '../i18n';
import { mountView, unmountView } from '../editor/active-editor';
import { noteHighlightExtension, notesChanged } from '../editor/note-highlight';
import { publicNoteSurface } from '../editor/note-surface';
import { buildKeymapExtension, readonlyNoteHotkeys } from './editor/hotkey-keymap';
import { paintablePublicNoteRanges, usePublicNotesStore } from '../store/public-notes-store';
import { differingSpan } from '../utils/differing-span';

/** Build a throwaway Y.Doc seeded with a doc's captured `tables_json` (mirrors
 *  Editor.tsx::seedPreviewTablesDoc). Null → empty tables map (readonly
 *  missing-model state in the widget). Never the live editor's doc. */
function seedPublicTablesDoc(tablesJson: string | null | undefined): Y.Doc {
  const doc = new Y.Doc();
  if (tablesJson) applyTablesJson(doc, tablesJson);
  return doc;
}

/** Build the CM6 extension stack for the public /s/:token viewer. Extracted from
 *  the component so the reveal-on-cursor wiring can be asserted in isolation
 *  (PublicEditor.test.ts). Mirrors the snapshot-preview render branch of
 *  Editor.tsx but with no collab/autosave/file-drop. */
export function buildPublicEditorExtensions(
  { tablesDoc, showsDocument = true }: { tablesDoc: Y.Doc; showsDocument?: boolean },
): Extension[] {
  const renderExt = renderExtensions();
  return [
    editorExperience({ mode: 'document' }),
    renderExt,
    scrollAnchorPlugin,
    // WHY: the click router lives here, not in renderExtensions/editorExperience
    // (Editor.tsx adds it separately). Without it, doc:/ref: link clicks never
    // reach entry.action → navigate-to-reference/document, so in-scope links
    // rendered correctly but did nothing on /s/:token.
    linkClickExtension,
    // Highest precedence overrides — the shared editorExperience defaults
    // editable to true; readonly viewer MUST override (precedence ties lose).
    Prec.highest(EditorState.readOnly.of(true)),
    Prec.highest(EditorView.editable.of(false)),
    // read-only viewer — never reveal raw markdown on selection/caret. The explicit
    // facet override is REQUIRED: editorExperience({mode:'document'}) yields true,
    // and editable:false still gives depth===0 → true (intended for the authed
    // depth-0 snapshot preview). NOTE: plain (NOT Prec.highest) — revealAtCursor
    // combines last-value-wins, and Prec.highest sorts the input to the FRONT of
    // the combine array, where the plain-precedence `true` above it would win.
    // Appended last at default precedence so this `false` is the final value.
    revealAtCursor.of(false),
    // see SYSTEM: table-block — render the captured table state, not a live
    // handle. The public viewer has no collab Yjs doc; the component seeds one
    // per item from tables_json and re-applies each re-read onto it.
    tableDocSource.of(tablesDoc),
    // Notes (comments on a public link). The state stays readOnly; this facet only
    // says the text shown IS the live payload, so a selection may take a note.
    publicNoteSurface.of(true),
    // Only the `note` scope ever runs here (readonlyNoteHotkeys): the view is not
    // focusable, so the editor-scope bindings never see a key.
    buildKeymapExtension(),
    readonlyNoteHotkeys,
    // An open reference shows its own text — the document's note offsets mean nothing there.
    noteHighlightExtension(() => (showsDocument ? paintablePublicNoteRanges() : [])),
  ];
}

export function PublicEditor() {
  const { t } = useTranslation();
  const compactLayout = useUIStore(s => s.compactLayout);
  const currentDocument = useAppStore(s => s.currentDocument);
  const currentReference = useAppStore(s => s.currentReference);
  const setCurrentReference = useAppStore(s => s.setCurrentReference);
  const viewRef = useRef<EditorView | null>(null);

  // Arrow-key navigation through image refs (parity with the authed editor).
  // WHY mounted here: when an image ref is open on /s/:token, ArrowLeft/
  // ArrowRight should cycle to the next/prev image ref just like in the
  // authed Editor. The hook reads store state imperatively and calls
  // setCurrentReference — both already valid on the public page. Image refs
  // render via ReferenceMediaBar (no .cm-content), so the focus gate won't
  // block arrows when an image ref is the active item.
  useImageReferenceNav('primary');

  // TOC → heading scroll. WHY mounted here: the TOC on /s/:token emits
  // 'scroll-to-line', but the only subscriber used to be the authed
  // useEditorEvents — the event fired into an empty bus and the TOC was dead.
  // viewRef points at the keyed CM6 instance, so an open reference's TOC
  // scrolls the reference's headings too (same as authed). Always enabled:
  // no split view on the public surface.
  useScrollToLine({ editorViewRef: viewRef });
  // WHY disabled while a reference is open: a pointer targets the document, not the ref.
  useAnchorScroll({ editorViewRef: viewRef, currentDocument, enabled: !currentReference });

  // Seed the module-level transcludeMap from public store data so inline
  // transclusions render (images, text refs, docs). Mirrors the authed
  // useEditorReferenceSync shape but with public endpoints and no batch —
  // see the hook for the lazy-doc fetch and clear-on-unmount.
  usePublicTransclusionSync({ editorViewRef: viewRef });

  // Active item: an open reference takes precedence over the doc (mirrors the
  // authed Editor). Its content seeds the CM6 viewer; `key` forces a remount on
  // switch. Refs carry no tables — seed the empty tables map for them.
  const activeRef = currentReference;
  const activeId = activeRef?.reference_id ?? currentDocument?.document_id ?? '';
  const tablesJson = activeRef ? null : (currentDocument?.tables_json ?? null);
  const content = activeRef?.content ?? currentDocument?.content ?? '';
  const isImageRef = activeRef?.media_type === 'image';

  // ONE tables doc per item, seeded at creation; the string it last applied.
  const appliedTablesRef = useRef<string | null>(null);
  const tablesDoc = useMemo(() => {
    appliedTablesRef.current = tablesJson;
    return seedPublicTablesDoc(tablesJson);
    // WHY [activeId]: the doc lives as long as the viewer (key={activeId});
    // a re-read on the same item is applied onto it below, not reseeded.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId]);

  // The tables re-read in place (a member edited a cell): rebuilt onto the item's
  // doc, which the table widget observes — no remount, scroll kept. Declared
  // before the text splice so a new table's model exists before its anchor lands.
  useEffect(() => {
    if (tablesJson === null || tablesJson === appliedTablesRef.current) return;
    appliedTablesRef.current = tablesJson;
    applyTablesJson(tablesDoc, tablesJson);
  }, [tablesDoc, tablesJson]);

  // The document's text re-read in place (PublicSharePage, after a member's edit): the
  // view is created once per item, so the new text is spliced in as ONE change over
  // the differing middle — the reader's scroll stays where it was. Runs before the
  // repaint below, so the highlight is rebuilt over the new text.
  const docContent = currentReference ? null : (currentDocument?.content ?? null);
  useEffect(() => {
    const view = viewRef.current;
    if (!view || docContent === null) return;
    const change = differingSpan(view.state.doc.toString(), docContent);
    if (change) view.dispatch({ changes: change });
  }, [docContent]);

  // Repaint the note highlight when the list (or the text it was resolved against)
  // changes — those changes carry no CM6 transaction of their own.
  const notes = usePublicNotesStore(s => s.notes);
  const notesSha = usePublicNotesStore(s => s.notesSha);
  const servedSha = usePublicNotesStore(s => s.servedSha);
  const draft = usePublicNotesStore(s => s.draft);
  useEffect(() => {
    viewRef.current?.dispatch({ annotations: notesChanged.of(true) });
  }, [notes, notesSha, servedSha, draft]);

  // The selection toolbar and createNote find the editor through the active-editor
  // registry; the public viewer is the page's only editor.
  useEffect(() => {
    const ref = viewRef;
    return () => unmountView(ref.current ?? undefined);
  }, []);

  const extensions = useMemo<Extension[]>(
    () => buildPublicEditorExtensions({ tablesDoc, showsDocument: !activeRef }),
    // WHY: the viewer is created once per item (key={activeId}) and CodeMirrorEditor
    // reads extensions only at creation; a new extensions array on the same item
    // would be a no-op rebuild.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [activeId],
  );

  // WHY no explicit validity/transclusion effect here: `usePublicTransclusionSync`
  // (mounted above) owns BOTH the link-validity sets (validDocIds/validRefIds)
  // and the module-level `transcludeMap`. The previous inline effect filled
  // only the validity sets — enough for link-coloring but not for inline
  // transclusion rendering, which reads `transcludeMap` exclusively. The hook
  // also dispatches `linkContextChanged` after each rebuild so the livePreview
  // StateField re-runs. Clear-on-unmount is the hook's responsibility too.

  if (!currentDocument) {
    return (
      <div className="flex-1 w-full h-full flex items-center justify-center text-text-dim bg-bg">
        {t('selectDocOrRef')}
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-hidden flex flex-col bg-bg relative">
      {activeRef && (
        <ReferenceViewerBanner
          reference={activeRef}
          isReadonly={true}
          isEmpty={!hasReferenceContent(activeRef)}
          isPublicShare={true}
          onBack={() => setCurrentReference(null)}
        />
      )}
      <div className="editor-scroll">
        {/* Self-gating: renders nothing for a ref without a media file (markdown/docx).
            canEdit=false — the public surface gets the download (public-aware
            referenceFileUrl), never the delete. */}
        {activeRef && <ReferenceMediaBar reference={activeRef} canEdit={false} />}
        {!isImageRef && (
          <div className={`editor-content${compactLayout ? ' editor-content--compact' : ''}`} style={{ minHeight: 0, width: '100%', padding: 0 }}>
            <CodeMirrorEditor
              key={activeId}
              doc={content}
              extensions={extensions}
              onCreateView={(v) => {
                if (viewRef.current) unmountView(viewRef.current);
                viewRef.current = v;
                mountView(v);
              }}
              className="editor-cm"
            />
          </div>
        )}
      </div>
    </div>
  );
}
