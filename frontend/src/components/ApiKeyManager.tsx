/**
 * API key management view — the SINGLE issuance surface for every capability
 * mix. Rendered inside the unified Access tab (AccessPanel.tsx).
 *
 * ARCH: one key row carries a capabilities set (widget = notes + file uploads
 * on this doc — see SYSTEM: inbox, agent = MCP/Tool-API sandboxed to this doc's
 * subtree). The server
 * returns only the raw `lore_…` token; the widget's base64 {url, token}
 * envelope is copy-time packaging built client-side ("Copy widget key"), never
 * a second key format. After create/delete the project documents are refetched
 * so the doc-tree key indicator stays server-derived.
 */

import { useState, useEffect, useRef } from 'react';
import { Copy, Check, Pencil, KeyRound, Plus } from 'lucide-react';
import { apiClient, HttpError } from '../api/client';
import { ApiKey } from '../types';
import { ArmedDeleteButton, Button, FieldCheckbox, FieldInput, IconButton, InlineRenameInput } from './ui';
import { useTranslation } from '../i18n';
import { copyWithToast } from './chat/shared/copy';
import { withOptimistic } from '../utils/optimistic';
import { useAppStore } from '../store/app-store';

interface Props {
  documentId: string;
  /** Offer the create affordance (default true). False only on the index doc
   *  for a full non-owner: ANY key on the index is owner-only at the API
   *  (whole-project scope), so the UI hides the trigger AND handleCreate
   *  early-returns — see the AccessPanel INVARIANT(security). */
  canCreate?: boolean;
}

interface FreshKey {
  keyId: string;
  token: string;
  capabilities: string[];
}

/** Copy-time packaging for the external widget app: base64 {url, token}. */
const buildWidgetEnvelope = (token: string): string =>
  btoa(JSON.stringify({ url: window.location.origin, token }));

const formatDateTime = (iso: string) => {
  try {
    const d = new Date(iso);
    return d.toLocaleDateString('ru-RU', {
      day: '2-digit', month: '2-digit', year: '2-digit',
      hour: '2-digit', minute: '2-digit',
    });
  } catch { return iso; }
};

interface AgentKeyOptionsProps {
  autoApply: boolean;
  onAutoApply: (on: boolean) => void;
  projectSkills: boolean;
  onProjectSkills: (on: boolean) => void;
}

/** The create form's options that only an agent key has. */
function AgentKeyOptions({ autoApply, onAutoApply, projectSkills, onProjectSkills }: AgentKeyOptionsProps) {
  const { t } = useTranslation();
  return (
    <div className="pl-5 flex flex-col gap-2">
      <FieldCheckbox checked={autoApply} onChange={onAutoApply} label={t('agentKeyAutoApply')} />
      <div>
        <FieldCheckbox checked={projectSkills} onChange={onProjectSkills} label={t('agentKeyProjectSkills')} />
        <div className="pl-5 text-ui-xs text-text-dim">{t('agentKeyProjectSkillsHint')}</div>
      </div>
    </div>
  );
}

/** The project-skills switch of an existing agent key; a refused change is put back with a message. */
function ProjectSkillsSwitch({ apiKey, onChange }: { apiKey: ApiKey; onChange: (updated: ApiKey) => void }) {
  const { t } = useTranslation();
  const [saving, setSaving] = useState(false);
  const handleSwitch = async (on: boolean) => {
    setSaving(true);
    await withOptimistic(
      { ...apiKey, project_skills: on },
      apiKey,
      onChange,
      () => apiClient.patch(`/api-keys/${apiKey.key_id}`, { project_skills: on }),
    );
    setSaving(false);
  };
  return (
    <FieldCheckbox
      className="mt-2 text-ui-xs"
      checked={apiKey.project_skills}
      onChange={on => { void handleSwitch(on); }}
      disabled={saving}
      label={t('agentKeyProjectSkills')}
      title={t('agentKeyProjectSkillsHint')}
    />
  );
}

export default function ApiKeyManager({ documentId, canCreate = true }: Props) {
  const { t } = useTranslation();
  // WHY: a ref, not a dep — the load runs on mount/route change, never on a language switch.
  const tRef = useRef(t);
  tRef.current = t;
  const [keys, setKeys] = useState<ApiKey[]>([]);
  const [loading, setLoading] = useState(true);
  // The raw token is the single canonical secret — both copy actions derive from it.
  const [freshKey, setFreshKey] = useState<FreshKey | null>(null);
  const [copied, setCopied] = useState<'widget' | 'token' | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const showToast = useAppStore(s => s.showToast);

  // Create form state.
  const [formOpen, setFormOpen] = useState(false);
  const [label, setLabel] = useState('');
  const [capWidget, setCapWidget] = useState(true);
  const [capAgent, setCapAgent] = useState(false);
  const [autoApply, setAutoApply] = useState(false);
  const [projectSkills, setProjectSkills] = useState(false);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    setLoading(true);
    apiClient.get(`/api-keys?document_id=${documentId}`)
      .then(setKeys)
      .catch((err) => {
        console.error('Failed to load API keys', err);
        showToast(tRef.current('failedToLoadApiKeys'), 'error');
      })
      .finally(() => setLoading(false));
  }, [documentId, showToast]);

  /** The doc-tree key indicator is server-derived — refetch documents after
   * create/delete so it reflects the new key state. */
  const refreshDocuments = async () => {
    const proj = useAppStore.getState().currentProject;
    if (!proj) return;
    try {
      const data = await apiClient.get(`/projects/${proj.project_id}`);
      useAppStore.getState().setDocuments(data.documents);
    } catch {
      showToast(t('keyTreeRefreshFailed'));
    }
  };

  const handleCreate = async () => {
    if (!canCreate || creating || (!capWidget && !capAgent)) return;
    const capabilities = [
      ...(capWidget ? ['widget'] : []),
      ...(capAgent ? ['agent'] : []),
    ];
    setCreating(true);
    try {
      const res = await apiClient.post('/api-keys', {
        document_id: documentId,
        label: label.trim(),
        capabilities,
        auto_apply: capAgent && autoApply,
        project_skills: capAgent && projectSkills,
      });
      setFreshKey({ keyId: res.key_id, token: res.token, capabilities: res.capabilities });
      setCopied(null);
      setKeys(prev => [{
        key_id: res.key_id,
        label: res.label,
        document_id: res.document_id,
        capabilities: res.capabilities,
        auto_apply: res.auto_apply,
        project_skills: res.project_skills,
        created_at: res.created_at,
        last_used_at: null,
      }, ...prev]);
      setFormOpen(false);
      setLabel('');
      // WHY: the grant is off by default for every key, not carried over from the last one.
      setProjectSkills(false);
      refreshDocuments();
    } catch (e) {
      // INVARIANT (no silent degradation): surface the backend reason. 422 =
      // a system document cannot be an agent scope root.
      if (e instanceof HttpError && e.status === 422) {
        showToast(t('agentKeyScopeSystemRejected'));
      } else {
        showToast(t('createKeyFailed'));
      }
    } finally {
      setCreating(false);
    }
  };

  const handleCopy = (kind: 'widget' | 'token') => {
    if (!freshKey) return;
    const payload = kind === 'widget' ? buildWidgetEnvelope(freshKey.token) : freshKey.token;
    copyWithToast(payload, showToast, () => {
      setCopied(kind);
      setTimeout(() => setCopied(null), 2000);
    });
  };

  const handleDelete = async (keyId: string) => {
    try {
      await apiClient.delete(`/api-keys/${keyId}`);
    } catch {
      showToast(t('deleteKeyFailed'));
      return;
    }
    setKeys(prev => prev.filter(k => k.key_id !== keyId));
    if (freshKey?.keyId === keyId) setFreshKey(null);
    refreshDocuments();
  };

  const handleRename = async (k: ApiKey) => {
    const trimmed = renameValue.trim();
    if (!trimmed || trimmed === k.label) { setRenamingId(null); return; }
    setRenamingId(null);
    await withOptimistic(
      { ...k, label: trimmed },
      k,
      (updated) => setKeys(prev => prev.map(key => key.key_id === k.key_id ? updated : key)),
      () => apiClient.patch(`/api-keys/${k.key_id}`, { label: trimmed }),
    );
  };

  if (loading) {
    return <div className="p-4 text-ui-base text-text-dim text-center">{t('loading')}</div>;
  }

  return (
    <div className="flex flex-col gap-2">
      {/* Create-key affordance. ARCH (plan "iridescent-wibbling-heron"): the
       * manager owns its own visible trigger now — it used to rely on a hidden
       * <button data-create-key> clicked externally via document.querySelector
       * from the ReferencesPanel header. With the move to the unified Access
       * tab the manager must be self-contained, so the trigger is visible here. */}
      {!formOpen && canCreate && (
        <Button variant="dashed" onClick={() => setFormOpen(true)}>
          <Plus size={13} />
          {t('createKey')}
        </Button>
      )}

      {formOpen && (
        <div className="bg-surface2 border border-border-soft p-3 flex flex-col gap-2">
          <FieldInput
            value={label}
            onChange={e => setLabel(e.target.value)}
            placeholder={t('unnamedKey')}
            autoFocus
          />
          <FieldCheckbox checked={capWidget} onChange={setCapWidget} label={t('keyCapWidget')} />
          <FieldCheckbox checked={capAgent} onChange={setCapAgent} label={t('keyCapAgent')} />
          {capAgent && (
            <AgentKeyOptions
              autoApply={autoApply} onAutoApply={setAutoApply}
              projectSkills={projectSkills} onProjectSkills={setProjectSkills}
            />
          )}
          <div className="flex items-center gap-2">
            <Button
              variant="primary"
              onClick={handleCreate}
              disabled={creating || (!capWidget && !capAgent)}
            >
              <KeyRound size={13} />
              {t('createKey')}
            </Button>
            <Button variant="ghost" onClick={() => setFormOpen(false)}>
              {t('cancel')}
            </Button>
          </div>
        </div>
      )}

      {/* Key list */}
      {keys.length === 0 && !formOpen && (
        <div className="py-4 px-2 text-ui-base text-text-dim text-center">
          {t('noApiKeysForDoc')}
        </div>
      )}

      {keys.map(k => {
        const isFresh = freshKey?.keyId === k.key_id;
        return (
          <div
            key={k.key_id}
            className="bg-surface2 border border-border-soft p-3 transition-all duration-150 hover:border-border hover:bg-surface3 cursor-default"
            style={isFresh ? {
              border: '1px solid var(--green)',
              background: 'var(--green-soft, rgba(34,197,94,0.08))',
            } : undefined}
          >
            <div className="flex justify-between items-center">
              <div className="flex-1 min-w-0">
                {renamingId === k.key_id ? (
                  <InlineRenameInput
                    className="doc-rename-input"
                    value={renameValue}
                    onChange={setRenameValue}
                    onCommit={() => { void handleRename(k); }}
                    onCancel={() => setRenamingId(null)}
                  />
                ) : (
                  <div className="text-ui-base font-medium flex items-center gap-1.5">
                    <span className="truncate">{k.label || t('unnamedKey')}</span>
                    {k.capabilities?.includes('widget') && (
                      <span className="shrink-0 text-ui-2xs px-1 py-0.5 bg-[var(--blue)] text-white">
                        {t('keyBadgeWidget')}
                      </span>
                    )}
                    {k.capabilities?.includes('agent') && (
                      <span className="shrink-0 text-ui-2xs px-1 py-0.5 bg-[var(--red)] text-white">
                        {t('keyBadgeAgent')}
                        {k.auto_apply ? ' · rw' : ' · ro'}
                      </span>
                    )}
                  </div>
                )}
                <div className="text-ui-xs text-text-dim mt-0.5">
                  Created {formatDateTime(k.created_at)}
                  {k.last_used_at && <> · Used {formatDateTime(k.last_used_at)}</>}
                </div>
                {isFresh && (
                  <div className="text-ui-2xs text-green mt-0.5">
                    {t('agentKeyTokenShownOnce')}
                  </div>
                )}
              </div>
              <div className="flex items-center gap-0.5 shrink-0">
                <IconButton
                  size="sm"
                  title={t('rename')}
                  onClick={() => { setRenamingId(k.key_id); setRenameValue(k.label); }}
                >
                  <Pencil size={13} />
                </IconButton>
                <ArmedDeleteButton onFire={() => handleDelete(k.key_id)} title={t('deleteKey')} />
              </div>
            </div>
            {k.capabilities.includes('agent') && (
              <ProjectSkillsSwitch
                apiKey={k}
                onChange={(updated) => setKeys(prev => prev.map(key => key.key_id === k.key_id ? updated : key))}
              />
            )}
            {isFresh && (
              <div className="flex items-center gap-1.5 mt-2">
                {freshKey!.capabilities.includes('widget') && (
                  <Button variant="ghost" size="sm" onClick={() => handleCopy('widget')}>
                    {copied === 'widget' ? <Check size={13} /> : <Copy size={13} />}
                    {t('copyWidgetKey')}
                  </Button>
                )}
                {freshKey!.capabilities.includes('agent') && (
                  <Button variant="ghost" size="sm" onClick={() => handleCopy('token')}>
                    {copied === 'token' ? <Check size={13} /> : <Copy size={13} />}
                    {t('copyToken')}
                  </Button>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
