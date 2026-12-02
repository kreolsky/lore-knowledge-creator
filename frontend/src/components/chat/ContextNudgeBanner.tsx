/** ContextNudgeBanner — the "this chat has grown long" strip above the composer.
 *
 * Non-modal. ChatInput mounts it while the active chat has crossed more
 * thresholds than the person answered (k > context_nudge_level) and no turn is
 * streaming. Both buttons answer the nudge (PATCH context_nudge_level = k);
 * the primary also opens a fresh ghost. An indexed chat is CONTINUED there —
 * the ghost's draft asks the agent to read this chat back; an unindexed one
 * cannot be read, so its primary is a plain new chat and the copy says what
 * carries over by the persona's memory: ON — the key points reach the next
 * chats on their own; OFF — a new chat starts from scratch.
 *
 * INVARIANT (project-wide): border-radius: 0 — no rounded corners anywhere.
 */
import { Button } from '../ui';
import { useTranslation } from '../../i18n';

interface Props {
  memoryOn: boolean;
  canContinue: boolean;
  onNewChat: () => void;
  onContinue: () => void;
}

export function ContextNudgeBanner({ memoryOn, canContinue, onNewChat, onContinue }: Props) {
  const { t } = useTranslation();
  return (
    // role="status": a polite live region — the strip is announced when it
    // appears, without stealing focus from the composer.
    <div
      role="status"
      data-testid="context-nudge-banner"
      className="mt-1.5 mb-px flex flex-wrap items-center gap-2 px-2 py-1 border border-amber/40 bg-amber/5"
    >
      <span className="min-w-0 flex-1 text-ui-sm text-amber">
        {t('chatContextNudgeTitle')}{' '}
        {canContinue
          ? t('chatContextNudgeCarryContinue')
          : memoryOn ? t('chatContextNudgeCarryMemory') : t('chatContextNudgeCarryNone')}
      </span>
      <span className="flex items-center gap-1 shrink-0">
        <Button variant="primary" onClick={onNewChat}>
          {canContinue ? t('continueInNewChat') : t('chatNew')}
        </Button>
        <Button variant="ghost" onClick={onContinue}>
          {t('chatContextNudgeContinue')}
        </Button>
      </span>
    </div>
  );
}
