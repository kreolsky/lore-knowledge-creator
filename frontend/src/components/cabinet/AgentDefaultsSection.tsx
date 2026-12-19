/** Cabinet section: the user's profile layer of the agent settings — one value per key for all
 * of the user's projects, over the admin default and under a persona that names the key.
 * An empty field inherits (the admin value is the placeholder); numbers show the admin ceiling.
 * Store slices: app-store (showToast). Server: backend/routes/cabinet_agent.py. */

import { useEffect, useState } from 'react';
import { RotateCcw } from 'lucide-react';
import { fetchAgentDefaults, patchAgentDefault, type AgentDefaultRow } from '../../api/cabinet';
import { useAppStore } from '../../store/app-store';
import { CenterHeading, Dropdown, FieldInput, IconButton, PanelLoading } from '../ui';
import { useTranslation, type TranslationKey } from '../../i18n';

const KEY_LABELS: Record<string, TranslationKey> = {
  chat_memory_budget: 'agentKeyMemoryBudget',
  chat_recall_budget: 'agentKeyRecallBudget',
  chat_recall_turns: 'agentKeyRecallTurns',
  chat_recall_max: 'agentKeyRecallMax',
  chat_recall_query: 'agentKeyRecallQuery',
  chat_memory_order: 'agentKeyMemoryOrder',
  keep_tool_trace: 'agentKeyKeepToolTrace',
  preload_defaults: 'agentKeyPreloadDefaults',
};

const INHERIT = '';

function shown(value: AgentDefaultRow['admin_value']): string {
  return value === null ? '' : String(value);
}

/** Number row: commit on blur/Enter; an empty field clears the profile value. */
function IntField({ row, onSave }: { row: AgentDefaultRow; onSave: (v: number | null) => void }) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState(shown(row.profile_value));
  useEffect(() => setDraft(shown(row.profile_value)), [row.profile_value]);
  const parsed = draft.trim() === '' ? null : Number(draft);
  const invalid = parsed !== null && (!Number.isInteger(parsed) || parsed < 0 || (row.max !== null && parsed > row.max));
  const commit = () => {
    if (invalid || parsed === row.profile_value) return;
    onSave(parsed);
  };
  return (
    <div className="flex items-center gap-2">
      <FieldInput
        className="w-[120px]"
        value={draft}
        inputMode="numeric"
        placeholder={shown(row.admin_value)}
        invalid={invalid}
        title={invalid && row.max !== null ? t('agentDefaultsMax', { max: row.max }) : undefined}
        onChange={e => setDraft(e.target.value.replace(/\D/g, ''))}
        onBlur={commit}
        onKeyDown={e => { if (e.key === 'Enter') commit(); }}
        aria-label={row.key}
      />
      {row.max !== null && <span className="text-xs text-text-dim">{t('agentDefaultsMax', { max: row.max })}</span>}
    </div>
  );
}

/** Flag / enum row: a Dropdown whose first option is "inherited (admin value)". */
function ChoiceField({ row, onSave }: { row: AgentDefaultRow; onSave: (v: boolean | string | null) => void }) {
  const { t } = useTranslation();
  const values = row.type === 'bool' ? ['true', 'false'] : row.choices;
  const label = (v: string) => (row.type === 'bool' ? t(v === 'true' ? 'agentDefaultsOn' : 'agentDefaultsOff') : v);
  const options = [
    { value: INHERIT, label: t('agentDefaultsInherited', { value: label(shown(row.admin_value)) }) },
    ...values.map(v => ({ value: v, label: label(v) })),
  ];
  const select = (v: string) => {
    if (v === INHERIT) { onSave(null); return; }
    onSave(row.type === 'bool' ? v === 'true' : v);
  };
  return <Dropdown value={shown(row.profile_value)} options={options} onSelect={select} />;
}

export function AgentDefaultsSection() {
  const { t } = useTranslation();
  const showToast = useAppStore(s => s.showToast);
  const [rows, setRows] = useState<AgentDefaultRow[] | null>(null);
  const [loadError, setLoadError] = useState('');

  useEffect(() => {
    fetchAgentDefaults().then(([data, err]) => {
      if (err || !data) { setLoadError(err ? `${t('agentDefaultsLoadFailed')}: ${err}` : t('agentDefaultsLoadFailed')); return; }
      setRows(data);
    });
  }, [t]);

  const save = async (key: string, value: number | boolean | string | null) => {
    const [data, err] = await patchAgentDefault(key, value);
    if (err || !data) { showToast(t('agentDefaultsSaveFailed', { error: err }), 'error'); return; }
    setRows(data);
  };

  if (loadError) return <p className="text-sm text-red">{loadError}</p>;
  if (!rows) return <PanelLoading />;

  return (
    <div>
      <CenterHeading>{t('cabinetSectionAgent')}</CenterHeading>
      <p className="text-xs text-text-dim mb-4">{t('agentDefaultsDescription')}</p>
      <div className="grid grid-cols-[minmax(0,1fr)_auto_auto] gap-x-3 gap-y-2 items-center">
        {rows.map(row => (
          <div key={row.key} className="contents">
            <div className="text-sm">
              {t(KEY_LABELS[row.key] ?? 'agentKeyUnknown')}
              <span className="ml-2 font-mono text-xs text-text-dim">{row.key}</span>
            </div>
            {row.type === 'int'
              ? <IntField row={row} onSave={v => save(row.key, v)} />
              : <ChoiceField row={row} onSave={v => save(row.key, v)} />}
            <IconButton
              onClick={() => save(row.key, null)}
              disabled={row.profile_value === null}
              title={t('agentDefaultsReset')}
              aria-label={t('agentDefaultsReset')}
            >
              <RotateCcw size={14} />
            </IconButton>
          </div>
        ))}
      </div>
    </div>
  );
}
