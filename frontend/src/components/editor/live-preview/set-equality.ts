/** Equality checks that let the reference-sync hooks skip a CM6 dispatch when nothing rendered changed. */
import type { TransclusionEntry } from './effects';

export function setsEqual<T>(a: ReadonlySet<T>, b: ReadonlySet<T>): boolean {
  if (a.size !== b.size) return false;
  for (const v of a) if (!b.has(v)) return false;
  return true;
}

// Value equality for the RENDERED fields of a TransclusionEntry (source is ownership
// metadata, not rendering — excluded so a source-only change never forces a rebuild).
type EntryRender = Pick<TransclusionEntry, 'kind' | 'title' | 'content' | 'imageUrl' | 'fileUrl' | 'fileSize'>;
export function entriesEqual(a: EntryRender, b: EntryRender): boolean {
  return a.kind === b.kind
    && a.title === b.title
    && a.content === b.content
    && a.imageUrl === b.imageUrl
    && a.fileUrl === b.fileUrl
    && a.fileSize === b.fileSize;
}

export function transcludeMapsEqual(
  a: ReadonlyMap<string, TransclusionEntry>,
  b: ReadonlyMap<string, TransclusionEntry>,
): boolean {
  if (a.size !== b.size) return false;
  for (const [k, v] of a) {
    const ov = b.get(k);
    if (!ov || !entriesEqual(v, ov)) return false;
  }
  return true;
}
