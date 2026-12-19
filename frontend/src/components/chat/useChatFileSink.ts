import { useCallback } from 'react';
import { useAppStore } from '../../store/app-store';
import { useChatStore } from '../../store/chat-store';

/** The AI chat's non-image file sink, or undefined when this user may attach images only. */
export function useChatFileSink(): ((file: File) => void) | undefined {
  const projectId = useAppStore(s => s.currentProject?.project_id);
  const addPendingFile = useChatStore(s => s.addPendingFile);
  // Files land in the sender's sandbox workspace — a full-access privilege
  // (the upload route refuses everyone else the same way).
  const takesFiles = useAppStore(s => s.accessLevel === 'full');
  const addFile = useCallback((file: File) => {
    if (projectId && takesFiles) addPendingFile(projectId, file);
  }, [projectId, takesFiles, addPendingFile]);
  return takesFiles ? addFile : undefined;
}
