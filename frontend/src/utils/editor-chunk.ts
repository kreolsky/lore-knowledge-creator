/** The editor chunk: downloaded from the project list ahead of the click, handed to the route's React.lazy. */
import type { ComponentType } from 'react';
import { loadInBackground } from './stale-chunk-reload';

type LazyModule = { default: ComponentType };

let loaded: LazyModule | null = null;

async function load(): Promise<LazyModule> {
  const { EditorRoutes } = await import('../pages/EditorRoutes');
  loaded = { default: EditorRoutes };
  return loaded;
}

/** Fetch the editor while the person is still choosing a project. A failure is only
 *  logged: the click asks for the chunk again and reports its own failure. */
export function prefetchEditor(): void {
  if (loaded) return;
  loadInBackground(load).catch(err => console.warn('Editor prefetch failed; the click will retry', err));
}

/** The React.lazy factory of the editor route.
 *
 * WHY a synchronous thenable once the chunk is here: React.lazy suspends on any real
 * promise, even a settled one, and holds the fallback about 300ms, so a prefetched
 * editor would still open through a spinner. */
export function editorForRoute(): Promise<LazyModule> {
  const ready = loaded;
  if (!ready) return load();
  return { then: (resolve: (m: LazyModule) => void) => resolve(ready) } as unknown as Promise<LazyModule>;
}
