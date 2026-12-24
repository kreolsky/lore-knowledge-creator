/** The html pages that load data with one personal key, each with "Disconnect"
 *  (see SYSTEM: page-live-data). A page its owner can no longer read has no title. */
import { useEffect, useState } from 'react';
import { cabinetFetch } from '../../api/cabinet';
import { Button } from '../ui';
import { useArmedAction } from '../../hooks/useArmedAction';
import { useTranslation } from '../../i18n';

/** One row of GET /api/cabinet/page-connections. */
interface PageConnection {
  id: string;
  secret_name: string;
  address: string;
  document_id: string | null;
  title: string | null;
  created_at: string;
}

/** Every page connection of the user, loaded once for all their keys. */
export function usePageConnections() {
  const [connections, setConnections] = useState<PageConnection[]>([]);
  const [loadError, setLoadError] = useState('');
  const [busyId, setBusyId] = useState<string | null>(null);
  const [failure, setFailure] = useState<{ id: string; text: string } | null>(null);

  useEffect(() => {
    let alive = true;
    cabinetFetch('page-connections', null, 'GET').then(([data, err]) => {
      if (!alive) return;
      if (err) { setLoadError(err); return; }
      setConnections((data?.connections ?? []) as PageConnection[]);
    });
    return () => { alive = false; };
  }, []);

  const disconnect = async (id: string) => {
    setBusyId(id);
    setFailure(null);
    const [, err] = await cabinetFetch(`page-connections/${encodeURIComponent(id)}`, null, 'DELETE');
    setBusyId(null);
    if (err) { setFailure({ id, text: err }); return; }
    setConnections(prev => prev.filter(c => c.id !== id));
  };

  /** The server drops a deleted key's connections with it. */
  const forgetKey = (secretName: string) =>
    setConnections(prev => prev.filter(c => c.secret_name !== secretName));

  return { connections, loadError, busyId, failure, disconnect, forgetKey };
}

function ConnectionRow({ connection, error, disabled, onDisconnect }: {
  connection: PageConnection;
  error: string;
  disabled: boolean;
  onDisconnect: () => void;
}) {
  const { t } = useTranslation();
  const action = useArmedAction();
  return (
    <li className="flex items-center gap-3">
      <div className="min-w-0 flex-1 text-xs">
        {connection.document_id === null ? (
          <span className="text-text-dim">{t('pageConnectionNoAccess')}</span>
        ) : (
          <a href={`/docs/${connection.document_id}`} className="text-text hover:underline">
            {connection.title || connection.document_id}
          </a>
        )}
        <div className="font-mono text-text-dim break-all">{connection.address}</div>
        {error && <div className="text-red">{error}</div>}
      </div>
      <Button
        size="sm"
        variant={action.armed ? 'danger' : 'ghost'}
        onClick={() => action.handleClick(onDisconnect)}
        onMouseLeave={action.disarm}
        disabled={disabled}
      >
        {t(action.armed ? 'pageConnectionDisconnectConfirm' : 'pageConnectionDisconnect')}
      </Button>
    </li>
  );
}

export function KeyPageConnections({ pages, secretName }: {
  pages: ReturnType<typeof usePageConnections>;
  secretName: string;
}) {
  const { t } = useTranslation();
  const connections = pages.connections.filter(c => c.secret_name === secretName);
  if (connections.length === 0) return null;
  return (
    <div className="pl-12 pr-3.5 pb-2">
      <p className="text-xs text-text-dim mb-1">{t('pageConnections')}</p>
      <ul className="flex flex-col gap-1.5">
        {connections.map(c => (
          <ConnectionRow
            key={c.id}
            connection={c}
            error={pages.failure?.id === c.id ? pages.failure.text : ''}
            disabled={pages.busyId === c.id}
            onDisconnect={() => void pages.disconnect(c.id)}
          />
        ))}
      </ul>
    </div>
  );
}
