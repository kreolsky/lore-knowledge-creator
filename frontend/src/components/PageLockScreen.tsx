/** In-page PIN prompt shown instead of the editor for a page the user PIN-locked, or one under it (SYSTEM: page-lock). Store: addUnlockedDocId. */

import { Lock } from 'lucide-react';
import { useAppStore } from '../store/app-store';
import { PinUnlockForm } from './PinUnlockForm';
import { useTranslation } from '../i18n';

export function PageLockScreen({ docId }: { docId: string }) {
  const addUnlockedDocId = useAppStore(s => s.addUnlockedDocId);
  const { t } = useTranslation();

  return (
    <div className="flex-1 flex flex-col items-center justify-center gap-6 bg-bg" data-page-lock-screen>
      <Lock size={32} className="text-text-dim" />
      {/* WHY: the account PIN through the app lock's own verify-pin, so its rate limit applies. */}
      <PinUnlockForm
        title={t('pageLockedTitle')}
        hint={t('enterPinToOpenPage')}
        onUnlocked={() => addUnlockedDocId(docId)}
      />
    </div>
  );
}
