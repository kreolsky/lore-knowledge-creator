/** Loads and reloads the texts of embeds: which ids the open texts embed, and which of them are outdated. */
// ARCH: one embed map serves both columns of the split view, so the reload pass lives here and
// not in the per-editor hook: two mounted editors would each send the same request.

import type { EditorView } from '@codemirror/view';
import { fetchContentBatch } from '../api/content-batch';
import { transcludeMap, linkContextChanged } from '../components/editor/live-preview';
import { parseTarget } from '../components/editor/live-preview/transclusion-grammar';
import { readModelText } from '../components/editor/live-preview/table-serialize';
import { registerEditorHostReset } from '../components/editor/editor-host';
import { fetchDocumentContent, seedDocPreview } from '../hooks/useDocumentPreview';
import { fetchRefPreview, seedRefPreview, type RefPreview } from '../hooks/useReferencePreview';
import { registerLogoutHandler } from '../store/logout-handlers';
import { useAppStore } from '../store/app-store';
import { t } from '../i18n';
import { entityYdoc, getRoleView } from './active-editor';

const RELOAD_DELAY_MS = 300;

/** The number of the newest load asked for each id. */
const latestLoad = new Map<string, number>();
let loadCounter = 0;
const staleIds = new Set<string>();
let reloadTimer: ReturnType<typeof setTimeout> | null = null;

function resetEmbedLoads(): void {
  latestLoad.clear();
  staleIds.clear();
  if (reloadTimer) clearTimeout(reloadTimer);
  reloadTimer = null;
}
registerLogoutHandler(resetEmbedLoads);
registerEditorHostReset('project', resetEmbedLoads);

function openViews(): EditorView[] {
  return [getRoleView('primary'), getRoleView('secondary')].filter((v): v is EditorView => v !== null);
}

/** see SYSTEM: transclusion — ids embedded in a view's text, table cells included, that have a text to load. */
export function embeddedTextIds(view: EditorView): Set<string> {
  const ids = new Set<string>();
  for (const m of readModelText(view, entityYdoc(view)).matchAll(/!\[[^\]]*\]\(([^)]+)\)/g)) {
    const parsed = parseTarget(m[1]);
    if (!parsed || parsed.scheme === 'table') continue;
    const kind = transcludeMap.get(parsed.id)?.kind;
    if (kind === (parsed.scheme === 'ref' ? 'ref-text' : 'doc')) ids.add(parsed.id);
  }
  return ids;
}

/**
 * Load the texts of `ids` in one request and draw them. An entry keeps its text until the reply,
 * and keeps it when the reply has none. Also fills the hover-preview caches.
 * Resolves to false when some id could not be loaded.
 */
export async function loadEmbedTexts(ids: string[]): Promise<boolean> {
  if (ids.length === 0) return true;
  const load = ++loadCounter;
  for (const id of ids) latestLoad.set(id, load);

  const apply = (id: string, preview: RefPreview | undefined): boolean => {
    // INVARIANT(security): a reply is used only while its load is still the newest one for the id.
    // Why: a save, a project switch and a logout all supersede it; a late reply would bring back
    // the text from before the save, or show one user's text to the next.
    if (latestLoad.get(id) !== load) return false;
    latestLoad.delete(id);
    const entry = transcludeMap.get(id);
    if (!entry || !preview) return false;
    if (entry.kind === 'ref-text') seedRefPreview(id, preview);
    else if (preview.content) seedDocPreview(id, preview.content);
    if (!preview.content?.trim()) return false;
    transcludeMap.set(id, { ...entry, content: preview.content });
    return true;
  };
  const redraw = () => {
    for (const view of openViews()) view.dispatch({ effects: linkContextChanged.of(null) });
  };

  try {
    const batch = await fetchContentBatch(ids);
    if (ids.map(id => apply(id, batch[id])).some(Boolean)) redraw();
    return true;
  } catch {
    // WHY: one failed batch must not leave every embed without a text, so each id is tried alone.
    const results = await Promise.allSettled(ids.map(async (id) => {
      const preview = transcludeMap.get(id)?.kind === 'ref-text'
        ? await fetchRefPreview(id)
        : { content: await fetchDocumentContent(id) };
      if (apply(id, preview)) redraw();
    }));
    return results.every(r => r.status === 'fulfilled');
  }
}

/**
 * The server holds a newer text for `ids` (or may hold one, after a lost connection).
 * Embedded ids are reloaded together after a short delay; the others only lose their text.
 */
export function markEmbedsStale(ids: Iterable<string>): void {
  for (const id of ids) {
    // INVARIANT: never reload the document currently open in the editor. Why: the live
    // editor buffer is authoritative and may carry unsaved edits newer than the flushed
    // (saved) snapshot; a server reload would overwrite the band with stale content.
    if (id === useAppStore.getState().currentDocument?.document_id) continue;
    if (!transcludeMap.has(id)) continue;
    latestLoad.delete(id); // a load already on its way carries the text from before the save
    staleIds.add(id);
  }
  if (staleIds.size === 0 || reloadTimer) return;
  reloadTimer = setTimeout(() => {
    reloadTimer = null;
    const embedded = new Set(openViews().flatMap(view => [...embeddedTextIds(view)]));
    // INVARIANT: only an id embedded in an open text is fetched; any other entry drops its text.
    // Why: content_flushed fires on every save of every document in the project, and every
    // document has an entry in the map, so a check of the map alone downloads them all. The
    // dropped text is fetched by the lazy load when a text that embeds it opens.
    const reload: string[] = [];
    for (const id of staleIds) {
      if (embedded.has(id)) {
        reload.push(id);
        continue;
      }
      const entry = transcludeMap.get(id);
      if (entry?.content !== undefined) transcludeMap.set(id, { ...entry, content: undefined });
    }
    staleIds.clear();
    void loadEmbedTexts(reload).then((ok) => {
      // WHY: no silent degradation. The source did change, so keeping the old text in the
      // embed without a word would show it as current.
      if (!ok) useAppStore.getState().showToast(t('transclusionReloadFailed'), 'error');
    });
  }, RELOAD_DELAY_MS);
}
