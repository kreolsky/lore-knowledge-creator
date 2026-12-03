/**
 * Collapse of finished turns' tool trace for a persona with `keep_tool_trace: false`.
 *
 * ARCH: at a new turn's first step every assistant/tool node on the active
 * surface belongs to a finished turn; each maximal run of tool-calling
 * assistant messages and their results is replaced (dsh's surface `replace`
 * op) by ONE `lore-tool-trace` user message listing the calls with their
 * arguments. The log keeps every original event, so the chat still shows them;
 * a replaced node is not an append, so the receipt never renders.
 */
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import type { ContextFormed } from '@deepseek-ai/dsh-llm'
import type { UserMessage } from '@deepseek-ai/dsh-session'

declare module '@deepseek-ai/dsh-llm' {
  interface MessageSourceMap {
    'lore-tool-trace': { kind: 'lore-tool-trace' } & ContextFormed
  }
}

export const TOOL_TRACE_KIND = 'lore-tool-trace' as const
const ARGS_MAX = 160
const HEADER = 'Tool calls made in this turn; their results were removed to save context — call the tool again if you need the details:'

interface SurfaceEvent { type: string; data: unknown }
export interface TraceSession {
  surface: { nodes: readonly number[] }
  eventAt(seq: number): SurfaceEvent | undefined
}

interface Call { id: string; name: string; args: string }
export interface TraceRun { seqs: number[]; calls: Call[]; errors: Set<string>; balanced: boolean }

function toolCalls(ev: SurfaceEvent): Call[] {
  const content = ((ev.data as { message?: { content?: unknown } }).message?.content ?? []) as Array<Record<string, unknown>>
  return content.filter((b) => b?.type === 'tool-call')
    .map((b) => ({ id: String(b.id), name: String(b.name), args: String(b.arguments ?? '') }))
}

/** The runs of tool-calling assistant messages + tool results on the surface.
 * Any other node (a user message, a final answer) ends a run. */
export function findToolRuns(session: TraceSession): TraceRun[] {
  const runs: TraceRun[] = []
  let cur: { seqs: number[]; calls: Call[]; results: Map<string, boolean> } | null = null
  const close = () => {
    if (!cur) return
    const ids = new Set(cur.calls.map((c) => c.id))
    const balanced = cur.calls.length === cur.results.size && [...cur.results.keys()].every((id) => ids.has(id))
    const errors = new Set([...cur.results].filter(([, err]) => err).map(([id]) => id))
    runs.push({ seqs: cur.seqs, calls: cur.calls, errors, balanced })
    cur = null
  }
  for (const seq of session.surface.nodes) {
    const ev = session.eventAt(seq)
    const calls = ev?.type === 'assistant/message' ? toolCalls(ev) : []
    const result = ev?.type === 'tool/result'
      ? (ev.data as { message: { toolCallId: string; isError?: boolean } }).message : null
    if (!calls.length && !result) { close(); continue }
    cur ??= { seqs: [], calls: [], results: new Map() }
    cur.seqs.push(seq)
    cur.calls.push(...calls)
    if (result) cur.results.set(String(result.toolCallId), result.isError === true)
  }
  close()
  return runs
}

function compactArgs(raw: string): string {
  let text = raw
  try { text = JSON.stringify(JSON.parse(raw)) } catch { /* WHY: keep the model's raw text when it is not JSON */ }
  return text.length > ARGS_MAX ? `${text.slice(0, ARGS_MAX)}…` : text
}

/** The receipt that replaces one run. */
export function receiptMessage(run: TraceRun): UserMessage {
  const lines = run.calls.map((c) => `${c.name}(${compactArgs(c.args)})${run.errors.has(c.id) ? ' → error' : ''}`)
  return createUserMessage({
    content: [{ type: 'text', text: [HEADER, ...lines].join('\n') }],
    source: { kind: TOOL_TRACE_KIND },
  })
}

/** Replace every balanced run with its receipt; log the outcome. Idempotent:
 * a receipt is a user message, so a second pass finds no run. */
export function collapseToolTraces(session: TraceSession & {
  append(type: string, data: unknown, opts: Record<string, unknown>): unknown
}): void {
  // Collect first: a replace addresses nodes by seq, so one replacement never
  // moves another run's endpoints.
  const runs = findToolRuns(session)
  let calls = 0
  let chars = 0
  let done = 0
  for (const run of runs) {
    if (!run.balanced) {
      console.error(`[${TOOL_TRACE_KIND}] skipped unbalanced run seqs=${run.seqs[0]}..${run.seqs.at(-1)}`)
      continue
    }
    const message = receiptMessage(run)
    session.append('user/message', message, {
      surfaceOp: { op: 'replace', startSeq: run.seqs[0], endSeq: run.seqs.at(-1) },
      sourceEventSeqs: run.seqs,
    })
    done += 1
    calls += run.calls.length
    chars += (message.content[0] as { text: string }).text.length
  }
  if (done) console.error(`[${TOOL_TRACE_KIND}] collapsed runs=${done} calls=${calls} chars=${chars}`)
}
