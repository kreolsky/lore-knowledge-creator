/** Editor reference sync: transclusion map, link-validity sets, unresolved-ref fetch. */
// ARCH: the transclude map and link-validity sets are module-level — CM6 plugins can't access React context.
// ARCH: One diff-gated effect. We compute next contents, compare against current
// module-level state, and dispatch a single `linkContextChanged` only when something
// actually differs. Without the diff, every rename / status flip on any reference
// triggered a full structural-decoration rebuild via livePreviewField.

import { useEffect, useRef, useCallback } from 'react';
import { useAppStore } from '../store/app-store';
import { useEvent } from './useEvent';
import { useTranslation } from '../i18n';
import { apiClient } from '../api/client';
import { isArtifactDoc } from '../utils/artifact';
import { Reference } from '../types';
import { fetchReferences } from '../editor/editor-utils';
import { transcludeMap, linkContextChanged, validDocIds, validRefIds, projectRefIds, missingRefIds, type TransclusionEntry } from '../components/editor/live-preview';
import { collectRefIdsFromText } from '../editor/ref-ids';
import { setsEqual, entriesEqual, transcludeMapsEqual } from '../components/editor/live-preview/set-equality';
import { entityYdoc } from '../editor/active-editor';
import { embeddedTextIds, loadEmbedTexts } from '../editor/embed-refresh';
import { readModelText } from '../components/editor/live-preview/table-serialize';

// SYSTEM: transclusion — single source of truth for the image-ref URL. Used by both the
// image map and the transclusion map so the two resolution paths never diverge.
function imageRefUrl(ref: Reference): string | null {
  const originalName = ref.file_meta?.original_name;
  return originalName ? `/api/files/${ref.reference_id}/${originalName}` : null;
}

// Carry forward a lazily-fetched body across a metadata-only rebuild.
// ARCH: the LIST (refs) and the document tree (sibling docs) are metadata-only —
// `content` is fetched by the batch/lazy effects and lives ONLY in transcludeMap,
// never written back to the store. The two builder loops below compute entries from
// store metadata; this single transform restores any previously-fetched body so a
// store identity change (optimistic + WS removeReference on delete; prefetch/SWR/network
// mergeReferences on doc switch) never resets a band to LOADING (visible down/up blink).
// Owns the "preserve a fetched body across a metadata rebuild" concept for BOTH refs
// and docs — previously the doc loop carried it inline while the ref loop dropped it.
function carryContent(
  next: TransclusionEntry,
  prev: TransclusionEntry | undefined,
): TransclusionEntry {
  if (next.content !== undefined) return next;            // store carries a fresh body → it wins
  if (prev && prev.kind === next.kind && prev.content !== undefined)
    return { ...next, content: prev.content };            // carry the fetched body forward
  return next;                                             // nothing to carry → LOADING
}

interface UseEditorReferenceSyncParams {
  editorViewRef: React.RefObject<import('@codemirror/view').EditorView | null>;
  /** The item this editor shows: a document or a reference. */
  activeItemId: string | null | undefined;
}

export function useEditorReferenceSync({ editorViewRef, activeItemId }: UseEditorReferenceSyncParams) {
  const storeReferences = useAppStore(s => s.references);
  const storeDocuments = useAppStore(s => s.documents);
  const currentDocId = useAppStore(s => s.currentDocument?.document_id);
  const currentProjectIndexId = useAppStore(s => s.currentProject?.index_doc_id);
  const currentProjectId = useAppStore(s => s.currentProject?.project_id);

  // see SYSTEM: transclusion — build a TransclusionEntry for a reference.
  // image refs → ref-image (carries imageUrl, the single source of the image URL);
  // file refs → ref-file (carries fileUrl + fileSize — a download card, never a
  // band); non-image refs with text content → ref-text (markdown body). Returns
  // null when nothing renderable. Callers tag the resulting entry with their own
  // `source`.
  //
  // The LIST endpoint is metadata-only: a text ref whose body isn't loaded yet seeds
  // a LOADING entry (content undefined) when the server reports has_content — so the
  // embed renders a loading band instead of a broken link. A genuinely-empty ref
  // (has_content === false) has nothing to embed → null. has_content undefined falls
  // back to the content check (single-GET/POST refs carry content but no has_content).
  const refToEntry = useCallback((ref: Reference): Omit<TransclusionEntry, 'source'> | null => {
    if (ref.media_type === 'image') {
      const imageUrl = imageRefUrl(ref);
      if (!imageUrl) return null;
      return { kind: 'ref-image', title: ref.title, imageUrl };
    }
    if (ref.media_type === 'file') {
      // WHY require original_name: the download URL is built from it (mirrors the
      // image branch's file_path guard). A file ref without one is a broken save —
      // skip rather than seed a dead download card.
      const originalName = ref.file_meta?.original_name;
      if (!originalName) return null;
      return {
        kind: 'ref-file',
        title: ref.title,
        fileUrl: `/api/files/${ref.reference_id}/${originalName}`,
        fileSize: ref.file_meta?.file_size,
      };
    }
    if (ref.content !== undefined) {
      return ref.content.trim()
        ? { kind: 'ref-text', title: ref.title, content: ref.content }
        : null;
    }
    return ref.has_content === false
      ? null
      : { kind: 'ref-text', title: ref.title };
  }, []);

  // i18n read via a ref — `t` is a NEW function every render and must never enter
  // a dep array (the resolver reads it at fire time).
  const { t } = useTranslation();
  const tRef = useRef(t);
  tRef.current = t;

  // ─── project-ref resolver ────────────────────────────────────────────────────
  // ARCH: no code path loads every reference of a project — the project LIST is
  // capped server-side (limit ≤1000), so a project-wide fetch renders refs past the
  // cap as broken. Validity + cross-doc embeds are resolved ONLY for the ref ids that
  // appear in the OPEN document's text: a debounced (300 ms) pass collects them
  // from both link forms, drops ids already known (validRefIds ∪ projectRefIds ∪
  // missingRefIds) and POSTs the rest in chunks of 200 to /references/resolve.
  // Found → projectRefIds + a `project-ref` transcludeMap entry (source ownership
  // unchanged); missing → missingRefIds, so a broken link is not re-asked on every
  // keystroke. A link typed while a pass is pending shows broken for ≤ debounce +
  // RTT — the click recheck (onBrokenLinkClick) still resolves it.
  const resolveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // WHY: one toast per failure streak — a failed pass memoizes nothing, so every
  // editing pause retries, and each retry must not stack another toast.
  const resolveFailedRef = useRef(false);

  const runRefResolve = useCallback(() => {
    const pid = useAppStore.getState().currentProject?.project_id;
    const view = editorViewRef.current;
    if (!pid || !view) return;
    const todo = [...collectRefIdsFromText(readModelText(view, entityYdoc(view)))].filter(
      (id) => !validRefIds.has(id) && !projectRefIds.has(id) && !missingRefIds.has(id),
    );
    if (todo.length === 0) return;
    const chunks: string[][] = [];
    for (let i = 0; i < todo.length; i += 200) chunks.push(todo.slice(i, i + 200));
    Promise.all(chunks.map((chunk) =>
      apiClient.post('/references/resolve', { project_id: pid, ids: chunk })
        .then((found: Reference[]) => ({ chunk, found: Array.isArray(found) ? found : [] })),
    )).then((results) => {
      resolveFailedRef.current = false;
      // INVARIANT: a response for a project that is no longer current is dropped.
      // Why: the module Sets are global and were cleared on the switch — writing the
      // old project's verdicts would mark its ids valid/missing in the new one.
      if (useAppStore.getState().currentProject?.project_id !== pid) return;
      // see SYSTEM: transclusion — project-ref writer. Owns the `project-ref` source:
      // seeds cross-document refs (not in the ancestor-scoped storeReferences) so a
      // sibling-doc transclusion resolves like the link-validity path. Read the store
      // imperatively (not via deps) so a reference mutation does not re-trigger this
      // resolver. Replaces only its own source; ancestor-ref/doc entries (owned by
      // the rebuild effect) and content-mutating writes are preserved.
      const ancestorRefIds = new Set(useAppStore.getState().references.map((r) => r.reference_id));
      let validityChanged = false;
      let transclusionChanged = false;
      for (const { chunk, found } of results) {
        const foundIds = new Set(found.map((r) => r.reference_id));
        for (const id of chunk) {
          if (foundIds.has(id)) continue;
          // The server's "absent" verdict — memoized so the id is not re-asked on
          // every keystroke. Also drops a stale project-ref entry (the re-probe a
          // ws:reference_deleted invalidation schedules lands here).
          missingRefIds.add(id);
          const existing = transcludeMap.get(id);
          if (existing?.source === 'project-ref') {
            transcludeMap.delete(id);
            transclusionChanged = true;
          }
        }
        for (const ref of found) {
          projectRefIds.add(ref.reference_id);
          missingRefIds.delete(ref.reference_id);
          validityChanged = true;
          if (ancestorRefIds.has(ref.reference_id)) continue;
          const base = refToEntry(ref);
          if (!base) continue;
          // Carry a previously-fetched body across the re-seed so a re-resolve never
          // flips a loaded band back to LOADING (same contract as the rebuild writer).
          const entry: TransclusionEntry = carryContent(
            { ...base, source: 'project-ref' },
            transcludeMap.get(ref.reference_id),
          );
          const prev = transcludeMap.get(ref.reference_id);
          if (!prev || !entriesEqual(prev, entry)) {
            transcludeMap.set(ref.reference_id, entry);
            transclusionChanged = true;
          }
        }
      }
      if (!validityChanged && !transclusionChanged) return;
      const v = editorViewRef.current;
      if (v) v.dispatch({ effects: linkContextChanged.of(null) });
    }).catch(() => {
      if (resolveFailedRef.current) return;
      resolveFailedRef.current = true;
      useAppStore.getState().showToast(tRef.current('failedToLoadReferences'), 'error');
    });
  }, [refToEntry, editorViewRef]);

  const scheduleRefResolve = useCallback(() => {
    if (resolveTimerRef.current) clearTimeout(resolveTimerRef.current);
    resolveTimerRef.current = setTimeout(() => {
      resolveTimerRef.current = null;
      runRefResolve();
    }, 300);
  }, [runRefResolve]);

  // Project (re)entry: the module Sets are global — reset resolution state so ids
  // resolved for the previous project never leak validity into this one, then run
  // the pass for the open text. Own-source delete of project-ref entries.
  useEffect(() => {
    if (!currentProjectId) {
      projectRefIds.clear();
      missingRefIds.clear();
      return;
    }
    projectRefIds.clear();
    missingRefIds.clear();
    let transclusionChanged = false;
    for (const [id, entry] of transcludeMap) {
      if (entry.source === 'project-ref') {
        transcludeMap.delete(id);
        transclusionChanged = true;
      }
    }
    if (transclusionChanged) {
      const view = editorViewRef.current;
      if (view) view.dispatch({ effects: linkContextChanged.of(null) });
    }
    scheduleRefResolve();
    return () => {
      if (resolveTimerRef.current) clearTimeout(resolveTimerRef.current);
    };
  }, [currentProjectId, scheduleRefResolve, editorViewRef]);

  // Doc open (incl. switches within the same project): probe the new text.
  useEffect(() => {
    if (!currentProjectId || !currentDocId) return;
    scheduleRefResolve();
    return () => {
      if (resolveTimerRef.current) clearTimeout(resolveTimerRef.current);
    };
  }, [currentDocId, currentProjectId, scheduleRefResolve]);

  // Editor doc changes (already debounced upstream by editor-observer) and
  // reference lifecycle invalidations (see useReferenceEvents →
  // 'ref-links-invalidate') re-run the pass.
  useEvent('editor-doc-changed', useCallback(() => {
    scheduleRefResolve();
  }, [scheduleRefResolve]));
  useEvent('ref-links-invalidate', useCallback(() => {
    scheduleRefResolve();
  }, [scheduleRefResolve]));

  // INVARIANT: refs are fetched here (editor owner), not in ReferencesPanel alone.  Why: ReferencesPanel only mounts on the References tab; if refs were fetched only there, a doc switch while on Chat/Notes would leave link validity stale.
  // ReferencesPanel mounts only when the right panel is on the References tab —
  // when the user is on Chat / Notes / any other tab, refs for the new document
  // would never load, leaving link decorations marked as "no reference" in the
  // editor. This effect re-runs on every doc/project change and writes through
  // useAppStore.mergeReferences (idempotent with ReferencesPanel's own fetch).
  useEffect(() => {
    if (currentDocId && currentProjectIndexId) fetchReferences();
  }, [currentDocId, currentProjectIndexId]);

  useEffect(() => {
    const nextTranscludeMap = new Map<string, TransclusionEntry>();
    // Per-source ownership: this rebuild writer owns `ancestor-ref` + `doc`. Preserve every
    // entry it does NOT own (project-ref, seeded by the project-wide effect) so a sibling-doc
    // transclusion survives an ancestor store mutation. Content-mutating writers (lazy-fetch,
    // content_flushed) preserve source too, so a reloaded doc entry is carried as `doc`.
    for (const [k, v] of transcludeMap) {
      if (v.source !== 'ancestor-ref' && v.source !== 'doc') {
        nextTranscludeMap.set(k, v);
      }
    }
    // ancestor-ref: image-ref entries live in the unified transcludeMap (kind:'ref-image',
    // imageUrl) alongside text/doc entries — one resolution path for every embed kind.
    for (const ref of storeReferences) {
      const base = refToEntry(ref);
      if (!base) continue;
      nextTranscludeMap.set(
        ref.reference_id,
        carryContent({ ...base, source: 'ancestor-ref' }, transcludeMap.get(ref.reference_id)),
      );
    }
    // see SYSTEM: transclusion — documents (doc writer). storeDocuments carries content only for
    // the open document (tree metadata omits content for siblings). Seed a loading entry
    // (content undefined) for any doc without content; the async fetch effect below fills
    // content for docs that are actually transcluded. Preserve an already-fetched entry so a
    // keystroke (storeDocuments change) right after a content_flushed reload doesn't wipe the
    // fetched content back to loading (Task 8 × Task 5 ownership contract).
    for (const doc of storeDocuments) {
      // An artifact is never inlined: with no entry the resolver returns null, so
      // `![t](doc:<page>)` renders as a link (the page lives in its own frame).
      if (isArtifactDoc(doc)) continue;
      const next: TransclusionEntry = doc.content && doc.content.trim()
        ? { kind: 'doc', source: 'doc', title: doc.title, content: doc.content }
        : { kind: 'doc', source: 'doc', title: doc.title };
      nextTranscludeMap.set(
        doc.document_id,
        carryContent(next, transcludeMap.get(doc.document_id)),
      );
    }
    const nextRefIds = new Set(storeReferences.map(r => r.reference_id));
    const nextDocIds = new Set(storeDocuments.map(d => d.document_id));

    // Image entries live inside nextTranscludeMap (kind:'ref-image'), so a single
    // transcludeMapsEqual comparison covers every embed kind — no separate image-map
    // diff term is needed.
    const unchanged = transcludeMapsEqual(transcludeMap, nextTranscludeMap)
      && setsEqual(validRefIds, nextRefIds)
      && setsEqual(validDocIds, nextDocIds);
    if (unchanged) return;

    transcludeMap.clear();
    for (const [k, v] of nextTranscludeMap) transcludeMap.set(k, v);
    validRefIds.clear();
    for (const id of nextRefIds) validRefIds.add(id);
    validDocIds.clear();
    for (const id of nextDocIds) validDocIds.add(id);

    const view = editorViewRef.current;
    if (view) view.dispatch({ effects: linkContextChanged.of(null) });
  }, [storeReferences, storeDocuments, refToEntry, editorViewRef]);

  // see SYSTEM: transclusion — lazily fetch content for documents AND references that
  // are transcluded but whose entry is still in the loading state (content undefined).
  // Runs debounced after store/link-context changes, on every opened item and on edits (an
  // undone deletion brings back an embed whose text was dropped meanwhile). Bounded to ids
  // actually present in the editor text, so it never fetches the whole project. A failure
  // leaves the entries loading.
  const embeddedBeforeRef = useRef<ReadonlySet<string>>(new Set());
  const fullPassDueRef = useRef(false);
  const lazyLoadTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const scheduleLazyLoad = useCallback((onlyNew: boolean) => {
    // An edit landing inside the delay must not narrow a full pass that is already due.
    if (!onlyNew) fullPassDueRef.current = true;
    if (lazyLoadTimerRef.current) clearTimeout(lazyLoadTimerRef.current);
    lazyLoadTimerRef.current = setTimeout(() => {
      // Read at fire time: a reopened reference mounts its view after the effect ran.
      const view = editorViewRef.current;
      if (!view) return;
      const all = fullPassDueRef.current;
      fullPassDueRef.current = false;
      const embedded = embeddedTextIds(view);
      const before = embeddedBeforeRef.current;
      embeddedBeforeRef.current = embedded;
      void loadEmbedTexts([...embedded].filter(id =>
        transcludeMap.get(id)?.content === undefined && (all || !before.has(id))));
    }, 300);
  }, [editorViewRef]);
  useEffect(() => {
    scheduleLazyLoad(false);
    return () => {
      if (lazyLoadTimerRef.current) clearTimeout(lazyLoadTimerRef.current);
    };
  }, [storeDocuments, storeReferences, activeItemId, scheduleLazyLoad]);
  // WHY only new ids on an edit: an embed of an empty item never gets a text, so asking for
  // every missing text would send a request at each typing pause.
  useEvent('editor-doc-changed', useCallback(() => scheduleLazyLoad(true), [scheduleLazyLoad]));

  // Re-fetch references when document contains unresolved ref: image IDs
  const unresolvedTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEvent('unresolved-image-ref', useCallback(() => {
    if (unresolvedTimerRef.current) clearTimeout(unresolvedTimerRef.current);
    unresolvedTimerRef.current = setTimeout(fetchReferences, 500);
  }, []));
}

import type React from 'react';
