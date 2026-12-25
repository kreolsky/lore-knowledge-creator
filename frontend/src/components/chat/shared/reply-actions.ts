/** A model reply's two actions — copy it, make a document of it — shared by
 * the chat list and a subagent run's view. */
import { t } from '../../../i18n';
import { apiClient } from '../../../api/client';
import { emit } from '../../../events';
import { useAppStore } from '../../../store/app-store';
import { useUIStore } from '../../../store/ui-store';
import type { Document } from '../../../types';
import { copyWithToast } from './copy';

type ShowToast = ReturnType<typeof useAppStore.getState>['showToast'];

/** Copy a reply's text. A settled agent row whose `done` frame never carried
 * text (or a tool-only turn) would copy an empty string — say so instead. */
export function copyReply(text: string, showToast: ShowToast): void {
  if (!text.trim()) {
    showToast(t('replyTextNotReady'), 'warning');
    return;
  }
  copyWithToast(text, showToast);
}

/** Create a child document of the open document from a reply and navigate to it. */
export function createDocumentFromReply(content: string, showToast: ShowToast): void {
  if (!content.trim()) {
    showToast(t('replyTextNotReady'), 'warning');
    return;
  }
  const { currentProject, currentDocument, setDocuments } = useAppStore.getState();
  if (!currentProject || !currentDocument) return;
  apiClient.post('/documents', {
    project_id: currentProject.project_id,
    parent_id: currentDocument.document_id,
    content,
  }).then((newDoc: Document) => {
    const freshDocs = useAppStore.getState().documents;
    if (!freshDocs.some(d => d.document_id === newDoc.document_id)) {
      setDocuments([...freshDocs, newDoc]);
    }
    useUIStore.getState().expandDocs([currentDocument.document_id]);
    emit('navigate-to-document', { documentId: newDoc.document_id });
  }).catch(() => {
    showToast(t('failedToCreateDocument'), 'error');
  });
}
