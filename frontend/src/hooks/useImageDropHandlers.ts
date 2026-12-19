/**
 * useImageDropHandlers — shared drag-drop image capture for the right-panel
 * chat surfaces (AI chat + note chat). Routing of the dropped files (and its
 * refusal contract) lives in chat/route-incoming-files.ts.
 *
 * The drop is ALWAYS preventDefault'd + stopPropagation'd so a file dropped on a
 * chat/note tab never falls through to the references upload path or the
 * browser's open-file default. Images are only enqueued when `enabled` is true
 * (AI chat: always; note chat: only when a thread is open).
 */
import { useState, useRef, useCallback } from 'react';
import type React from 'react';
import type { AttachSurface } from '../chat/attach-image';
import { routeIncomingFiles } from '../chat/route-incoming-files';

interface UseImageDropHandlersOptions {
  /** The store side of an image attach (press, budget, chip). */
  surface: AttachSurface;
  /** Takes one accepted non-image file; absent = this surface takes images only. */
  addFile?: (file: File) => void;
  /** When false, drops are still swallowed but no images are enqueued. */
  enabled: boolean;
}

export function useImageDropHandlers({ surface, addFile, enabled }: UseImageDropHandlersOptions) {
  const [isDragging, setIsDragging] = useState(false);
  const dragCounter = useRef(0);

  const onDragEnter = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    if (!e.dataTransfer.types.includes('Files')) return;
    dragCounter.current++;
    if (enabled) setIsDragging(true);
  }, [enabled]);

  const onDragLeave = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    dragCounter.current--;
    if (dragCounter.current === 0) setIsDragging(false);
  }, []);

  const onDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
  }, []);

  const onDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    dragCounter.current = 0;
    setIsDragging(false);
    if (!enabled) return;
    routeIncomingFiles(e.dataTransfer.files, { surface, addFile });
  }, [enabled, surface, addFile]);

  return {
    isDragging,
    dragHandlers: { onDragEnter, onDragLeave, onDragOver, onDrop },
  };
}
