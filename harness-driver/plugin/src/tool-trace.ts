/**
 * Collapse of finished turns' tool trace for a persona with `keep_tool_trace: false`.
 *
 * ARCH: at a new turn's first step every assistant/tool node on the active
 * surface belongs to a finished turn; in each balanced run of tool-calling
 * assistant messages and their results, every `tool/result` is replaced (dsh's
 * surface `replace` op, one node each) by the same result with a placeholder
 * body. The calls stay native tool-call blocks. A `skill` call's result stays
 * whole: it holds the only full description of that skill's tools (see
 * toolSpecsSection in skills.ts). The log keeps every original event, so the
 * chat still shows them; a replaced node is not an append.
 * WHY: a text receipt listing `name({args})` as a user message was imitated by
 * the model (Gemini Flash) — it wrote the receipt into its answer instead of
 * calling the tools. Native calls with stripped results give it nothing to copy.
 * A receipt already on a surface is rewritten to a line with no call syntax.
 */
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import type { ContextFormed } from '@deepseek-ai/dsh-llm'
import type { UserMessage } from '@deepseek-ai/dsh-session'

import { SKILL_TOOL } from './skills.ts'

declare module '@deepseek-ai/dsh-llm' {
  interface MessageSourceMap {
    'lore-tool-trace': { kind: 'lore-tool-trace' } & ContextFormed
  }
}

export const TOOL_TRACE_KIND = 'lore-tool-trace' as const
export const RESULT_PLACEHOLDER = '[result removed to save context — call the tool again if you need it]'
const LEGACY_RECEIPT = '[earlier tool results were removed to save context]'

interface SurfaceEvent { type: string; data: unknown }
export interface TraceSession {
  surface: { nodes: readonly number[] }
  eventAt(seq: number): SurfaceEvent | undefined
}

interface Call { id: string; name: string }
export interface TraceRun { seqs: number[]; calls: Call[]; results: number[]; balanced: boolean }

function toolCalls(ev: SurfaceEvent): Call[] {
  const content = ((ev.data as { message?: { content?: unknown } }).message?.content ?? []) as Array<Record<string, unknown>>
  return content.filter((b) => b?.type === 'tool-call')
    .map((b) => ({ id: String(b.id), name: String(b.name) }))
}

/** The runs of tool-calling assistant messages + tool results on the surface.
 * Any other node (a user message, a final answer) ends a run. */
export function findToolRuns(session: TraceSession): TraceRun[] {
  const runs: TraceRun[] = []
  let cur: { seqs: number[]; calls: Call[]; results: Map<string, number> } | null = null
  const close = () => {
    if (!cur) return
    const ids = new Set(cur.calls.map((c) => c.id))
    const balanced = cur.calls.length === cur.results.size && [...cur.results.keys()].every((id) => ids.has(id))
    runs.push({ seqs: cur.seqs, calls: cur.calls, results: [...cur.results.values()], balanced })
    cur = null
  }
  for (const seq of session.surface.nodes) {
    const ev = session.eventAt(seq)
    const calls = ev?.type === 'assistant/message' ? toolCalls(ev) : []
    const result = ev?.type === 'tool/result'
      ? (ev.data as { message: { toolCallId: string } }).message : null
    if (!calls.length && !result) { close(); continue }
    cur ??= { seqs: [], calls: [], results: new Map() }
    cur.seqs.push(seq)
    cur.calls.push(...calls)
    if (result) cur.results.set(String(result.toolCallId), seq)
  }
  close()
  return runs
}

type ResultData = { message: { toolCallId: string; isError?: boolean; content?: Array<{ type: string; text?: string }> } }

function isStripped(data: ResultData): boolean {
  const c = data.message.content ?? []
  return c.length === 1 && c[0]?.text === RESULT_PLACEHOLDER
}

/** The same tool result with only its content swapped for the placeholder —
 * dsh refuses a tool/result replacement that changes anything but content. */
export function strippedResult(data: ResultData): ResultData {
  return { ...data, message: { ...data.message, content: [{ type: 'text', text: RESULT_PLACEHOLDER }] } }
}

function legacyReceipt(): UserMessage {
  return createUserMessage({ content: [{ type: 'text', text: LEGACY_RECEIPT }], source: { kind: TOOL_TRACE_KIND } })
}

/** Strip every balanced run's results except loaded skills, and neutralise legacy receipts; log the
 * outcome. Idempotent: a stripped result and a rewritten receipt are skipped. */
export function collapseToolTraces(session: TraceSession & {
  append(type: string, data: unknown, opts: Record<string, unknown>): unknown
}): void {
  // Collect first: a replace addresses nodes by seq, so one replacement never
  // moves another node.
  const runs = findToolRuns(session)
  const replace = (type: string, data: unknown, seq: number) => session.append(type, data, {
    surfaceOp: { op: 'replace', startSeq: seq, endSeq: seq }, sourceEventSeqs: [seq],
  })
  let stripped = 0
  for (const run of runs) {
    if (!run.balanced) {
      console.error(`[${TOOL_TRACE_KIND}] skipped unbalanced run seqs=${run.seqs[0]}..${run.seqs.at(-1)}`)
      continue
    }
    const skillCalls = new Set(run.calls.filter((c) => c.name === SKILL_TOOL).map((c) => c.id))
    for (const seq of run.results) {
      const data = session.eventAt(seq)!.data as ResultData
      if (skillCalls.has(data.message.toolCallId) || isStripped(data)) continue
      replace('tool/result', strippedResult(data), seq)
      stripped += 1
    }
  }
  let legacy = 0
  for (const seq of [...session.surface.nodes]) {
    const data = session.eventAt(seq)?.data as { source?: { kind?: string }; content?: Array<{ text?: string }> } | undefined
    if (data?.source?.kind !== TOOL_TRACE_KIND || data.content?.[0]?.text === LEGACY_RECEIPT) continue
    replace('user/message', legacyReceipt(), seq)
    legacy += 1
  }
  if (stripped || legacy) console.error(`[${TOOL_TRACE_KIND}] stripped results=${stripped} legacy receipts=${legacy}`)
}
