/** The AI composer's attachments: the turn's pending images and files, their upload state, the shared budget, and the paste / pick entry points. Chat-store slices: pendingImages, pressingImages, pendingImageMeta, removePendingImage, clearPendingImages, pendingFiles, removePendingFile, clearPendingFiles. App-store: maxAttachmentMb. */

import { useCallback, useMemo } from 'react';
import { useChatStore, chatAttachSurface } from '../../store/chat-store';
import { useAppStore } from '../../store/app-store';
import { handleFilePaste, routeIncomingFiles } from '../../chat/route-incoming-files';
import { useChatFileSink } from './useChatFileSink';
import { useAttachmentBudget } from './chat-input-hooks';

export type ComposerAttach = ReturnType<typeof useComposerAttach>;

export function useComposerAttach() {
  const images = useChatStore(s => s.pendingImages);
  const pressingImages = useChatStore(s => s.pressingImages);
  const imageMeta = useChatStore(s => s.pendingImageMeta);
  const removePendingImage = useChatStore(s => s.removePendingImage);
  const clearPendingImages = useChatStore(s => s.clearPendingImages);
  const pendingFiles = useChatStore(s => s.pendingFiles);
  const removePendingFile = useChatStore(s => s.removePendingFile);
  const clearPendingFiles = useChatStore(s => s.clearPendingFiles);
  const maxAttachmentMb = useAppStore(s => s.maxAttachmentMb);
  const uploadedFiles = useMemo(
    () => pendingFiles.flatMap(f => (f.status === 'done' && f.uploaded ? [f.uploaded] : [])),
    [pendingFiles],
  );
  const filesUploading = pendingFiles.some(f => f.status === 'uploading');

  // WHY: the shared attachment budget over the turn's PRESSED images (source =
  // GET /chat/models → maxAttachmentMb). Send is disabled and an in-composer error
  // is shown while over the limit, so the user gets explicit feedback instead of a
  // silent 413 at send time.
  const { projectedAttachmentBytes, attachmentsOverLimit } = useAttachmentBudget(maxAttachmentMb, images);

  const addFile = useChatFileSink();
  const handlePaste = useCallback((e: React.ClipboardEvent) => {
    handleFilePaste(e, { surface: chatAttachSurface, addFile });
  }, [addFile]);
  const handlePickedFiles = useCallback((files: File[]) => {
    routeIncomingFiles(files, { surface: chatAttachSurface, addFile });
  }, [addFile]);

  return {
    images, pressingImages, imageMeta, removePendingImage, clearPendingImages,
    pendingFiles, removePendingFile, clearPendingFiles, uploadedFiles, filesUploading,
    maxAttachmentMb, projectedAttachmentBytes, attachmentsOverLimit,
    addFile, handlePaste, handlePickedFiles,
  };
}
