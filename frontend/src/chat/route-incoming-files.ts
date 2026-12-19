/**
 * routeIncomingFiles — the one router for files entering a chat surface, shared
 * by drag-drop (useImageDropHandlers), paste (handleFilePaste) and the paperclip
 * picker (AttachButton), so their refusals cannot diverge.
 *
 * Images go through the shared attachImage, so the chat and note drop paths
 * cannot diverge: each file is pressed and budget-checked on its own (per-file
 * partial-accept).
 *
 * Any other file goes to `addFile` when the surface takes files (the AI chat,
 * full access — it uploads into the sandbox workspace); everywhere else it is
 * refused with a toast, never skipped silently.
 */
import type React from 'react';
import { t } from '../i18n';
import { useAppStore } from '../store/app-store';
import { attachImage, type AttachSurface } from './attach-image';
import { CHAT_FILE_MAX_MB, fileRefusal } from './file-attachment-policy';

export interface IncomingFileOptions {
  /** The store side of an image attach (press, budget, chip). */
  surface: AttachSurface;
  /** Takes one accepted non-image file; absent = this surface takes images only. */
  addFile?: (file: File) => void;
}

export function routeIncomingFiles(files: Iterable<File>, { surface, addFile }: IncomingFileOptions): void {
  const { showToast } = useAppStore.getState();
  let imagesOnlyRefused = false;
  for (const file of files) {
    if (!file.type.startsWith('image/')) {
      if (!addFile) {
        imagesOnlyRefused = true;
        continue;
      }
      const refusal = fileRefusal(file);
      if (refusal === 'size') showToast(t('chatFileTooLarge', { name: file.name, limit: CHAT_FILE_MAX_MB }), 'error');
      else if (refusal === 'type') showToast(t('chatFileTypeRefused', { name: file.name }), 'error');
      else addFile(file);
      continue;
    }
    void attachImage(file, surface);
  }
  if (imagesOnlyRefused) showToast(t('chatFileImagesOnly'), 'error');
}

/** True when the text is nothing but `file://` lines — a file manager's copy of paths. */
function isOnlyFileUris(text: string): boolean {
  const lines = text.split(/\r?\n/).map(l => l.trim()).filter(Boolean);
  return lines.length > 0 && lines.every(l => l.startsWith('file://'));
}

/**
 * Paste into a chat textarea: clipboard files are routed (text paste skipped);
 * a paste of only `file://` paths — the browser hands over no file (Linux file
 * managers, Firefox) — is swallowed with a hint toast; any other text pastes normally.
 */
export function handleFilePaste(e: React.ClipboardEvent, opts: IncomingFileOptions): void {
  const data = e.clipboardData;
  // WHY `?? []`: synthetic paste events (jsdom tests, embedded webviews) can carry
  // a text-only clipboardData with no files list — that is "no images", not a crash.
  const files = Array.from(data?.files ?? []);
  if (files.length > 0) {
    e.preventDefault();
    routeIncomingFiles(files, opts);
    return;
  }
  if (!data) return;
  const uris = data.getData('text/uri-list') || data.getData('text/plain');
  if (isOnlyFileUris(uris)) {
    e.preventDefault();
    useAppStore.getState().showToast(t('chatFilePastePathOnly'), 'error');
  }
}
