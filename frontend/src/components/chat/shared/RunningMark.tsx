/** The live "agent is working" square — marching ants around an 11×11 square (`.chat-running-mark` in styles/chat.css). */

import { useTranslation } from '../../../i18n';

export function RunningMark() {
  const { t } = useTranslation();
  return (
    <svg
      className="chat-running-mark"
      width="11"
      height="11"
      viewBox="0 0 11 11"
      role="img"
      aria-label={t('chatRunningMark')}
    >
      <title>{t('chatRunningMark')}</title>
      <rect x="1.5" y="1.5" width="8" height="8" />
    </svg>
  );
}
