/** Decision card for a still-held mutating call (mid-turn approval).
 *
 * Rendered by the turn's `lore/verdict-ask` node (turn-nodes.tsx), live and
 * after a reload alike. Three actions — allow once, allow the
 * tool for the session, reject with text. Publishing the verdict resolves the
 * held call; the resolved call's tool result replaces the card.
 *
 * Between a delivered verdict and that tool result the card is already
 * answered: it folds to a status line with no buttons (see the INVARIANT on
 * `decided`).
 *
 * `argsRaw` (optional): the held call's own arguments, read off its tool-call
 * node by the caller — the ask frame itself carries only {turn, callId,
 * toolName, perCall}, and dsh appends the call node BEFORE asking. An ask
 * whose call node is missing passes nothing and keeps the bare card.
 */

import { useState } from 'react';
import { ShieldAlert, AlertTriangle } from 'lucide-react';
import { Button, FieldInput } from '../ui';
import { ToolPlate } from './ToolPlate';
import type { PendingVerdict } from '../../types';
import type { VerdictOutcome } from '../../store/chat-store/types';
import { useChatStore } from '../../store/chat-store';
import { useAppStore } from '../../store/app-store';
import { useTranslation } from '../../i18n';

/** One diff half. Clamped (max-h + scroll) so a huge string cannot blow up
 * the chat column; red = removed, green = added (the plate body caps the
 * whole card, this cap keeps ONE edit from eating that budget). */
function DiffPre({ text, tone }: { text: string; tone: 'removed' | 'added' }) {
  return (
    <pre className={`text-xs font-mono whitespace-pre-wrap break-words m-0 max-h-40 overflow-y-auto ${tone === 'removed' ? 'text-red' : 'text-green'}`}>
      {text}
    </pre>
  );
}

type VerdictAction = 'allow_once' | 'allow_session' | 'reject';

const RAW_PRE_CLASS = 'text-xs font-mono whitespace-pre-wrap break-words m-0 max-h-40 overflow-y-auto';

/** A plain object entry read as a string ('' when not a string) — the args are
 * the model's own JSON, never trusted past rendering. */
function strArg(rec: Record<string, unknown>, key: string): string {
  const v = rec[key];
  return typeof v === 'string' ? v : '';
}

/** Object items of an array arg (`edits[]`, `verdicts[]`); a non-object item
 * (bad model JSON) is dropped rather than crashing the card. */
function objectItems(value: unknown): Record<string, unknown>[] {
  if (!Array.isArray(value)) return [];
  return value.filter((e): e is Record<string, unknown> => typeof e === 'object' && e !== null);
}

/** connect_page_data: which page, which addresses with which key, and who will see it. */
function ConnectPageDataArgs({ args }: { args: Record<string, unknown> }) {
  const { t } = useTranslation();
  const documentId = strArg(args, 'document_id');
  const title = useAppStore(s => s.documents.find(d => d.document_id === documentId)?.title);
  const sources = objectItems(args.sources);
  return (
    <div className="space-y-2">
      <div className="text-ui-sm text-text">
        {t('verdictPageDataPage')}: {title || <span className="font-mono break-all">{documentId}</span>}
      </div>
      {sources.length > 0 ? sources.map((source, i) => (
        <div key={i} className="text-ui-sm text-text-dim">
          <div className="font-mono break-all text-text">{strArg(source, 'address')}</div>
          {t('verdictPageDataKey')}: <span className="font-mono break-all">{strArg(source, 'secret')}</span>
        </div>
      )) : <pre className={RAW_PRE_CLASS}>{JSON.stringify(args.sources, null, 2)}</pre>}
      <div className="flex items-start gap-1.5 text-ui-sm text-text">
        <AlertTriangle size={13} className="mt-px shrink-0" />
        <span>{t('verdictPageDataAudience')}</span>
      </div>
    </div>
  );
}

/** The held call's proposed change, mapped per tool: the two pointwise edit
 * tools show removed/added pairs (edit_table_cell labelled by its cell), the
 * two memory-capture tools show their prose (facts to save, the anchor
 * target), connect_page_data shows what it opens and to whom, any other tool shows pretty-printed JSON, unparsable args show
 * the raw string. Preview only — the verdict buttons stay the decision. */
function VerdictArgs({ toolName, argsRaw }: { toolName: string; argsRaw: string }) {
  const { t } = useTranslation();
  let parsed: Record<string, unknown> | null = null;
  try {
    const v: unknown = JSON.parse(argsRaw);
    if (typeof v === 'object' && v !== null && !Array.isArray(v)) parsed = v as Record<string, unknown>;
  } catch { /* unparsable → raw string below */ }
  if (parsed === null) {
    return <pre className={RAW_PRE_CLASS}>{argsRaw}</pre>;
  }
  if (toolName === 'edit_document') {
    const edits = objectItems(parsed.edits);
    if (edits.length > 0) {
      return (
        <div className="space-y-2">
          {edits.map((e, i) => (
            <div key={i} className="space-y-1">
              <DiffPre text={strArg(e, 'old_string')} tone="removed" />
              <DiffPre text={strArg(e, 'new_string')} tone="added" />
            </div>
          ))}
        </div>
      );
    }
  }
  if (toolName === 'edit_table_cell') {
    const edits = objectItems(parsed.edits);
    if (edits.length > 0) {
      return (
        <div className="space-y-2">
          {edits.map((e, i) => (
            <div key={i} className="space-y-1">
              <div className="text-ui-sm text-text-dim">{strArg(e, 'column')} · {String(e.row ?? '')}</div>
              <DiffPre text={strArg(e, 'old_value')} tone="removed" />
              <DiffPre text={strArg(e, 'new_value')} tone="added" />
            </div>
          ))}
        </div>
      );
    }
  }
  if (toolName === 'save_chat_facts') {
    // One batch, one card: each verdict is one fact the agent proposes —
    // title + body as prose (the moderation the reject-with-text performs),
    // never the raw JSON envelope. `merge`/`supersede` act on a STORED fact,
    // so their line says so (a `new` needs no label; a `skip` shows its
    // reason as the body, the only content it carries).
    const verdicts = objectItems(parsed.verdicts);
    if (verdicts.length > 0) {
      return (
        <div className="space-y-2">
          {verdicts.map((v, i) => {
            const action = strArg(v, 'action');
            const body = strArg(v, 'text') || strArg(v, 'reason');
            return (
              <div key={i} className="space-y-1">
                {strArg(v, 'title') !== '' && (
                  <div className="text-ui-sm font-medium text-text">{strArg(v, 'title')}</div>
                )}
                {body !== '' && (
                  <div className="text-ui-sm text-text-dim whitespace-pre-wrap break-words max-h-40 overflow-y-auto">
                    {body}
                  </div>
                )}
                {action === 'merge' && <div className="text-xs text-text-dim">{t('verdictFactMerge')}</div>}
                {action === 'supersede' && <div className="text-xs text-text-dim">{t('verdictFactSupersede')}</div>}
              </div>
            );
          })}
        </div>
      );
    }
  }
  if (toolName === 'set_fact_anchor') {
    const docs = Array.isArray(parsed.document_ids)
      ? parsed.document_ids.filter((d): d is string => typeof d === 'string')
      : [];
    return (
      <div className="space-y-1">
        <div className="text-ui-sm text-text-dim">
          {t('verdictAnchorFact')}: <span className="font-mono break-all">{strArg(parsed, 'fact_id')}</span>
        </div>
        {docs.length > 0 ? (
          <div className="text-ui-sm text-text-dim">
            {t('verdictAnchorDocs')}: <span className="font-mono break-all">{docs.join(', ')}</span>
          </div>
        ) : (
          <div className="text-ui-sm text-text-dim">{t('verdictAnchorClear')}</div>
        )}
      </div>
    );
  }
  if (toolName === 'connect_page_data') return <ConnectPageDataArgs args={parsed} />;
  return <pre className={RAW_PRE_CLASS}>{JSON.stringify(parsed, null, 2)}</pre>;
}

export function VerdictCard({ pending, argsRaw }: { pending: PendingVerdict; argsRaw?: string }) {
  const { t } = useTranslation();
  const decideVerdict = useChatStore(s => s.decideVerdict);
  // The ACTIVE chat's parent, for the no-parent warning on save_chat_facts:
  // the facts follow that parent in a document narrow, so a chat without one
  // parks them project-wide only (the plan's accepted-risk warning line).
  const activeParentDocId = useChatStore(s => {
    const active = s.activeSessionId;
    const row = active ? s.sessions.find(x => x.session_id === active) : undefined;
    return row?.document_id ?? null;
  });
  const [busy, setBusy] = useState<string | null>(null);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState('');
  // INVARIANT: once the verdict is delivered the card never offers its buttons
  // again — it folds to a status line until the call's tool result replaces it.
  // Why: the tool and the model's next step can take a while after the POST
  // returns; re-armed buttons on a still-standing card read as a hung card or
  // as the agent asking again, and a second click is a second verdict.
  const [decided, setDecided] = useState<{ action: VerdictAction; outcome: Exclude<VerdictOutcome, 'failed'> } | null>(null);

  const decide = async (action: VerdictAction) => {
    setBusy(action);
    let outcome: VerdictOutcome = 'failed';
    try {
      outcome = await decideVerdict(
        pending.call_id,
        action,
        pending.tool_name,
        action === 'reject' ? reason : undefined,
      );
    } finally {
      if (outcome === 'failed') setBusy(null);
      else setDecided({ action, outcome });
    }
  };

  if (decided) {
    const continuing = decided.outcome === 'sent';
    const label = continuing
      ? t(decided.action === 'reject' ? 'verdictRejectedContinuing' : 'verdictApprovedContinuing')
      : t('verdictBody');
    // WHY key: without it React reuses the ask plate's instance and keeps its
    // expanded state — the answered card would stay open.
    return (
      <ToolPlate
        key="decided"
        icon={<ShieldAlert size={13} />}
        title={pending.tool_name}
        footer={
          <div className={`text-ui-sm text-text-dim ${continuing ? 'animate-pulse' : ''}`}>{label}</div>
        }
      >
        {argsRaw ? <VerdictArgs toolName={pending.tool_name} argsRaw={argsRaw} /> : null}
      </ToolPlate>
    );
  }

  return (
    <ToolPlate
      icon={<ShieldAlert size={13} />}
      title={pending.tool_name}
      defaultExpanded
      footer={
        <div className="flex items-center justify-end gap-1 text-ui-base">
          {rejecting ? (
            <>
              <FieldInput
                value={reason}
                onChange={e => setReason(e.target.value)}
                placeholder={t('verdictReasonPlaceholder')}
                className="min-w-0 flex-1"
              />
              <Button
                variant="danger"
                onClick={() => void decide('reject')}
                disabled={busy !== null}
              >
                {t('verdictReject')}
              </Button>
              <Button variant="ghost" onClick={() => setRejecting(false)} disabled={busy !== null}>
                {t('verdictCancel')}
              </Button>
            </>
          ) : (
            <>
              <Button
                variant="primary"
                onClick={() => void decide('allow_once')}
                disabled={busy !== null}
              >
                {t('verdictAllowOnce')}
              </Button>
              {/* WHY: display only — the driver refuses the session grant on a
                  per-call ask (403) whatever the card offers. */}
              {!pending.per_call && (
                <Button
                  variant="ghost"
                  onClick={() => void decide('allow_session')}
                  disabled={busy !== null}
                >
                  {t('verdictAllowSession')}
                </Button>
              )}
              <Button
                variant="danger"
                onClick={() => setRejecting(true)}
                disabled={busy !== null}
              >
                {t('verdictReject')}
              </Button>
            </>
          )}
        </div>
      }
    >
      <div className="space-y-2">
        {argsRaw ? <VerdictArgs toolName={pending.tool_name} argsRaw={argsRaw} /> : null}
        {pending.tool_name === 'save_chat_facts' && activeParentDocId === null && (
          <div className="flex items-start gap-1.5 text-xs text-yellow-500">
            <AlertTriangle size={13} className="mt-px shrink-0" />
            <span>{t('verdictSaveNoParent')}</span>
          </div>
        )}
        <div className="text-ui-sm text-text-dim">{t('verdictBody')}</div>
      </div>
    </ToolPlate>
  );
}
