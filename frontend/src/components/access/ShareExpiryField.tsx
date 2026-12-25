/** The last day of a document's own public link (SYSTEM: access-panel).
 *
 * A date is written to EVERY live own row: older documents may carry several, and one
 * without a date keeps the document public. For the same reason the field shows the
 * loosest of them — any endless row reads as "no end date".
 */
import { X } from 'lucide-react';
import { updateShareExpiry, type DocumentShare } from '../../api/public-share';
import { useTranslation } from '../../i18n';
import { DateField, IconButton } from '../ui';
import type { RunShareWrite } from './share-state';

/** Today in the browser's timezone, `YYYY-MM-DD`. */
function localToday(): string {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
}

/** The day the last of the rows stops working, or '' when one never does. */
function loosestEnd(shares: DocumentShare[]): string {
  return shares.reduce((end, s) => (end && s.expires_on ? (s.expires_on > end ? s.expires_on : end) : ''),
    shares[0]?.expires_on ?? '');
}

export function ShareExpiryField({ shares, busy, runWrite }: {
  shares: DocumentShare[];
  busy: boolean;
  runWrite: RunShareWrite;
}) {
  const { t } = useTranslation();
  const value = loosestEnd(shares);
  const today = localToday();

  // INVARIANT: only the clear button sends null.  Why: a half-deleted date must never
  // make the link endless — DateField turns red and reports nothing.
  const save = (expiresOn: string | null) => {
    void runWrite(
      shares.map(s => ({ ...s, expires_on: expiresOn })),
      async () => { for (const s of shares) await updateShareExpiry(s.share_id, expiresOn); },
      t('accessShareExpiryError'),
    );
  };

  return (
    <div className="flex flex-wrap items-center gap-2 mt-1.5">
      <span className="text-ui-sm text-text">{t('accessShareUntil')}</span>
      <DateField ariaLabel={t('accessShareUntil')} value={value} min={today} today={today}
        disabled={busy} onChange={save} />
      {value ? (
        <IconButton title={t('accessShareExpiryClear')} aria-label={t('accessShareExpiryClear')}
          disabled={busy} onClick={() => save(null)}>
          <X size={14} />
        </IconButton>
      ) : (
        <span className="text-ui-xs text-text-dim">{t('accessShareNoEnd')}</span>
      )}
    </div>
  );
}
