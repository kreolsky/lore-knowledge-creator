/** The open turn's status line at the bottom of the chat: running mark, what the agent is doing (turnPhase), and how long this phase has lasted.
 * Chat-store slices: streaming, dshRunning, conversation, turnStartSeq, subagentCatalog — read through one value-stable phase key. */

import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import { useChatStore } from '../../store/chat-store';
import { useTranslation } from '../../i18n';
import { RunningMark } from './shared/RunningMark';
import { turnPhase, turnPhaseKey, type TurnPhase } from './turn-phase';

const TIMER_FROM_S = 3;

function formatElapsed(s: number): string {
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/** Seconds since `key` last changed; ticks once a second while mounted. */
function usePhaseSeconds(key: string): number {
  const startRef = useRef({ key, at: Date.now() });
  if (startRef.current.key !== key) startRef.current = { key, at: Date.now() };
  const [, tick] = useState(0);
  useEffect(() => {
    const id = setInterval(() => tick(n => n + 1), 1000);
    return () => clearInterval(id);
  }, []);
  return Math.floor((Date.now() - startRef.current.at) / 1000);
}

// INVARIANT: while a turn streams, this line says the model is working (turnPhase is non-null whenever `streaming` is).
// Why: the relay hides dsh's lifecycle and bookkeeping kinds, so the gap
// between a settled tool and the next output carries no frame at all, and
// without this the bubble reads as a finished answer mid-turn.
export function TurnStatusLine({ onOpenRun }: { onOpenRun: (childId: string, name: string) => void }) {
  // WHY a string key: `conversation` republishes per animation frame while
  // streaming; the key is equal by value, so the line re-renders only when
  // the phase itself changes (plus its own 1s tick).
  const key = useChatStore(s => turnPhaseKey(turnPhase(s)));
  if (!key) return null;
  return <TurnStatusLineBody phaseKey={key} onOpenRun={onOpenRun} />;
}

function TurnStatusLineBody({ phaseKey, onOpenRun }: { phaseKey: string; onOpenRun: (childId: string, name: string) => void }) {
  const { t } = useTranslation();
  const phase = useMemo(() => JSON.parse(phaseKey) as TurnPhase, [phaseKey]);
  const seconds = usePhaseSeconds(phaseKey);
  return (
    <div className="flex items-center gap-2 py-2 text-xs text-text-dim" role="status">
      <RunningMark />
      <span className="min-w-0 truncate">
        {phase.kind === 'subagents' ? (
          <>
            <span className="turn-status-shimmer">{t('turnPhaseSubagents')}</span>{' '}
            {phase.children.map((c, i) => (
              <Fragment key={c.childId}>
                {i > 0 && ', '}
                {/* WHY a bare button, not ui/Button: the name reads as a word of
                    the sentence — same size, weight and colour as the label —
                    and every Button size carries its own font and padding. */}
                {/* eslint-disable-next-line react/forbid-elements */}
                <button
                  type="button"
                  className="bg-transparent border-none p-0 cursor-pointer font-inherit text-text-dim hover:text-accent-text hover:underline"
                  onClick={() => onOpenRun(c.childId, c.name)}
                >
                  {c.name}
                </button>
              </Fragment>
            ))}
          </>
        ) : (
          <span className="turn-status-shimmer">{phaseLabel(phase, t)}</span>
        )}
      </span>
      {seconds >= TIMER_FROM_S && <span className="shrink-0 tabular-nums text-text-muted">{formatElapsed(seconds)}</span>}
    </div>
  );
}

type T = ReturnType<typeof useTranslation>['t'];

const LABELS: Record<Exclude<TurnPhase['kind'], 'subagents' | 'tool'>, Parameters<T>[0]> = {
  approval: 'turnPhaseApproval',
  writing: 'turnPhaseWriting',
  thinking: 'turnPhaseThinking',
  waiting: 'turnPhaseWaiting',
};

function phaseLabel(phase: Exclude<TurnPhase, { kind: 'subagents' }>, t: T): string {
  if (phase.kind === 'tool') return t('turnPhaseTool', { name: phase.name });
  return t(LABELS[phase.kind]);
}
