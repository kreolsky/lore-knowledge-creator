/** What the open agent turn is doing right now — a pure derivation over the chat store's turn slices (no store field, no frame). */

import type { TurnNodeLike } from './MessageBubble/internal/turn-nodes';
import { toolCallName } from './MessageBubble/internal/turn-nodes';
import type { SubagentCatalogEntry } from '../../store/chat-store/conversation-feed';

export interface TurnPhaseChild { childId: string; name: string }

export type TurnPhase =
  | { kind: 'approval' }
  | { kind: 'tool'; name: string }
  | { kind: 'writing' }
  | { kind: 'thinking' }
  | { kind: 'subagents'; children: TurnPhaseChild[] }
  | { kind: 'waiting' };

export interface TurnPhaseInput {
  streaming: unknown;
  dshRunning: boolean;
  conversation: readonly TurnNodeLike[];
  turnStartSeq: number | null;
  subagentCatalog: readonly SubagentCatalogEntry[];
}

function dataOf(node: TurnNodeLike): Record<string, unknown> {
  return (typeof node.data === 'object' && node.data !== null ? node.data : {}) as Record<string, unknown>;
}

function isUnsettledToolCall(node: TurnNodeLike): boolean {
  if (node.kind !== 'tool-call') return false;
  const block = dataOf(node).root as Record<string, unknown> | undefined;
  return block !== undefined && block.kind !== 'tool-result';
}

function lastBlockIsText(node: TurnNodeLike | undefined): boolean {
  if (node?.kind !== 'assistant-step') return false;
  const blocks = dataOf(node).blocks;
  if (!Array.isArray(blocks) || blocks.length === 0) return false;
  return (blocks[blocks.length - 1] as { kind?: unknown }).kind === 'text';
}

function settledSenderId(node: TurnNodeLike): string | null {
  const source = dataOf(node).source as { kind?: unknown; senderSessionId?: unknown } | undefined;
  return source?.kind === 'subagent-settled' && typeof source.senderSessionId === 'string' ? source.senderSessionId : null;
}

/** The phase of the open turn, or null when no turn is open. The tail of the
 * turn is trusted before `dshRunning`: that flag is a status snapshot (seeded
 * by the messages load, moved by status transitions), coarser than the tail. */
export function turnPhase(s: TurnPhaseInput): TurnPhase | null {
  if (s.streaming === null) return null;
  const start = s.turnStartSeq;
  // WHY exclusive: `turnStartSeq` is the tail BEFORE the turn — the same
  // boundary MessageList slices the live row by.
  const turn = start === null ? [] : s.conversation.filter(n => n.anchorSeq > start);
  if (turn.some(n => n.kind === 'verdict-ask' && dataOf(n).decided !== true)) return { kind: 'approval' };
  for (let i = turn.length - 1; i >= 0; i--) {
    if (isUnsettledToolCall(turn[i])) return { kind: 'tool', name: toolCallName(turn[i]) };
  }
  if (s.dshRunning) return lastBlockIsText(turn[turn.length - 1]) ? { kind: 'writing' } : { kind: 'thinking' };
  const settled = new Set<string>();
  for (const n of turn) {
    const id = settledSenderId(n);
    if (id) settled.add(id);
  }
  const children = start === null ? [] : s.subagentCatalog
    .filter(c => c.seq > start && !settled.has(c.childId))
    .map(c => ({ childId: c.childId, name: c.name }));
  if (children.length > 0) return { kind: 'subagents', children };
  return { kind: 'waiting' };
}

/** A value-stable key for a phase, so a store selector can return it without
 * re-rendering per streamed token. */
export function turnPhaseKey(p: TurnPhase | null): string {
  return p === null ? '' : JSON.stringify(p);
}
