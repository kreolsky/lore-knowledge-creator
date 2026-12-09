/**
 * Tests for the result-time presentation split of the Lore string proxies: a
 * response's top-level `presentation` object leaves the text the model reads
 * and rides the tool result's meta instead; every other string — no key, a
 * malformed key, not JSON — renders byte-identical and has no presentation,
 * and no projector throws. A stub Tool-API stands in for the backend.
 */
import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import type { AddressInfo } from 'node:net'

// The Tool-API stub must be up BEFORE tools.ts loads (TOOL_API is read at
// module load — its env read is the test seam).
const envelopes: Record<string, unknown> = {}
const server = http.createServer((req, res) => {
  const tool = String(req.url).split('/').pop() ?? ''
  req.resume()
  req.on('end', () => {
    res.setHeader('Content-Type', 'application/json')
    res.end(JSON.stringify(envelopes[tool] ?? { error: 'unknown' }))
  })
})
await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
process.env.LORE_TOOL_API_URL = `http://127.0.0.1:${(server.address() as AddressInfo).port}`
const tools = await import('../src/tools.ts')
test.after(() => server.close())

/** One card as a Lore tool's handler builds it (the backend's vocabulary). */
const CARD = {
  card: 'lore', summary: 'S: gist',
  blocks: [{ type: 'text', text: 'one assertion', ref: { id: 'f1', title: 'S: gist' } }],
}

/** Register ONE plain string proxy under `tool` (a name the plugin has never
 * heard of — the split must not depend on it) with a live turn ctx. */
function stringProxy(tool: string) {
  const registered = new Map<string, any>()
  const ctx: any = {
    tools: { register: (def: any) => { registered.set(def.name, def); return () => {} } },
  }
  tools.disposeLoreTools()
  tools.registerLoreTools(ctx, [
    { function: { name: tool, description: 'd', parameters: {} } },
  ], true, new Set())
  const dshId = `dsh-${tool}`
  tools.setSessionToolCtx(dshId, {
    loreSessionId: 's1', agentKey: 'k', mutating: new Set(), holdable: new Set(),
    perCallApproval: new Set(),
  })
  tools.stampTurnRequestCtx(dshId, {
    messageId: 'm1', applyMode: 'auto', document_id: null, vision: false,
  })
  return { def: registered.get(tool), exec: { agent: { session: { id: dshId } }, callId: 'c1' } }
}

// TEST-WHY: cross-process-contract — the backend's top-level `presentation` key is the ONE thing the split reads: the model's text loses exactly that key, the result's meta is the card, and the settled value stays the raw response.
test('a response carrying a presentation object splits: the model reads the rest, the meta carries the card', async () => {
  envelopes.some_tool = { status: 'applied', facts: [{ id: 'f1' }], presentation: CARD }
  const { def, exec } = stringProxy('some_tool')
  const raw = await def.execute({}, exec)
  assert.equal(typeof raw, 'string')
  assert.deepEqual(JSON.parse(raw).presentation, CARD)
  assert.deepEqual(def.output.render({}, raw), [
    { type: 'text', text: '{"status":"applied","facts":[{"id":"f1"}]}' },
  ])
  assert.deepEqual(def.output.presentationMeta({}, raw), CARD)
})

// TEST-WHY: cross-process-contract — a response without the key is what every not-yet-migrated tool returns: its text must stay byte-identical and its meta empty, or the model's view of an untouched tool would change.
test('a response without the key renders byte-identical and has no presentation', async () => {
  envelopes.some_tool = { status: 'applied', anchors: [] }
  const { def, exec } = stringProxy('some_tool')
  const raw = await def.execute({}, exec)
  assert.deepEqual(def.output.render({}, raw), [{ type: 'text', text: raw }])
  assert.equal(def.output.presentationMeta({}, raw), null)
  // A hand-written, non-compact body passes through — it is not re-serialized.
  const spaced = '{"status": "rejected",  "reason": "user said no"}'
  assert.equal(def.output.render({}, spaced)[0].text, spaced)
  assert.equal(def.output.presentationMeta({}, spaced), null)
})

// TEST-WHY: cross-process-contract — dsh turns a throwing projector into a tool error, so the split must hold on every shape a proxy envelope can carry; none of these has a top-level presentation, so each stays byte-identical.
test('a non-JSON string or a malformed key is its own text and never throws', () => {
  const { def } = stringProxy('hostile_tool')
  const bodies = [
    'Document not found',
    '{"error":"edit_document failed 500: boom","status_code":500}',
    'null', '[1,2]', '"text"', '12',
    '{"presentation":"x"}', '{"presentation":null}', '{"presentation":[1]}',
    '{"result":{"presentation":{"card":"lore"}},"status":"applied"}',
  ]
  for (const body of bodies) {
    assert.equal(def.output.render({}, body)[0].text, body)
    assert.equal(def.output.presentationMeta({}, body), null)
  }
})
