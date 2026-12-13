/**
 * TokenRedirect — legacy /s/:token → /docs/:id (plan "public-document-ids").
 *
 * The canonical URL is now /docs/<document_id>. A visitor holding a legacy
 * /s/:token link is forwarded: resolve the token to its share-root document_id
 * (the legacy /public/{token}/tree endpoint still returns root_id), then
 * <Navigate replace> to /docs/<root_id>. From there SessionRoute takes over
 * (anonymous → PublicSharePage document-keyed). The redirect is a one-shot
 * resolver — once the ecosystem's links are regenerated to /docs/<id> (the mint
 * response already returns that URL), this path is rarely hit.
 *
 * INVARIANT: a bad/expired token surfaces the public not-found state (no blank,
 * no redirect loop). Why: publicTree 404s and we render NotFound — a uniform
 * anonymous 404 with no existence oracle, mirroring the public-share surface.
 * Any other failure (network, 5xx) is an error state with Retry, never NotFound:
 * telling a holder of a valid link that it is gone would be a false verdict.
 * The token never appears in the destination URL.
 */

import { useEffect, useState } from 'react';
import { useParams, Navigate, useNavigate } from 'react-router-dom';
import { publicTree } from '../api/public-share';
import { isAccessRefusal } from '../api/client';
import { docUrl } from '../utils/routing';
import { useTranslation } from '../i18n';
import { Button, RouteLoading } from '../components/ui';

function NotFound() {
  const navigate = useNavigate();
  const { t } = useTranslation();
  return (
    <div className="h-dvh flex flex-col items-center justify-center gap-4 bg-bg text-text">
      <h1 className="text-lg font-medium text-text-dim">{t('publicShareNotFound')}</h1>
      <Button variant="primary" onClick={() => navigate('/')}>{t('backToHome')}</Button>
    </div>
  );
}

function LoadFailed({ onRetry }: { onRetry: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="h-dvh flex flex-col items-center justify-center gap-4 bg-bg text-text">
      <h1 className="text-lg font-medium text-text-dim">{t('publicShareFailed')}</h1>
      <Button variant="primary" onClick={onRetry}>{t('retry')}</Button>
    </div>
  );
}

type Outcome = 'pending' | 'not-found' | 'failed';

export function TokenRedirect() {
  const { token = '' } = useParams<{ token: string }>();
  const [rootId, setRootId] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<Outcome>('pending');
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setOutcome('pending');
    publicTree(token)
      .then((tree) => { if (!cancelled) setRootId(tree.root_id); })
      .catch((err: unknown) => {
        if (!cancelled) setOutcome(isAccessRefusal(err) ? 'not-found' : 'failed');
      });
    return () => { cancelled = true; };
  }, [token, attempt]);

  if (outcome === 'not-found') return <NotFound />;
  if (outcome === 'failed') return <LoadFailed onRetry={() => setAttempt(a => a + 1)} />;
  if (rootId) return <Navigate replace to={docUrl(rootId)} />;
  return <RouteLoading className="h-dvh bg-bg text-text" />;
}
