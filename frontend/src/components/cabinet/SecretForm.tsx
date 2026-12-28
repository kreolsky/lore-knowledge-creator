/** The create/edit form of one private key (SYSTEM: user-secrets).
 *
 * A credential pasted as the service handed it out fills the server and the way of
 * signing in (`utils/pasted-credential.ts`); everything it fills is a visible field.
 * The auth shape is picked from client presets that map onto the three stored
 * fields (header_name, header_template, query_param); a row's preset is derived
 * from those fields, never stored.
 */

import { useState, type ClipboardEvent, type ReactNode } from 'react';
import { ChevronDown, ChevronRight } from 'lucide-react';
import { Button, FieldCheckbox, FieldInput, SegmentedControl } from '../ui';
import { useTranslation } from '../../i18n';
import { parseAddress, readPastedCredential, type PasteProblem } from '../../utils/pasted-credential';
import type { SecretRow } from './PersonalKeysSection';

type Preset = 'bearer' | 'xapikey' | 'basic' | 'query' | 'custom';

// Server defaults (user_secrets.DEFAULT_*) — also what Query mode leaves in
// the header fields, since the server sends no header when query_param is set.
const DEFAULT_HEADER = 'Authorization';
const DEFAULT_TEMPLATE = 'Bearer {{value}}';

/** Header presets: (header_name, header_template); Query and Custom are not here. */
const HEADER_PRESETS: Record<'bearer' | 'xapikey' | 'basic', [string, string]> = {
  bearer: [DEFAULT_HEADER, DEFAULT_TEMPLATE],
  xapikey: ['X-API-Key', '{{value}}'],
  basic: [DEFAULT_HEADER, 'Basic {{value_b64}}'],
};

/** A row's preset, derived from its stored fields; no match ⇒ Custom. */
function derivePreset(row: SecretRow): Preset {
  if (row.query_param) return 'query';
  const hit = (Object.keys(HEADER_PRESETS) as (keyof typeof HEADER_PRESETS)[]).find(p => {
    const [name, template] = HEADER_PRESETS[p];
    return row.header_name.toLowerCase() === name.toLowerCase() && row.header_template === template;
  });
  return hit ?? 'custom';
}

/** Split the hosts input (comma/semicolon/space separated) into entries, a full
 * address reduced to its host; the backend re-validates and canonicalizes each
 * `host[:port]` / `*.domain`. */
function parseHosts(input: string): string[] {
  return input.split(/[,;\s]+/).filter(Boolean).map(h => parseAddress(h)?.host ?? h);
}

/** Is this host already listed, itself or under a `*.domain` mask? */
function hostListed(host: string, listed: string[]): boolean {
  return listed.map(h => h.toLowerCase()).some(h => h === host || (h.startsWith('*.') && host.endsWith(h.slice(1))));
}

export type SecretBody = Record<string, unknown>;

/** How the key is passed: the preset plus the fields only Query and Custom show. */
interface AuthShape {
  preset: Preset;
  queryParam: string;
  headerName: string;
  headerTemplate: string;
}

function initialAuth(row: SecretRow | null): AuthShape {
  const preset = row ? derivePreset(row) : 'bearer';
  const custom = preset === 'custom' ? row : null;
  return {
    preset,
    queryParam: row?.query_param || 'key',
    headerName: custom?.header_name ?? '',
    headerTemplate: custom?.header_template ?? '',
  };
}

function authFields({ preset, queryParam, headerName, headerTemplate }: AuthShape): SecretBody {
  if (preset === 'query') {
    return { header_name: DEFAULT_HEADER, header_template: DEFAULT_TEMPLATE, query_param: queryParam.trim() };
  }
  const [h, tpl] = preset === 'custom'
    ? [headerName.trim() || DEFAULT_HEADER, headerTemplate.trim() || DEFAULT_TEMPLATE]
    : HEADER_PRESETS[preset];
  // query_param goes on every save: '' clears a former Query row.
  return { header_name: h, header_template: tpl, query_param: '' };
}

const PROBLEM_KEYS = {
  noCredential: 'secretPasteNoCredential',
  manyCredentials: 'secretPasteManyCredentials',
  manyAddresses: 'secretPasteManyAddresses',
} as const satisfies Record<PasteProblem, string>;

function LabelledField({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div>
      <label className="block">
        <span className="field-label block">{label}</span>
        {children}
      </label>
      {hint && <p className="text-xs text-text-dim mt-1">{hint}</p>}
    </div>
  );
}

/** A ready request to the agent that uses this key. */
function AgentRequest({ row }: { row: SecretRow }) {
  const { t } = useTranslation();
  // A mask never covers the domain itself, so its `*` stays a visible blank to fill in.
  const host = row.hosts.find(h => !h.startsWith('*.'))
    ?? row.hosts[0]?.replace('*', `<${t('secretSubdomain')}>`);
  if (!host) return null;
  const url = host.endsWith(':80') ? `http://${host.slice(0, -3)}/` : `https://${host}/`;
  return (
    <div>
      <div className="field-label">{t('secretAskAgent')}</div>
      <p className="text-sm text-text break-words">{t('secretAskAgentRequest', { url, name: row.name })}</p>
    </div>
  );
}

/** What the last paste was read as, or why it was refused. */
interface PasteNote {
  text: string;
  refused: boolean;
}

/** The key itself, with what a paste was read as and where the key goes. */
function ValueField({ initial, moving, preset, hosts, value, invalid, note, onChange, onPaste, disabled }: {
  initial: SecretRow | null;
  moving: boolean;
  preset: Preset;
  hosts: string[];
  value: string;
  invalid: boolean;
  note: PasteNote | null;
  onChange: (value: string) => void;
  onPaste: (e: ClipboardEvent<HTMLInputElement>) => void;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  const placeholder = [
    moving && t('secretHostsNeedValue'),
    initial && (initial.is_set ? t('secretKeepValue') : t('secretReenter')),
    preset === 'basic' && t('secretBasicValuePlaceholder'),
    t('secretValuePlaceholder'),
  ].find(Boolean) as string;
  return (
    <div>
      <LabelledField label={t('secretValueLabel')} hint={t('secretValueHint')}>
        <FieldInput
          onPanel
          type="password"
          value={value}
          onChange={e => onChange(e.target.value)}
          onPaste={onPaste}
          placeholder={placeholder}
          autoComplete="new-password"
          maxLength={8192}
          disabled={disabled}
          invalid={invalid}
          autoFocus={!initial}
        />
      </LabelledField>
      {note && (
        <p role="status" className={`text-xs mt-1 ${note.refused ? 'text-red' : 'text-green'}`}>{note.text}</p>
      )}
      {invalid && <p className="text-xs text-red mt-1">{t('secretBasicNeedsColon')}</p>}
      {/* The key field names its destination, at the exact field where the
          value is typed. */}
      {hosts.length > 0 && (
        <p className="text-xs text-text-dim font-mono mt-1">
          {t('secretGoesTo', { hosts: hosts.join(' · ') })}
        </p>
      )}
    </div>
  );
}

/** The way of signing in, with the fields Query and Custom need. */
function AuthFieldset({ auth, onChange, disabled }: {
  auth: AuthShape;
  onChange: (patch: Partial<AuthShape>) => void;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-col gap-2">
      <div>
        <div className="field-label">{t('secretAuthLabel')}</div>
        <SegmentedControl
          ariaLabel={t('secretAuthLabel')}
          options={[
            { value: 'bearer', label: 'Bearer' },
            { value: 'xapikey', label: 'X-API-Key' },
            { value: 'basic', label: 'Basic' },
            { value: 'query', label: t('secretPresetQuery') },
            { value: 'custom', label: t('secretPresetCustom') },
          ]}
          value={auth.preset}
          onChange={p => onChange({ preset: p as Preset })}
          disabled={disabled}
        />
        <p className="text-xs text-text-dim mt-1">{t('secretAuthHint')}</p>
      </div>
      {auth.preset === 'query' && (
        <LabelledField label={t('secretQueryParamLabel')}>
          <FieldInput
            onPanel
            className="font-mono w-full"
            value={auth.queryParam}
            onChange={e => onChange({ queryParam: e.target.value })}
            placeholder={t('secretQueryParamPlaceholder')}
            maxLength={64}
            disabled={disabled}
          />
        </LabelledField>
      )}
      {auth.preset === 'custom' && (
        <div>
          <div className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-2">
            <LabelledField label={t('secretHeaderNameLabel')}>
              <FieldInput
                onPanel
                className="font-mono w-full"
                value={auth.headerName}
                onChange={e => onChange({ headerName: e.target.value })}
                placeholder={t('secretHeaderNamePlaceholder')}
                disabled={disabled}
              />
            </LabelledField>
            <LabelledField label={t('secretHeaderTemplateLabel')}>
              <FieldInput
                onPanel
                className="font-mono w-full"
                value={auth.headerTemplate}
                onChange={e => onChange({ headerTemplate: e.target.value })}
                placeholder={t('secretHeaderTemplatePlaceholder')}
                disabled={disabled}
              />
            </LabelledField>
          </div>
          <p className="text-xs text-text-dim mt-1">{t('secretHeaderHint')}</p>
        </div>
      )}
    </div>
  );
}

/** The hidden base path behind its «Advanced» toggle. */
function AdvancedBasePath({ initial, moving, value, onChange, disabled }: {
  initial: SecretRow | null;
  moving: boolean;
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  // A path stored or to re-enter must not hide behind a closed toggle.
  const [open, setOpen] = useState(!!initial && (initial.has_base_path || !initial.is_set));
  return (
    <>
      <div>
        <Button onClick={() => setOpen(o => !o)} disabled={disabled}>
          {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          {t('secretAdvanced')}
        </Button>
      </div>
      {open && (
        <LabelledField label={t('secretBasePathLabel')}>
          {/* A secret like the value: password type, never prefilled. */}
          <FieldInput
            onPanel
            className="font-mono w-full"
            type="password"
            value={value}
            onChange={e => onChange(e.target.value)}
            placeholder={[
              initial?.has_base_path && moving && t('secretBasePathDropOnMove'),
              initial?.has_base_path && t('secretKeepValue'),
              t('secretBasePathPlaceholder'),
            ].find(Boolean) as string}
            autoComplete="new-password"
            maxLength={1024}
            disabled={disabled}
          />
        </LabelledField>
      )}
    </>
  );
}

/** Create/edit form — one instance at a time; `key` at the mount site resets it.
 * INVARIANT(security): the value and base path fields are write-only — the API never
 * returns them, and the form never echoes them back (edit prefill leaves them empty).
 * Why: an echoed value would land in React state, devtools and any future
 * toast — the exact surfaces the vault keeps the key out of. */
export function SecretForm({ initial, disabled, error, onSave, onCancel }: {
  initial: SecretRow | null;
  disabled: boolean;
  error: string | null;
  onSave: (body: SecretBody) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState(initial?.name ?? '');
  const [description, setDescription] = useState(initial?.description ?? '');
  const [hostsInput, setHostsInput] = useState(initial?.hosts.join(', ') ?? '');
  const [value, setValue] = useState('');
  const [basePath, setBasePath] = useState('');
  const [skipApproval, setSkipApproval] = useState(initial?.skip_approval ?? false);
  const [auth, setAuth] = useState(() => initialAuth(initial));
  const [pasteNote, setPasteNote] = useState<PasteNote | null>(null);
  const patchAuth = (patch: Partial<AuthShape>) => setAuth(prev => ({ ...prev, ...patch }));

  const hosts = parseHosts(hostsInput);
  // Moving a key needs the value again — the server refuses otherwise (see
  // _secret_update_sets); this only says so before the click.
  const hostsChanged = !!initial && [...hosts].sort().join() !== [...initial.hosts].sort().join();
  const pathValue = basePath.trim();
  // Such a header is always malformed: the service would answer 401 with no hint.
  const basicWithoutColon = auth.preset === 'basic' && !!value && !value.includes(':');

  const pasteValue = (e: ClipboardEvent<HTMLInputElement>) => {
    const pasted = readPastedCredential(e.clipboardData.getData('text'));
    if (pasted.kind === 'plain') return;
    e.preventDefault();
    if (pasted.kind === 'problem') {
      setPasteNote({ text: t(PROBLEM_KEYS[pasted.problem]), refused: true });
      return;
    }
    const { scheme, host, hadPath } = pasted;
    setValue(pasted.value);
    patchAuth(scheme === 'basicEncoded'
      ? { preset: 'custom', headerName: DEFAULT_HEADER, headerTemplate: 'Basic {{value}}' }
      : { preset: scheme });
    // WHY: a new password for a listed host must not unbind the key's other hosts
    // or drop its stored base path, which a move does.
    if (host && !hostListed(host, hosts)) setHostsInput(host);
    if (host && !name.trim()) setName(host.split(/[.:]/)[0]);
    const way = scheme === 'bearer' ? 'Bearer' : 'Basic';
    setPasteNote({
      text: [
        host ? t('secretPasteRecognisedHost', { way, host }) : t('secretPasteRecognised', { way }),
        hadPath && t('secretPastePathDropped'),
      ].filter(Boolean).join(' '),
      refused: false,
    });
  };

  const save = () => {
    onSave({
      ...(initial ? {} : { name: name.trim() }),
      description: description.trim(),
      hosts,
      skip_approval: skipApproval,
      ...authFields(auth),
      ...(value ? { value } : {}),
      ...(pathValue ? { base_path: pathValue } : {}),
    });
  };

  // What the server refuses in words (a part missing on a move, a key with
  // neither value nor path) is not repeated here.
  const canSave = hosts.length > 0
    && !basicWithoutColon
    && (auth.preset !== 'query' || !!auth.queryParam.trim())
    && (initial ? !(hostsChanged && !value && !pathValue) : !!name.trim() && (!!value || !!pathValue));

  return (
    <div className="flex flex-col gap-3">
      {initial?.is_set && <AgentRequest row={initial} />}
      {initial && !initial.is_set && (
        <p className="text-xs text-red">{t('secretReenter')} — {t('secretReenterHint')}</p>
      )}
      <ValueField
        initial={initial}
        moving={hostsChanged}
        preset={auth.preset}
        hosts={hosts}
        value={value}
        invalid={basicWithoutColon}
        note={pasteNote}
        onChange={typed => { setValue(typed); setPasteNote(null); }}
        onPaste={pasteValue}
        disabled={disabled}
      />
      <LabelledField label={t('secretHostsLabel')} hint={t('secretHostsHint')}>
        <FieldInput
          onPanel
          className="font-mono w-full"
          value={hostsInput}
          onChange={e => setHostsInput(e.target.value)}
          placeholder={t('secretHostsPlaceholder')}
          disabled={disabled}
        />
      </LabelledField>
      {/* The server never renames — PATCH addresses the row by name. */}
      <LabelledField label={t('name')}>
        <FieldInput
          onPanel
          className="font-mono w-full"
          value={name}
          onChange={e => setName(e.target.value)}
          placeholder={t('secretNamePlaceholder')}
          maxLength={64}
          disabled={disabled || !!initial}
        />
      </LabelledField>
      <LabelledField label={t('secretDescriptionLabel')}>
        <FieldInput
          onPanel
          value={description}
          onChange={e => setDescription(e.target.value)}
          placeholder={t('secretDescriptionPlaceholder')}
          maxLength={2000}
          disabled={disabled}
        />
      </LabelledField>
      <AuthFieldset auth={auth} onChange={patchAuth} disabled={disabled} />
      <FieldCheckbox
        checked={skipApproval}
        onChange={setSkipApproval}
        label={t('secretSkipApproval')}
        title={t('secretSkipApprovalHint')}
        disabled={disabled}
      />
      <AdvancedBasePath
        initial={initial}
        moving={hostsChanged}
        value={basePath}
        onChange={setBasePath}
        disabled={disabled}
      />
      <div className="flex gap-2 items-center">
        <Button variant="primary" onClick={save} disabled={disabled || !canSave}>
          {t('save')}
        </Button>
        <Button onClick={onCancel} disabled={disabled}>{t('cancel')}</Button>
        {error && <span className="text-xs text-red">{error}</span>}
      </div>
    </div>
  );
}
