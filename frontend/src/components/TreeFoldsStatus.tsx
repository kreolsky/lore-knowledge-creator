/** Above the tree rows: a loader until the stored folds arrive, a notice with Retry if they did not. */
import { useAppStore } from '../store/app-store';
import { useUIStore } from '../store/ui-store';
import { useTranslation } from '../i18n';
import { Button, PanelLoading } from './ui';

function retryPrefs(): void {
  const { currentUser, currentProject } = useAppStore.getState();
  if (currentUser && currentProject) {
    useUIStore.getState().loadProjectPrefs(currentUser.user_id, currentProject.project_id);
  }
}

export function TreeFoldsStatus() {
  const { t } = useTranslation();
  const loading = useUIStore(s => !s.isPublicShare && !s.projectPrefsLoaded);
  const failed = useUIStore(s => !s.isPublicShare && s.projectPrefsFailed);
  if (loading) return <PanelLoading />;
  if (!failed) return null;
  return (
    <div role="alert" className="p-2 mb-1 text-ui-sm text-text-dim">
      <p>{t('treeFoldsNotLoaded')}</p>
      <Button variant="ghost" onClick={retryPrefs}>{t('retry')}</Button>
    </div>
  );
}
