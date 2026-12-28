/**
 * The assembled turn's renderer — Lore's components over the dsh nodes' data.
 *
 * // SYSTEM: dsh-conversation. The ONE rule: these components READ node data
 * //   and never recompute it — no second fold, no re-derived chip. Each
 * //   `ChatNodeDataMap` kind maps to the Lore component that draws it;
 * //   `user`/`steering`/`context` draw nothing here (Lore's own message rows
 * //   render them), `turn-tail` draws nothing (Lore's action row stays
 * //   row-driven), `turn-process` draws nothing (Lore has no whole-turn
 * //   fold), and ANY other unrendered kind — including `unknown` —
 * //   degrades to the neutral fallback chip. A renderer for a kind is an
 * //   improvement, never the condition for being visible.
 */

import { Fragment, useState } from 'react';
import { AlertTriangle, ArrowUpRight, Brain, FileText, ShieldAlert } from 'lucide-react';
import { ToolPlate } from '../../ToolPlate';
import { ToolPresentation, asLorePresentation } from '../../ToolPresentation';
import { MarkdownContent } from '../../MarkdownContent';
import { hardLineBreaks } from '../../hard-line-breaks';
import { VerdictCard } from '../../VerdictCard';
import { HaltCard } from './halt-card';
import { AgentStepIcon, genPhaseLabel } from './agent-steps';
import { ImageThumb, ImageLightbox, generatedImageUrl } from './image-lightbox';
import { referenceThumbUrl } from '../../../../utils/reference-url';
import { ViewChatImagePlate } from './view-chat-image';
import { useTranslation } from '../../../../i18n';
import { IconButton } from '../../../ui';
import { apiClient } from '../../../../api/client';
import { useAppStore } from '../../../../store/app-store';
import { useChatStore } from '../../../../store/chat-store';
import { catalogChildFor, type SubagentCatalogEntry } from '../../../../store/chat-store/conversation-feed';
import { useUIStore } from '../../../../store/ui-store';
import { useDeletedRefIds } from '../../../../store/deleted-ref-ids';
import type { HaltReason } from '../../../../types';
import type { ProcessGroupInfo } from '../../../../dsh/lore-conversation.js';
import { isSubagentDelegationTool } from '../../../../dsh/lore-conversation.js';

/** One published node, plain-data (the chat store's `conversation` entry). */
export interface TurnNodeLike {
  key: string;
  kind: string;
  anchorSeq: number;
  data: unknown;
  /** dsh's process group holding the node (see ConversationVM). */
  groupKey?: string;
  group?: ProcessGroupInfo;
  /** dsh draws this step's reply as its own row (see ConversationVM). */
  response?: true;
}

interface AssistantBlockLike {
  kind: string;
  text?: string;
}

/** Read the text out of a settled tool result's content blocks (dsh core
 * ContentBlock[] — only the text blocks carry prose; others are dropped). */
function resultText(content: unknown): string {
  if (!Array.isArray(content)) return '';
  const parts: string[] = [];
  for (const block of content) {
    if (typeof block === 'object' && block !== null
      && (block as Record<string, unknown>).type === 'text') {
      parts.push(String((block as Record<string, unknown>).text ?? ''));
    }
  }
  return parts.join('\n');
}

/** The child a settled delegation call started: its result's presentation
 * meta (`{kind: 'activation', name}` — tool-subagent's presentationMeta, the
 * tool/result's `meta`) names the child, and the session's catalog facts
 * resolve that name AT THE RESULT'S SEQ (catalogChildFor — a name can name two
 * children in a branch). null when no fact names it (the fact missing, an
 * external child with no local log) — the plate then renders without the
 * action. */
function catalogedChild(block: Record<string, unknown>, catalog: readonly SubagentCatalogEntry[]): { childId: string; name: string } | null {
  const meta = block.meta as { name?: unknown } | null | undefined;
  const name = typeof meta?.name === 'string' ? meta.name : '';
  const seq = typeof block.seq === 'number' ? block.seq : Number.NaN;
  const childId = name ? catalogChildFor(catalog, name, seq) : undefined;
  return childId !== undefined ? { childId, name } : null;
}

/** The one tool chip: a running call renders as the running plate, a settled
 * one as the call's name + args gist with the result's text inside. A
 * delegation call shows the prompt sent to the subagent instead. A settled
 * delegation call whose child the catalog holds gets an "open run" action in
 * the plate's footer (`onOpenRun`; absent — a child run's own view — the
 * plate stays as it is). */
function ToolCallNode({ data, isStreaming, selfOpening, onOpenRun }: {
  data: unknown; isStreaming: boolean; selfOpening: boolean;
  onOpenRun?: (childId: string, name: string) => void;
}) {
  const { t } = useTranslation();
  const catalog = useChatStore(s => s.subagentCatalog);
  const root = (typeof data === 'object' && data !== null ? data : {}) as Record<string, unknown>;
  const block = root.root as Record<string, unknown> | undefined;
  if (!block) return null;
  const settled = block.kind === 'tool-result';
  const name = settled
    ? String((block.call as Record<string, unknown> | null)?.name ?? block.callId ?? 'tool')
    : String(block.name ?? 'tool');
  const child = settled && isSubagentDelegationTool(name) ? catalogedChild(block, catalog) : null;
  let gist = '';
  let delegatedPrompt = '';
  const argsRaw = settled
    ? String((block.call as Record<string, unknown> | null)?.argsRaw ?? '')
    : String(block.argsRaw ?? '');
  try {
    const parsed: unknown = JSON.parse(argsRaw);
    if (typeof parsed === 'object' && parsed !== null) {
      gist = Object.entries(parsed as Record<string, unknown>)
        .map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`)
        .join(', ');
      const prompt = (parsed as Record<string, unknown>).prompt;
      if (isSubagentDelegationTool(name) && typeof prompt === 'string') delegatedPrompt = prompt;
    }
  } catch { gist = argsRaw; }
  const isError = settled && block.isError === true;
  const body = settled ? resultText(block.content) : '';
  // The ONE tool whose text block is a JSON contract, not prose: the meta the
  // plugin's render published — it draws its own image plate.
  if (settled && name === 'view_chat_image') return <ViewChatImagePlate text={body} isError={isError} defaultExpanded={selfOpening} />;
  // WHY: the chip reads the tool's OWN presentation (its handler's card in
  // tool/result.meta), branching on the meta's shape, never on the tool name;
  // the raw result stays reachable inside it.
  const presentation = settled && !isError ? asLorePresentation(block.meta) : null;
  if (presentation) gist = presentation.summary;
  return (
    <ToolPlate
      icon={<AgentStepIcon outcome={isError ? 'failed' : undefined} />}
      title={gist
        ? <span className="flex items-center gap-1 min-w-0 w-full">
            <span className="shrink-0">{name}</span>
            <span className="opacity-50 shrink-0">·</span>
            <span className="truncate min-w-0 flex-1 opacity-70">{gist}</span>
          </span>
        : <span>{name}</span>}
      tone={isError ? 'failed' : undefined}
      ariaLabel={isError ? `${t('agentStepFailed')}: ${name}` : undefined}
      defaultExpanded={selfOpening || (isStreaming && !settled)}
      autoCollapse={settled && !selfOpening}
      isStreaming={isStreaming && !settled}
      headerAction={child && onOpenRun ? (
        // WHY in the header row: visible under a collapsed chip, without a
        // footer row of its own under every delegation plate.
        // WHY filled accent at the default 30px: the chat bar's primary
        // action ("New chat") look — both draw ui/fills accentFill.
        <IconButton filled color="accent" title={t('childRunOpen')} aria-label={t('childRunOpen')} onClick={() => onOpenRun(child.childId, child.name)}>
          <ArrowUpRight size={14} />
        </IconButton>
      ) : undefined}
    >
      {/* WHY no receipt under the prompt: the result only says the subagent
          started, and its run opens from the header. A refused delegation has
          no run, so its error stays. */}
      {delegatedPrompt && <MarkdownContent content={hardLineBreaks(delegatedPrompt)} />}
      {delegatedPrompt && !isError ? null : presentation
        ? <ToolPresentation presentation={presentation} raw={body} />
        : body
        ? <pre className="text-xs font-mono whitespace-pre-wrap break-words m-0">{body}</pre>
        // "No change" claims a RESULT that is empty — true only for a settled
        // call. An unsettled call has no result yet (e.g. parked on a verdict),
        // so its body renders empty instead of a false "No change".
        : settled
          ? <div className="text-ui-sm text-text-dim">{t('agentStepNoop')}</div>
          : null}
    </ToolPlate>
  );
}

/** One assistant step: the text and reasoning blocks IN ORDER — the thinking
 * renders WHERE it happened. Tool-call
 * blocks draw nothing (the tool-call node is the chip). `only` draws one
 * part: dsh's process group holds a step's reasoning while its reply stays
 * outside the group. */
function AssistantStepNode({ data, isStreaming, only }: {
  data: unknown; isStreaming: boolean; only?: 'reasoning' | 'text';
}) {
  const { t } = useTranslation();
  const d = (typeof data === 'object' && data !== null ? data : {}) as Record<string, unknown>;
  const blocks = Array.isArray(d.blocks) ? d.blocks as AssistantBlockLike[] : [];
  const hasText = blocks.some(b => b.kind === 'text' && (b.text ?? '').trim() !== '');
  return (
    <>
      {blocks.map((b, i) => {
        if (b.kind === 'text' && only !== 'reasoning' && (b.text ?? '').trim() !== '') {
          return <MarkdownContent key={i} content={b.text!} streaming={isStreaming} />;
        }
        if (b.kind === 'reasoning' && only !== 'text' && (b.text ?? '').trim() !== '') {
          return (
            <ToolPlate
              key={i}
              icon={<Brain size={13} />}
              title={t('reasoningLabel')}
              defaultExpanded={isStreaming && !hasText}
              autoCollapse
              collapseWhen={hasText}
              isStreaming={isStreaming}
            >
              <MarkdownContent content={b.text!} streaming={isStreaming} />
            </ToolPlate>
          );
        }
        return null;
      })}
    </>
  );
}

/** The verdict ask card. The card STAYS once asked — until its call settles
 * it renders the decision card; once decided (the node's own `decided`, set by
 * the call's tool-result — a bare tool-call is not a decision) it renders as
 * a settled record under the call's row. */
function VerdictAskNode({ data }: { data: unknown }) {
  const { t } = useTranslation();
  const d = (typeof data === 'object' && data !== null ? data : {}) as Record<string, unknown>;
  const callId = String(d.callId ?? '');
  const toolName = String(d.toolName ?? '');
  if (d.decided === true) {
    // DECIDED on purpose renders the bare body: once decided, the call's own
    // chip carries the result — no args preview next to a settled record.
    return (
      <ToolPlate icon={<ShieldAlert size={13} />} title={toolName}>
        <div className="text-ui-sm text-text-dim">{t('verdictBody')}</div>
      </ToolPlate>
    );
  }
  return <VerdictCard pending={{ call_id: callId, tool_name: toolName, per_call: d.perCall === true }} argsRaw={typeof d.argsRaw === 'string' && d.argsRaw !== '' ? d.argsRaw : undefined} />;
}

/** The halt card: what stopped the turn and how far it got. The sentence is
 * the row's `content`, never the card's. */
function HaltNode({ data, nodes, self, onContinue }: {
  data: unknown; nodes: TurnNodeLike[]; self: TurnNodeLike; onContinue?: () => void;
}) {
  const d = (typeof data === 'object' && data !== null ? data : {}) as Record<string, unknown>;
  const toolCallCount = nodes.filter(n => n.kind === 'tool-call' && n.anchorSeq < self.anchorSeq).length;
  return (
    <HaltCard
      // Same cast the row's no-frames branch makes: the reason is the
      // producer's string, wider than the card's declared union — an unknown
      // reason renders degraded-but-visible (never silent).
      reason={String(d.reason ?? 'unknown') as HaltReason}
      steps={typeof d.steps === 'number' ? d.steps : undefined}
      limit={typeof d.limit === 'number' ? d.limit : undefined}
      toolCallCount={toolCallCount}
      onContinue={String(d.reason) !== 'disconnected' ? onContinue : undefined}
    />
  );
}

/** The detached image run: a RUNNING phase renders the live progress chip; a
 * settled run renders TWO chips — the refined prompt plate and the images
 * plate; a single flat block would lose the prompt chip. The payload is the
 * same node data on BOTH paths (the live frames and the reload mint derive
 * from the backend's gen_steps dicts).
 *
 * Deleting an image deletes its image reference; references are the truth,
 * so the plate hides the ids in the page-wide deleted set (useDeletedRefIds:
 * own optimistic deletes + every reference delete event, from any surface or
 * tab). The reload path re-derives liveness server-side (`deletedByUser`). */
function ImageGenNode({ data, selfOpening }: { data: unknown; selfOpening: boolean }) {
  const { t } = useTranslation();
  const d = (typeof data === 'object' && data !== null ? data : {}) as Record<string, unknown>;
  const [openIndex, setOpenIndex] = useState<number | null>(null);
  // Hooks before the running/failed early returns (rules of hooks).
  const removed = useDeletedRefIds(s => s.ids);
  const accessLevel = useAppStore(s => s.accessLevel);
  const isPublicShare = useUIStore(s => s.isPublicShare);
  // The same gate as the References panel — the server stays the real gate.
  const canDelete = !isPublicShare && accessLevel === 'full';

  if (d.status === 'running') {
    // The live phase chip (the run rides the chat channel), rendered from
    // the node's own data. Shown while the run streams; the
    // settled frame folds this node into its settled look.
    const phase = typeof d.phase === 'string' ? d.phase : '';
    return (
      // WHY: same geometry and type as a ToolPlate header row — the running chip
      // differs from its siblings by color only.
      <div className="flex items-center gap-1 min-w-0 py-1 my-1 font-medium text-text-dim">
        <span className="animate-pulse"><AgentStepIcon /></span>
        <span>{t('generatingImage')}</span>
        {phase && <span className="opacity-60">— {genPhaseLabel(phase, t)}</span>}
      </div>
    );
  }
  if (d.status === 'failed') {
    // Same plate + tone as every other failed step — a failure is a chip, not
    // a stray red line. INVARIANT: the failed plate opens expanded.
    // Why: the cause lives in the body, and a collapsed chip would hide it —
    // the no-silent-degradation rule (a failure must state itself, unclicked).
    return (
      <ToolPlate
        icon={<AgentStepIcon outcome="failed" />}
        title={t('generatedImage')}
        tone="failed"
        defaultExpanded
        ariaLabel={`${t('agentStepFailed')}: ${t('generatedImage')}`}
      >
        <div className="text-ui-sm text-text-dim">
          {t('imageGenerationFailed', { error: String(d.error ?? '') })}
        </div>
      </ToolPlate>
    );
  }
  const allIds = Array.isArray(d.imageRefIds) ? d.imageRefIds.map(r => String(r)) : [];
  const ids = allIds.filter(id => !removed.has(id));
  // The server-side all-deleted note (reload mint) OR this client's own
  // deletes having emptied a run that HAD images — never the "nothing done"
  // text, which states a run that produced nothing.
  const allDeleted = d.deletedByUser === true || (allIds.length > 0 && ids.length === 0);
  const remove = (id: string) => {
    if (!canDelete) return;
    // Optimistic: drop at once; on failure the thumb comes back and the error
    // states itself (no-silent-degradation).
    const deleted = useDeletedRefIds.getState();
    deleted.add([id]);
    // Deleting the last shown image closes the lightbox for good — a failed
    // delete brings the thumb back, never a lightbox nobody reopened.
    if (ids.length === 1 && ids[0] === id) setOpenIndex(null);
    apiClient.delete(`/references/${id}`).catch(() => {
      deleted.remove(id);
      useAppStore.getState().showToast(t('imageDeleteFailed'), 'error');
    });
  };
  const refine = (typeof d.refine === 'object' && d.refine !== null ? d.refine : {}) as Record<string, unknown>;
  const refineOk = refine.ok === true;
  const refineFailed = refine.ok === false;
  const refineText = refineOk && typeof refine.prompt === 'string'
    ? refine.prompt
    : refineFailed ? String(refine.error ?? '') : '';
  return (
    <>
      {(refineOk || refineFailed) && (
        <ToolPlate
          icon={<AgentStepIcon outcome={refineFailed ? 'failed' : undefined} />}
          title={t('refinePrompt')}
          tone={refineFailed ? 'failed' : undefined}
          ariaLabel={refineFailed ? `${t('agentStepFailed')}: ${t('refinePrompt')}` : undefined}
        >
          {refineText
            ? <pre className="text-xs font-mono whitespace-pre-wrap break-words m-0">{refineText}</pre>
            : <div className="text-ui-sm text-text-dim">{t('agentStepNoop')}</div>}
        </ToolPlate>
      )}
      <ToolPlate
        icon={<AgentStepIcon />}
        defaultExpanded={selfOpening}
        // The harness tool chip's header shape (see ToolCallNode): the label is
        // a protected zone, the title ellipsizes. Without the truncate a long
        // image title wraps the header onto a second line.
        title={typeof d.title === 'string' && d.title
          ? <span className="flex items-center gap-1 min-w-0 w-full">
              <span className="shrink-0">{t('generatedImage')}</span>
              <span className="opacity-50 shrink-0">·</span>
              <span className="truncate min-w-0 flex-1 opacity-70">{d.title}</span>
            </span>
          : <span>{t('generatedImage')}</span>}
      >
        <div className="space-y-1">
          {allDeleted ? (
            <div className="text-ui-sm text-text-dim">{t('imagesDeletedByUser')}</div>
          ) : (
            <>
              {ids.length > 0 && (
                <div className="flex flex-wrap gap-1">
                  {ids.map((id, i) => (
                    <ImageThumb
                      key={id}
                      src={referenceThumbUrl(id)}
                      label={t('viewGeneratedImage')}
                      alt={t('generatedImage')}
                      dragRefId={id}
                      onOpen={() => setOpenIndex(i)}
                    />
                  ))}
                </div>
              )}
              {ids.length === 0 && (
                <div className="text-ui-sm text-text-dim">{t('agentStepNoop')}</div>
              )}
            </>
          )}
        </div>
      </ToolPlate>
      {openIndex !== null && ids.length > 0 && (
        <ImageLightbox
          // The download number is the image's place in the original batch, so a
          // delete never renames the survivors' files.
          srcs={ids.map(id => generatedImageUrl(id, typeof d.title === 'string' ? d.title : '', allIds.indexOf(id) + 1))}
          // Clamp to the shrunk list: after a delete the SAME index shows the
          // next image (or the previous one when the last went); an empty
          // list closes the lightbox via the condition above.
          index={Math.min(openIndex, ids.length - 1)}
          onIndexChange={setOpenIndex}
          onClose={() => setOpenIndex(null)}
          title={t('generatedImage')}
          onDelete={canDelete ? (i) => remove(ids[i]) : undefined}
        />
      )}
    </>
  );
}

/** The compaction's mint outcome card (the toast is the live twin, beside the
 * feed — a reload shows the card, never the toast). */
function CompactionMintNode({ data }: { data: unknown }) {
  const { t } = useTranslation();
  const d = (typeof data === 'object' && data !== null ? data : {}) as Record<string, unknown>;
  const failed = d.mintFailed === true;
  return (
    <ToolPlate
      icon={<AgentStepIcon outcome={failed ? 'failed' : undefined} />}
      title={failed ? t('chatCompactionArchiveFailed') : t('chatContextSummarized')}
      tone={failed ? 'failed' : undefined}
    >
      <div className="text-ui-sm text-text-dim">
        {failed ? String(d.mintReason ?? '') : ''}
      </div>
    </ToolPlate>
  );
}

/** The text a failed model attempt had already streamed, kept where it was
 * typed and labelled as cut off — the turn's error card renders below it. */
function InterruptedReplyNode({ data }: { data: unknown }) {
  const { t } = useTranslation();
  const d = (typeof data === 'object' && data !== null ? data : {}) as Record<string, unknown>;
  return (
    <>
      <MarkdownContent content={String(d.text ?? '')} streaming={false} />
      <div className="text-xs text-text-dim my-1">{t('chatReplyInterrupted')}</div>
    </>
  );
}

/** What woke the turn. Only a subagent's settlement has a line of its own; any
 * other source keeps the fallback chip. */
function TurnTriggerNode({ node }: { node: TurnNodeLike }) {
  const { t } = useTranslation();
  const source = (node.data as { source?: { kind?: unknown; stopReason?: unknown } } | null)?.source;
  if (source?.kind !== 'subagent-settled') return <FallbackNode node={node} />;
  const key = source.stopReason === 'aborted' ? 'chatSubagentStopped'
    : source.stopReason === 'error' ? 'chatSubagentFailed' : 'chatSubagentFinished';
  return <div className="text-xs text-text-dim my-1">{t(key)}</div>;
}

/** The neutral fallback chip — ANY kind without a dedicated renderer, labelled
 * by its kind. Adding a renderer for a kind is an improvement, never the
 * condition for being visible (the assembler decides visibility upstream). */
function FallbackNode({ node }: { node: TurnNodeLike }) {
  let body: string;
  try { body = JSON.stringify(node.data); } catch { body = ''; }
  return (
    <ToolPlate icon={<FileText size={13} />} title={node.kind}>
      {body
        ? <pre className="text-xs font-mono whitespace-pre-wrap break-words m-0">{body.slice(0, 2000)}</pre>
        : null}
    </ToolPlate>
  );
}

function TurnNode({ node, nodes, isStreaming, onContinue, onOpenRun, only }: {
  node: TurnNodeLike;
  nodes: TurnNodeLike[];
  isStreaming: boolean;
  onContinue?: () => void;
  onOpenRun?: (childId: string, name: string) => void;
  only?: 'reasoning' | 'text';
}) {
  const { t } = useTranslation();
  switch (node.kind) {
    case 'assistant-step': return <AssistantStepNode data={node.data} isStreaming={isStreaming} only={only} />;
    case 'tool-call': return <ToolCallNode data={node.data} isStreaming={isStreaming} selfOpening={chipOpensItself(node)} onOpenRun={onOpenRun} />;
    case 'verdict-ask': return <VerdictAskNode data={node.data} />;
    case 'halt': return <HaltNode data={node.data} nodes={nodes} self={node} onContinue={onContinue} />;
    case 'image-gen': return <ImageGenNode data={node.data} selfOpening={opensItself(node)} />;
    case 'compaction-mint': return <CompactionMintNode data={node.data} />;
    case 'interrupted-reply': return <InterruptedReplyNode data={node.data} />;
    case 'turn-trigger': return <TurnTriggerNode node={node} />;
    case 'turn-error': {
      const d = (typeof node.data === 'object' && node.data !== null ? node.data : {}) as Record<string, unknown>;
      // WHY: dsh blanks an AUTH failure's message deliberately (a provider auth
      // error can echo credentials); Lore maps the stable CODE to the actionable
      // sentence here — never the message text (dsh's own routing rule).
      const raw = typeof d.message === 'string' ? d.message.trim() : '';
      const isAuth = d.code === 'AUTH';
      const text = isAuth ? t('chatTurnErrorAuth') : (raw || t('chatHaltReasonError'));
      return (
        <div className="flex items-start gap-2 my-1 text-sm text-red-500">
          <AlertTriangle size={15} className="mt-0.5 shrink-0" />
          <div className="min-w-0">
            <div>{text}</div>
            {d.code ? <div className="text-xs opacity-70">{String(d.code)}</div> : null}
          </div>
        </div>
      );
    }
    case 'turn-max-tokens': return (
      <div className="flex items-center gap-1 text-xs text-text-dim my-1">
        <AgentStepIcon outcome="failed" />
        <span>{t('chatHaltReasonOutputTokenLimit')}</span>
      </div>
    );
    // Lore's own rows render the message kinds; the action row stays row-driven.
    case 'user': case 'steering': case 'context': case 'turn-tail':
      return null;
    // WHY: dsh's whole-turn fold control (counts for a "worked for…" header);
    // Lore does not fold whole turns, so the control has nothing to draw.
    case 'turn-process':
      return null;
    default: return <FallbackNode node={node} />;
  }
}

/** dsh's process-group title: the live activity while the group runs, the
 * top three finished categories once it closes (no counts). */
function groupTitle(info: ProcessGroupInfo, t: ReturnType<typeof useTranslation>['t']): string {
  const { summary } = info;
  if (!info.closed) {
    return summary.running ? t(`processGroupRunning_${summary.running}`) : t('processGroupAnalyzing');
  }
  const labels = summary.counts.slice(0, 3).map(c => t(`processGroupDone_${c.kind}`));
  if (labels.length === 0) return t('processGroupAnalyzed');
  if (labels.length === 1) return labels[0];
  if (labels.length === 2) return t('processGroupAnd', { first: labels[0], second: labels[1] });
  const list = labels.join(', ');
  return summary.counts.length > 3 ? t('processGroupEtc', { title: list }) : list;
}

function isFailedToolCall(node: TurnNodeLike): boolean {
  if (node.kind !== 'tool-call') return false;
  const d = (typeof node.data === 'object' && node.data !== null ? node.data : {}) as Record<string, unknown>;
  const root = d.root as Record<string, unknown> | undefined;
  return root?.kind === 'tool-result' && root.isError === true;
}

/** Chips that open THEMSELVES and hold their process group open: their
 * result is an image the person came to see, so a folded chip or group would
 * hide the answer. The ONE source of both: TurnNode hands `opensItself` to the
 * chip's plate, ProcessGroupNode reads it over its members. */
const SELF_OPENING_TOOLS = new Set(['generate_image', 'view_chat_image']);
/** Of those, the chips that hold their GROUP open but stay folded themselves:
 * generate_image's own body is the launch JSON — its images land in the
 * separate image-gen chip, which opens instead. */
const GROUP_ONLY_TOOLS = new Set(['generate_image']);

function chipOpensItself(node: TurnNodeLike): boolean {
  return opensItself(node) && !GROUP_ONLY_TOOLS.has(toolCallName(node));
}

export function toolCallName(node: TurnNodeLike): string {
  const d = (typeof node.data === 'object' && node.data !== null ? node.data : {}) as Record<string, unknown>;
  // A settled call carries its name on `call`, a pending one on the block.
  const block = d.root as Record<string, unknown> | undefined;
  const call = block?.call as Record<string, unknown> | null | undefined;
  return String(call?.name ?? block?.name ?? '');
}

function opensItself(node: TurnNodeLike): boolean {
  if (node.kind === 'image-gen') return true;
  if (node.kind !== 'tool-call') return false;
  return SELF_OPENING_TOOLS.has(toolCallName(node));
}

/** One dsh process group as one collapsible plate over its member chips. */
function ProcessGroupNode({ info, members, nodes, isStreaming, onContinue, onOpenRun, afterText }: {
  info: ProcessGroupInfo;
  afterText: boolean;
  members: TurnNodeLike[];
  nodes: TurnNodeLike[];
  isStreaming: boolean;
  onContinue?: () => void;
  onOpenRun?: (childId: string, name: string) => void;
}) {
  const { t } = useTranslation();
  // A failure inside a collapsed group must still show on its header — the
  // no-silent-degradation rule.
  const failed = members.some(isFailedToolCall);
  // WHY: a self-opening chip (an image run — generating, done or failed — or a
  // viewed chat image) keeps its group open, and a folded group would hide it.
  // An image run is detached and its card lands after the turn closed the
  // group, so the launching call already holds the group open (no
  // fold-then-reopen blink).
  const holdsOpen = members.some(opensItself);
  return (
    // WHY: a group between paragraphs of the answer gets a 24px gap above
    // (my-1's 4px + pt-5) so it does not run into the text; a group opening
    // the answer keeps the plain chip spacing.
    <div className={afterText ? 'pt-5' : undefined}>
      <ToolPlate
        icon={<AgentStepIcon outcome={failed ? 'failed' : undefined} />}
        title={groupTitle(info, t)}
        tone={failed ? 'failed' : undefined}
        bare
        defaultExpanded={isStreaming && !info.closed}
        autoCollapse
        collapseWhen={info.closed}
        expandWhen={holdsOpen}
        isStreaming={isStreaming}
      >
        {members.map(node => (
          <div key={node.key} className="my-0.5">
            <TurnNode node={node} nodes={nodes} isStreaming={isStreaming} onContinue={onContinue} onOpenRun={onOpenRun} only="reasoning" />
          </div>
        ))}
      </ToolPlate>
    </div>
  );
}

/** Fewer folded members render flat (operator ruling: fold from 2 chips —
 * at most one process chip ever stands unfolded in a run). */
const MIN_GROUP_MEMBERS = 2;

function staysOutOfGroup(node: TurnNodeLike): boolean {
  if (node.kind === 'halt' || node.kind === 'interrupted-reply') return true;
  if (node.kind !== 'verdict-ask') return false;
  const d = (typeof node.data === 'object' && node.data !== null ? node.data : {}) as Record<string, unknown>;
  return d.decided !== true;
}

/** ONE turn's assembled nodes, in the assembler's order. dsh's process groups
 * (read off each node, never recomputed) fold into one plate, drawn where the
 * group's first member stands; a member assistant step contributes its
 * reasoning to the plate and draws its reply at its own place, after it. */
export function TurnNodes({ nodes, isStreaming, onContinue, onOpenRun }: {
  nodes: TurnNodeLike[];
  isStreaming: boolean;
  onContinue?: () => void;
  /** Opens a settled `subagent` plate's child run (the parent chat passes it;
   * absent in a child run's own view — a grandchild is not openable). */
  onOpenRun?: (childId: string, name: string) => void;
}) {
  // INVARIANT: a pending verdict ask, a halt card and an error-cut reply never
  // fold into a group — they render at their own place, the group folds around them.
  // Why: a pending decision or a halt must be seen (and answered) without
  // opening anything, and a cut-off reply is the answer's text, not process;
  // a settled verdict is a plain record and folds.
  const outside = new Set(nodes.filter(staysOutOfGroup).map(n => n.key));
  const members = new Map<string, TurnNodeLike[]>();
  for (const node of nodes) {
    if (node.groupKey === undefined || outside.has(node.key)) continue;
    const list = members.get(node.groupKey);
    if (list) list.push(node); else members.set(node.groupKey, [node]);
  }
  const folded = (node: TurnNodeLike): TurnNodeLike[] | undefined => {
    if (node.groupKey === undefined || !node.group || outside.has(node.key)) return undefined;
    const list = members.get(node.groupKey);
    // WHY: Lore draws no context node, so an all-context group (dsh's `context`
    // category) would be an empty plate — its members render flat, i.e. nothing.
    if (!list || list.every(n => n.kind === 'context')) return undefined;
    return list.length >= MIN_GROUP_MEMBERS ? list : undefined;
  };
  const drawn = new Set<string>();
  // Whether the answer's text already stands above the node being drawn.
  let textAbove = false;
  return (
    <>
      {nodes.map(node => {
        const afterText = textAbove;
        if (node.response) textAbove = true;
        const group = folded(node);
        if (!group) {
          return (
            <div key={node.key} className="my-0.5">
              <TurnNode node={node} nodes={nodes} isStreaming={isStreaming} onContinue={onContinue} onOpenRun={onOpenRun} />
            </div>
          );
        }
        const plate = drawn.has(node.groupKey!) ? null : (
          <ProcessGroupNode
            key={node.groupKey}
            info={node.group!}
            members={group}
            afterText={afterText}
            nodes={nodes}
            isStreaming={isStreaming}
            onContinue={onContinue}
            onOpenRun={onOpenRun}
          />
        );
        drawn.add(node.groupKey!);
        // The reply of a member step renders outside the group, after it.
        const reply = node.response && (
          <div key={node.key} className="my-0.5">
            <TurnNode node={node} nodes={nodes} isStreaming={isStreaming} onContinue={onContinue} only="text" />
          </div>
        );
        return plate || reply ? <Fragment key={`${node.key}:g`}>{plate}{reply}</Fragment> : null;
      })}
    </>
  );
}
