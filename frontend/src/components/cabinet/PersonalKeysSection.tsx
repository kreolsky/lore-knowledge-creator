/** Cabinet section: the user's own API keys for other services (SYSTEM: user-secrets).
 *
 * Same row shape as the MCP sections: one collapsible row per key (chevron ·
 * name · hosts · enabled · armed delete), the form in the expanded panel, a
 * create panel above the list. Under each key: the html pages that use it.
 */

import { useEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Trash2 } from 'lucide-react';
import { cabinetFetch } from '../../api/cabinet';
import { createArmedAction, type ArmedActionCore } from '../../hooks/useArmedAction';
import { Button, CenterHeading, FieldCheckbox, IconButton } from '../ui';
import { useTranslation } from '../../i18n';
import { KeyPageConnections, usePageConnections } from './KeyPageConnections';
import { SecretForm, type SecretBody } from './SecretForm';

/** One personal key row from GET /api/cabinet/secrets — metadata only.
 * INVARIANT(security): the value and the base path never reach the client;
 * `is_set` false means "re-enter key", `has_base_path` only says a path is stored.
 * Why: the browser is outside the vault's trust boundary — chat frames relay
 * payloads toward the model and a leaked session cookie reads the cabinet —
 * so both exist only in the server-side Fernet ciphertext. */
export interface SecretRow {
  name: string;
  description: string;
  hosts: string[];
  header_name: string;
  header_template: string;
  query_param: string;
  enabled: boolean;
  skip_approval: boolean;
  is_set: boolean;
  has_base_path: boolean;
  updated_at: string | null;
}

// WHY: `+` is outside the secret-name charset, so no row can collide with the create panel.
const NEW_PANEL = '+new';

/** The armed row's name and the core that arms it. */
function useArmedDelete(): [string | null, ArmedActionCore<string>] {
  // INVARIANT(security): delete-arming is keyed by the secret's NAME — one
  // armed row at a time. Why: a shared boolean flag (the single-button hook)
  // lights every row's delete at once, and since the sole key 'on' matches any
  // row's handleClick, a second click on a DIFFERENT row would delete that row
  // without its own confirmation. The keyed core keeps arming and execution on
  // the same row (same shape as the table-block toolbar, SYSTEM: armed-action).
  const [armedDelete, setArmedDelete] = useState<string | null>(null);
  const deleteArmedRef = useRef<ArmedActionCore<string> | null>(null);
  if (deleteArmedRef.current === null) {
    deleteArmedRef.current = createArmedAction<string>(2000, setArmedDelete);
  }
  const deleteArmed = deleteArmedRef.current;
  useEffect(() => () => deleteArmed.dispose(), [deleteArmed]);
  return [armedDelete, deleteArmed];
}

export function PersonalKeysSection() {
  const { t } = useTranslation();
  const [secrets, setSecrets] = useState<SecretRow[] | null>(null);
  const [loadError, setLoadError] = useState('');
  const pages = usePageConnections();
  // NEW_PANEL = the create panel; otherwise the expanded row's name.
  const [expanded, setExpanded] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ id: string; text: string } | null>(null);
  const [deletedFlash, setDeletedFlash] = useState(false);
  const [armedDelete, deleteArmed] = useArmedDelete();

  useEffect(() => {
    let alive = true;
    cabinetFetch('secrets', null, 'GET').then(([data, err]) => {
      if (!alive) return;
      if (err) { setLoadError(err); return; }
      setSecrets((data?.secrets ?? []) as SecretRow[]);
    });
    return () => { alive = false; };
  }, []);

  const replaceRow = (name: string, row: SecretRow) =>
    setSecrets(prev => (prev ?? []).map(s => (s.name === name ? row : s)));

  const closeForm = () => { setExpanded(null); setMsg(null); };

  const create = async (body: SecretBody) => {
    setBusy(NEW_PANEL);
    setMsg(null);
    const [data, err] = await cabinetFetch('secrets', body, 'POST');
    setBusy(null);
    if (err) { setMsg({ id: NEW_PANEL, text: err }); return; }
    const row = data as SecretRow;
    setSecrets(prev => [...(prev ?? []), row].sort((a, b) => a.name.localeCompare(b.name)));
    // The open panel starts with a ready request to the agent.
    setExpanded(row.name);
  };

  const save = async (row: SecretRow, body: SecretBody) => {
    setBusy(row.name);
    setMsg(null);
    const [data, err] = await cabinetFetch(`secrets/${encodeURIComponent(row.name)}`, body);
    setBusy(null);
    if (err) { setMsg({ id: row.name, text: err }); return; }
    replaceRow(row.name, data as SecretRow);
    setExpanded(null);
  };

  const toggleEnabled = async (row: SecretRow, enabled: boolean) => {
    setBusy(row.name);
    setMsg(null);
    const [data, err] = await cabinetFetch(`secrets/${encodeURIComponent(row.name)}`, { enabled });
    setBusy(null);
    if (err) { setMsg({ id: row.name, text: err }); return; }
    replaceRow(row.name, data as SecretRow);
  };

  const remove = async (row: SecretRow) => {
    setBusy(row.name);
    setMsg(null);
    const [, err] = await cabinetFetch(`secrets/${encodeURIComponent(row.name)}`, null, 'DELETE');
    setBusy(null);
    if (err) { setMsg({ id: row.name, text: err }); return; }
    setSecrets(prev => (prev ?? []).filter(s => s.name !== row.name));
    pages.forgetKey(row.name);
    if (expanded === row.name) setExpanded(null);
    setDeletedFlash(true);
    setTimeout(() => setDeletedFlash(false), 2000);
  };

  return (
    <div>
      <CenterHeading>{t('personalKeys')}</CenterHeading>
      <p className="text-xs text-text-dim mb-3">{t('personalKeysDescription')}</p>

      {secrets === null ? (
        <p className={['text-sm', loadError ? 'text-red' : 'text-text-dim'].join(' ')}>
          {loadError || t('loading')}
        </p>
      ) : (
        <>
          {expanded === NEW_PANEL ? (
            <div className="py-4 border-b border-border-soft">
              <SecretForm
                key="new"
                initial={null}
                disabled={busy === NEW_PANEL}
                error={msg?.id === NEW_PANEL ? msg.text : null}
                onSave={body => void create(body)}
                onCancel={closeForm}
              />
            </div>
          ) : (
            <Button variant="primary" onClick={() => { setExpanded(NEW_PANEL); setMsg(null); }}>
              {t('addSecretKey')}
            </Button>
          )}

          {pages.loadError && (
            <p className="text-xs text-red mt-3">{t('pageConnectionsLoadFailed')} {pages.loadError}</p>
          )}
          <div className="flex flex-col gap-0.5 mt-3">
            {secrets.length === 0 && <p className="text-sm text-text-dim">{t('noSecretsYet')}</p>}
            {secrets.map(row => {
              const open = expanded === row.name;
              return (
                <section
                  key={row.name}
                  className={`hover:bg-surface2 transition-colors duration-150 ${open ? 'bg-surface2' : 'bg-surface'}`}
                >
                  <div className="py-2.5 px-3.5 flex items-center gap-3">
                    <IconButton onClick={() => { setExpanded(open ? null : row.name); setMsg(null); }}>
                      {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                    </IconButton>
                    <span className="text-sm font-medium font-mono text-text truncate">{row.name}</span>
                    <span className="text-xs text-text-dim font-mono truncate whitespace-nowrap">
                      {row.hosts.join(' · ')}
                    </span>
                    <span className="flex-1" />
                    <FieldCheckbox
                      checked={row.enabled}
                      onChange={enabled => void toggleEnabled(row, enabled)}
                      label=""
                      title={t('secretEnabled')}
                      disabled={busy === row.name}
                    />
                    <IconButton
                      danger
                      filled={armedDelete === row.name}
                      title={t('delete')}
                      onClick={() => deleteArmed.handleClick(row.name, () => void remove(row))}
                      onMouseLeave={deleteArmed.disarm}
                      disabled={busy === row.name}
                    >
                      <Trash2 size={14} />
                    </IconButton>
                  </div>
                  {row.description && (
                    <p className="text-xs text-text-dim truncate pl-14 pr-3.5 pb-2 -mt-1">{row.description}</p>
                  )}
                  {open && (
                    <div className="border-t border-border py-2 px-3.5">
                      <SecretForm
                        key={row.name}
                        initial={row}
                        disabled={busy === row.name}
                        error={msg?.id === row.name ? msg.text : null}
                        onSave={body => void save(row, body)}
                        onCancel={closeForm}
                      />
                    </div>
                  )}
                  {!row.is_set && !open && (
                    <p className="text-xs text-red truncate pl-14 pr-3.5 pb-2 -mt-1">{t('secretReenter')}</p>
                  )}
                  <KeyPageConnections pages={pages} secretName={row.name} />
                  {msg?.id === row.name && !open && <p className="text-xs px-3.5 pb-2 text-red">{msg.text}</p>}
                </section>
              );
            })}
          </div>
        </>
      )}

      {deletedFlash && <p className="text-xs mt-1 text-green">{t('secretDeleted')}</p>}
    </div>
  );
}
