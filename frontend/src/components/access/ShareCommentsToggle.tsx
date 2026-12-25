/** The "allow comments" checkbox of a document's own public link (SYSTEM: access-panel). */
import { updateShareComments, type DocumentShare } from '../../api/public-share';
import { useTranslation } from '../../i18n';
import { FieldCheckbox } from '../ui';
import type { RunShareWrite } from './share-state';

export function ShareCommentsToggle({ share, shares, busy, runWrite }: {
  share: DocumentShare;
  shares: DocumentShare[];
  busy: boolean;
  runWrite: RunShareWrite;
}) {
  const { t } = useTranslation();

  const toggle = () => {
    const next = !share.allow_comments;
    void runWrite(
      shares.map(s => (s.share_id === share.share_id ? { ...s, allow_comments: next } : s)),
      () => updateShareComments(share.share_id, next),
      t('accessShareCommentsError'),
    );
  };

  return (
    <div className="mt-1.5">
      <FieldCheckbox
        checked={!!share.allow_comments}
        disabled={busy}
        onChange={toggle}
        label={t('accessAllowComments')}
      />
      {/* Visibility hint: with comments on, every note on the document is
          shown to link holders with author names — no member-only thread. */}
      {!!share.allow_comments && (
        <p className="text-ui-xs text-text-dim mt-1">{t('accessAllowCommentsHint')}</p>
      )}
    </div>
  );
}
