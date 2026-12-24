/** The steps every load of a session's rows runs, whichever path fetched them:
 * GET messages (loadMessages) or the sessions piggyback (restore_saved). */
import { recordHistoryLoad } from '../../telemetry/perf';
import { replaceWindowFromRows } from './conversation-feed';
import { adoptOpenTurn } from './streaming';
import { seedInbox } from './inbox-slice';
import type { SessionRowsWire } from '../chat-message-crud';
import type { ChatMessage } from '../../types';
import type { Set, Get } from './types';

// INVARIANT: both load paths go through these two functions, never a hand copy.
// Why: the piggyback branch skipped loadMessages and mirrored its hooks by
// hand, and each step it missed was a reload bug (no pending-verdict card; an
// open turn rendered settled with every live frame dropped).

type Frame = { kind?: unknown; data?: { header?: { tools_ref?: string } } } | null;

/** The rows with each `request/header` frame's tool list put back from the reply's
 * `tool_lists` (the harness plugin's entries.ts lightenReplay took it out).
 *
 * INVARIANT: a `tools_ref` the reply does not carry throws — the load fails with
 * its error. Why: dsh compares consecutive tool lists, so an empty stand-in
 * renders as a "tools changed" mark that never happened. */
function restoreToolLists({ messages, tool_lists: lists = {} }: SessionRowsWire): ChatMessage[] {
  const restore = (raw: unknown): unknown => {
    const frame = raw as Frame;
    const header = frame?.kind === 'request/header' ? frame.data?.header : undefined;
    if (header?.tools_ref === undefined) return raw;
    const { tools_ref: ref, ...rest } = header;
    if (!Object.hasOwn(lists, ref)) throw new Error(`chat reload: tool list ${ref} is not in the reply`);
    return { ...frame, data: { ...frame?.data, header: { ...rest, tools: lists[ref] } } };
  };
  return messages.map(row => (Array.isArray(row.frames) ? { ...row, frames: row.frames.map(restore) } : row));
}

/** The raw rows' half — BEFORE hydration drops `frames`: the assembler window
 * (SYSTEM: dsh-conversation) over the restored tool lists, then the ADOPTION —
 * an open_turn row re-seats the streaming slot at the boundary the window just published and registers
 * the sink, so a reload mid-turn CONTINUES streaming — then the queue
 * snapshot and busy state the same response carried. */
export function seatSessionRows(
  get: Get, set: Set, sessionId: string, reply: SessionRowsWire,
): void {
  const rows = restoreToolLists(reply);
  replaceWindowFromRows(rows, sessionId, set);
  adoptOpenTurn(get, set, sessionId, rows);
  seedInbox(set, reply.queue, reply.queue_seq, reply.running);
}

/** After the rows are the active session's messages: the history-size
 * tripwire. */
export function afterSessionRowsCommitted(sessionId: string, count: number): void {
  recordHistoryLoad(sessionId, count);
}
