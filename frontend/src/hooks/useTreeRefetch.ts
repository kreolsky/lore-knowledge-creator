/** Debounced re-read of the project tree, for changes whose row only the server can compute. */
import { useCallback, useEffect, useRef } from 'react';
import { apiClient } from '../api/client';
import { useAppStore } from '../store/app-store';
import { useTranslation } from '../i18n';
import { useEvent } from './useEvent';
import type { Document } from '../types';

const TREE_REFETCH_DEBOUNCE_MS = 300;

export function useTreeRefetch(projectId: string | null | undefined, isPublicShare: boolean): () => void {
  const setDocuments = useAppStore(s => s.setDocuments);
  const { t } = useTranslation();
  const tRef = useRef(t);
  tRef.current = t;
  const treeRefetchTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(treeRefetchTimer.current), []);
  const scheduleTreeRefetch = useCallback(() => {
    if (isPublicShare || !projectId) return;
    clearTimeout(treeRefetchTimer.current);
    // WHY: an agent run creates documents in bursts — one tree read per burst.
    treeRefetchTimer.current = setTimeout(() => {
      apiClient.get(`/projects/${projectId}`).then((data) => {
        if (useAppStore.getState().currentProject?.project_id !== projectId) return;
        setDocuments(data.documents);
        // A document opened from the partial row before this read landed gets its full row.
        const cur = useAppStore.getState().currentDocument;
        const full = cur && !cur.project_id
          ? (data.documents as Document[]).find(d => d.document_id === cur.document_id)
          : undefined;
        if (cur && full) useAppStore.getState().setCurrentDocument({ ...full, content: cur.content });
      }).catch((err) => {
        console.error('Failed to refetch the document tree', err);
        useAppStore.getState().showToast(tRef.current('failedToLoadTree'), 'error');
      });
    }, TREE_REFETCH_DEBOUNCE_MS);
  }, [projectId, setDocuments, isPublicShare]);

  // The orange icon of a published document is computed by the server with the tree.
  useEvent('shares:changed', scheduleTreeRefetch);

  return scheduleTreeRefetch;
}
