/** Full-viewport PIN lock overlay — blocks all interaction until PIN or logout. Store slices: setPinLocked. */

import { useNavigate } from 'react-router-dom';
import { useAppStore } from '../store/app-store';
import { logout } from '../store/logout';
import { Button } from './ui';
import { PinUnlockForm } from './PinUnlockForm';
import { useTranslation } from '../i18n';

export function PinLockScreen() {
  const navigate = useNavigate();
  const setPinLocked = useAppStore(s => s.setPinLocked);
  const { t } = useTranslation();

  const handleLogout = async (setError: (message: string) => void) => {
    setError('');
    if (await logout()) {
      navigate('/');
      return;
    }
    // WHY not a toast: this full-screen layer covers it.
    setError(t('logoutFailed'));
  };

  return (
    <div className="fixed inset-0 z-[9999] bg-bg flex flex-col items-center justify-center gap-6">
      {/* Logo */}
      <div className="w-12 h-12 bg-accent text-white flex items-center justify-center text-ui-xl font-bold">
        L
      </div>
      <PinUnlockForm
        title={t('locked')}
        hint={t('enterPinToUnlock')}
        onUnlocked={() => setPinLocked(false)}
      >
        {setError => (
          <Button variant="ghost" onClick={() => handleLogout(setError)}>
            {t('signOutInstead')}
          </Button>
        )}
      </PinUnlockForm>
    </div>
  );
}
