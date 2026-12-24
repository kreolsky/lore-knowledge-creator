/** Opening a project from the list: the project screen is already up, this sends it to the last-opened document. */
import { useEffect } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { useAppStore } from '../store/app-store';
import { docUrl } from '../utils/routing';

/** Router state of a /projects/:id entry that must continue to a document. */
export const OPEN_LAST_DOCUMENT = { openLastDocument: true };

/** True while the document to open is still being resolved.
 *
 * WHY the pointer comes from currentProject: useProjectConnection fetches the project on
 * this route anyway, so its last_accessed_doc_id is fresh, unlike the project list's.
 * WHY only with the router state: other code lands on /projects/:id because the open
 * document was refused or deleted, and must not be sent back to it. */
export function useOpenLastDocument(): boolean {
  const navigate = useNavigate();
  const { projectId, documentId } = useParams();
  const requested = (useLocation().state as typeof OPEN_LAST_DOCUMENT | null)?.openLastDocument === true;
  const project = useAppStore(s => s.currentProject);
  const active = requested && !!projectId && !documentId;
  const loaded = project?.project_id === projectId ? project : null;
  const target = active && loaded ? loaded.last_accessed_doc_id || loaded.index_doc_id : null;

  useEffect(() => {
    // WHY replace: Back returns to the project list, not to this transit entry.
    if (target) navigate(docUrl(target), { replace: true });
  }, [target, navigate]);

  return active && (!loaded || !!target);
}
