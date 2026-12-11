/**
 * Tests for the finished-turn tool-trace collapse (tool-trace.ts): runs split
 * at user nodes and final answers, results are stripped in place while calls
 * and loaded skills stay, an unbalanced run is skipped, legacy receipts lose their call syntax,
 * and a second pass is a no-op. The live surface op is the drive's to prove.
 */
import test from 'node:test'
import assert from 'node:assert/strict'

import { SKILL_TOOL } from '../src/skills.ts'
import { collapseToolTraces, findToolRuns, RESULT_PLACEHOLDER, TOOL_TRACE_KIND } from '../src/tool-trace.ts'

type Ev = { type: string; data: unknown }
const user = (text: string): Ev => ({ type: 'user/message', data: { role: 'user', content: [{ type: 'text', text }], source: { kind: 'user' } } })
const answer = (text: string): Ev => ({ type: 'assistant/message', data: { message: { content: [{ type: 'text', text }] } } })
const call = (...ids: string[]): Ev => ({
  type: 'assistant/message',
  data: { message: { content: ids.map((id) => ({ type: 'tool-call', id, name: `t_${id}`, arguments: `{"id": "${id}"}` })) } },
})
const skillCall = (id: string): Ev => ({ type: 'assistant/message', data: { message: { content: [{ type: 'tool-call', id, name: SKILL_TOOL, arguments: '{"name": "sandbox"}' }] } } })
const result = (id: string, isError = false): Ev => ({ type: 'tool/result', data: { turn: 1, step: 1, message: { toolCallId: id, isError, content: [{ type: 'text', text: 'big' }] } } })
const receipt = (): Ev => ({ type: 'user/message', data: { role: 'user', content: [{ type: 'text', text: 'Tool calls made in this turn: t_x({})' }], source: { kind: TOOL_TRACE_KIND } } })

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

// TEST-WHY: contract — calls stay native, only results of balanced runs are stripped, a loaded skill never; a run never swallows a user node.
test('results are stripped in place; calls, answers, loaded skills and unbalanced runs stay; legacy receipts rewritten; second pass is a no-op', () => {
  const s = session([
    user('q1'), call('a', 'b'), result('a'), result('b', true), call('c'), result('c'), answer('A1'),
    user('q2'), receipt(), answer('A2'),
    user('q3'), call('f'), answer('interrupted'),
    user('q4'), skillCall('s'), result('s'), call('g'), result('g'), answer('A4'),
    user('q5'), skillCall('s2'), result('s2'), answer('A5'),
  ])
  const runs = findToolRuns(s)
  assert.deepEqual(runs.map((r) => [r.seqs, r.balanced]), [[[2, 3, 4, 5, 6], true], [[12], false], [[15, 16, 17, 18], true], [[21, 22], true]])
  const { lines } = quiet(() => collapseToolTraces(s))
  assert.equal(s.appends.length, 5)
  assert.deepEqual(s.appends.map((a) => a.opts.surfaceOp.startSeq), [3, 4, 6, 18, 9])
  const b = s.appends[1].data
  assert.deepEqual({ ...b, message: { ...b.message, content: null } }, { ...s.eventAt(4)!.data as any, message: { ...(s.eventAt(4)!.data as any).message, content: null } })
  assert.equal(b.message.toolCallId, 'b')
  assert.equal(b.message.isError, true)
  assert.equal(b.message.content[0].text, RESULT_PLACEHOLDER)
  assert.doesNotMatch(s.appends[4].data.content[0].text, /\(/)
  assert.ok(lines.some((l) => l.includes('skipped unbalanced run seqs=12..12')))
  assert.ok(lines.some((l) => l.includes('stripped results=4 legacy receipts=1')))
  // Calls and answers keep their seqs; surface length is unchanged.
  assert.deepEqual(s.surface.nodes.slice(0, 7).map((n) => s.eventAt(n)!.type),
    ['user/message', 'assistant/message', 'tool/result', 'tool/result', 'assistant/message', 'tool/result', 'assistant/message'])
  assert.equal(s.surface.nodes[1], 2)
  quiet(() => collapseToolTraces(s))
  assert.equal(s.appends.length, 5)
})
