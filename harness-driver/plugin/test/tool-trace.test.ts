/**
 * Tests for the finished-turn tool-trace collapse (tool-trace.ts): runs split
 * at user nodes and final answers, an unbalanced run is skipped, and a second
 * pass is a no-op. The live surface op is the drive's to prove.
 */
import test from 'node:test'
import assert from 'node:assert/strict'

import { collapseToolTraces, findToolRuns, TOOL_TRACE_KIND } from '../src/tool-trace.ts'

type Ev = { type: string; data: unknown }
const user = (text: string): Ev => ({ type: 'user/message', data: { role: 'user', content: [{ type: 'text', text }], source: { kind: 'user' } } })
const answer = (text: string): Ev => ({ type: 'assistant/message', data: { message: { content: [{ type: 'text', text }] } } })
const call = (...ids: string[]): Ev => ({
  type: 'assistant/message',
  data: { message: { content: ids.map((id) => ({ type: 'tool-call', id, name: `t_${id}`, arguments: `{"id": "${id}"}` })) } },
})
const result = (id: string, isError = false): Ev => ({ type: 'tool/result', data: { message: { toolCallId: id, isError } } })

/** A fake surface: replace ops splice the receipt in, like dsh's surface. */
function session(events: Ev[]) {
  const log = new Map<number, Ev>(events.map((e, i) => [i + 1, e]))
  let nodes = [...log.keys()]
  const appends: Array<{ data: any; opts: any }> = []
  return {
    appends,
    get surface() { return { nodes } },
    eventAt: (seq: number) => log.get(seq),
    append(type: string, data: unknown, opts: any) {
      const seq = log.size + 1
      log.set(seq, { type, data })
      appends.push({ data, opts })
      const { startSeq, endSeq } = opts.surfaceOp
      nodes = [...nodes.slice(0, nodes.indexOf(startSeq)), seq, ...nodes.slice(nodes.indexOf(endSeq) + 1)]
    },
  }
}

function quiet<T>(fn: () => T): { value: T; lines: string[] } {
  const original = console.error
  const lines: string[] = []
  console.error = (l: unknown) => { lines.push(String(l)) }
  try { return { value: fn(), lines } } finally { console.error = original }
}

// TEST-WHY: contract — a run never swallows a user node or an unbalanced call.
test('runs split at user nodes and final answers; unbalanced runs are skipped; second pass is a no-op', () => {
  const s = session([
    user('q1'), call('a', 'b'), result('a'), result('b', true), call('c'), result('c'), answer('A1'),
    user('q2'), call('d'), result('d'), user('steer'), call('e'), result('e'), answer('A2'),
    user('q3'), call('f'), answer('interrupted'),
  ])
  const runs = findToolRuns(s)
  assert.deepEqual(runs.map((r) => [r.seqs, r.balanced]), [
    [[2, 3, 4, 5, 6], true], [[9, 10], true], [[12, 13], true], [[16], false],
  ])
  const { lines } = quiet(() => collapseToolTraces(s))
  assert.equal(s.appends.length, 3)
  const first = s.appends[0]
  assert.deepEqual(first.opts, { surfaceOp: { op: 'replace', startSeq: 2, endSeq: 6 }, sourceEventSeqs: [2, 3, 4, 5, 6] })
  assert.equal(first.data.source.kind, TOOL_TRACE_KIND)
  const text: string = first.data.content[0].text
  assert.match(text, /t_a\(\{"id":"a"\}\)\n/)
  assert.match(text, /t_b\(\{"id":"b"\}\) → error/)
  assert.ok(lines.some((l) => l.includes('skipped unbalanced run seqs=16..16')))
  assert.ok(lines.some((l) => l.includes('collapsed runs=3 calls=5')))
  // Final answers and user nodes stay; the receipts sit where the runs were.
  assert.deepEqual(s.surface.nodes.map((n) => (s.eventAt(n)!.data as any).source?.kind ?? s.eventAt(n)!.type).slice(0, 4),
    ['user', TOOL_TRACE_KIND, 'assistant/message', 'user'])
  quiet(() => collapseToolTraces(s))
  assert.equal(s.appends.length, 3)
})
