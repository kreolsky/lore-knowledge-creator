/** turnPhase — the phase table the turn status line renders. */

import { describe, it, expect } from 'vitest';
import { turnPhase, type TurnPhaseInput } from './turn-phase';
import type { TurnNodeLike } from './MessageBubble/internal/turn-nodes';

const node = (anchorSeq: number, kind: string, data: unknown): TurnNodeLike => ({ key: `${kind}-${anchorSeq}`, kind, anchorSeq, data });
const reasoning = (seq: number) => node(seq, 'assistant-step', { blocks: [{ kind: 'reasoning', text: 'hm' }] });
const text = (seq: number) => node(seq, 'assistant-step', { blocks: [{ kind: 'reasoning', text: 'hm' }, { kind: 'text', text: 'hi' }] });
const pendingCall = (seq: number, name: string) => node(seq, 'tool-call', { root: { kind: 'tool-call', name } });
const settledCall = (seq: number, name: string) => node(seq, 'tool-call', { root: { kind: 'tool-result', call: { name } } });
const ask = (seq: number, decided: boolean) => node(seq, 'verdict-ask', { decided });
const notice = (seq: number, childId: string) => node(seq, 'user', { source: { kind: 'subagent-settled', senderSessionId: childId } });

const base = (over: Partial<TurnPhaseInput>): TurnPhaseInput => ({
  streaming: { messageId: 'm' }, dshRunning: true, conversation: [], turnStartSeq: 10, subagentCatalog: [], ...over,
});

describe('turnPhase', () => {
  const cases: Array<[string, TurnPhaseInput, unknown]> = [
    ['no turn', base({ streaming: null }), null],
    ['running + reasoning tail', base({ conversation: [reasoning(11)] }), { kind: 'thinking' }],
    ['running + text tail', base({ conversation: [text(11)] }), { kind: 'writing' }],
    ['running + unsettled call', base({ conversation: [reasoning(11), pendingCall(12, 'web_fetch')] }), { kind: 'tool', name: 'web_fetch' }],
    ['idle + unsettled call (reload)', base({ dshRunning: false, conversation: [pendingCall(12, 'web_fetch')] }), { kind: 'tool', name: 'web_fetch' }],
    ['undecided ask, running', base({ conversation: [pendingCall(11, 'http_request'), ask(12, false)] }), { kind: 'approval' }],
    ['undecided ask, idle', base({ dshRunning: false, conversation: [ask(12, false)] }), { kind: 'approval' }],
    ['decided ask', base({ conversation: [ask(12, true), text(13)] }), { kind: 'writing' }],
    ['idle + turn-local child, no notice', base({ dshRunning: false, conversation: [settledCall(11, 'subagent'), text(13)], subagentCatalog: [{ name: 'scout', childId: 'c1', seq: 12 }] }), { kind: 'subagents', children: [{ childId: 'c1', name: 'scout' }] }],
    ['same child settled', base({ dshRunning: false, conversation: [settledCall(11, 'subagent'), notice(14, 'c1')], subagentCatalog: [{ name: 'scout', childId: 'c1', seq: 12 }] }), { kind: 'waiting' }],
    ['child at turnStartSeq is not pending', base({ dshRunning: false, subagentCatalog: [{ name: 'old', childId: 'c0', seq: 10 }] }), { kind: 'waiting' }],
  ];
  // TEST-WHY: pure-logic-edge — the phase table is the contract the status line's label renders.
  it.each(cases)('%s', (_name, input, expected) => {
    expect(turnPhase(input)).toEqual(expected);
  });
});
