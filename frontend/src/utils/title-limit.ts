/** Length limit of a document or reference title, checked before a rename request. */
import { useAppStore } from '../store/app-store';
import { t } from '../i18n';
import { sendTelemetry } from '../telemetry/telemetry';

// Mirrors TITLE_MAX in backend/titles.py, which refuses a longer rename on its own.
const TITLE_MAX = 500;

/** True when `title` is over the limit; the person is told why nothing was renamed and the
 * refusal reaches the server log, which no request would otherwise do. */
export function refuseLongTitle(title: string, entityId: string): boolean {
  // Code points, not UTF-16 units: the server counts characters this way.
  const length = [...title].length;
  if (length <= TITLE_MAX) return false;
  sendTelemetry({ category: 'client', kind: 'long-title', entity_id: entityId, detail: { length } });
  useAppStore.getState().showToast(t('titleTooLong', { limit: TITLE_MAX }), 'error');
  return true;
}
