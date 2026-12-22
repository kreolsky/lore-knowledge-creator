/**
 * The Lore Tool-API proxies — the plugin's read/mutation surface.
 *
 * # SYSTEM: harness-driver (tools half). Lore's tools stay HTTP endpoints
 *   served by the Python backend; this module registers THIN proxies from the
 *   turn payload's `tools` (OpenAI fn schemas) onto the harness tool registry.
 *   Access checks live in Python and are never re-implemented here — the proxy
 *   knows tool names and shapes, never permissions (the seam is deliberate and
 *   load-bearing).
 *
 * # ARCH: the mid-turn approval ask lives HERE. A confirm-mode mutating POST the backend refuses
 *   with 409 {code: confirmation_required} is retried after dsh's approval
 *   service asks the user (approvals.ts bridges the verdict); an approval
 *   re-POSTs with `apply: auto` + the X-Agent-Verdict marker, a rejection
 *   returns the user's words as the call's own result — the backend's own
 *   decision_store never parks a request again.
 *
 * # INVARIANT(security): the derived tool sets travel IN THE PAYLOAD —
 *   `mutating_tools`, `holdable_tools` — and no set is ever
 *   re-declared here. Why: agent.tools is the single backend
 *   source for each driver decision; a second copy drifts silently, and a
 *   tool missing from a copy
 *   runs without an apply mode.
 *
 * # INVARIANT: MUTATING proxy tools NEVER declare `timeoutMs` — only the
 *   read-only ones do (dsh's tool-call timeout-policy arms the
 *   declared budget). Why the split: a mutating confirm call can ASK for the
 *   user's approval (approvals.ts), parking for up to LORE_APPROVAL_MAX_S
 *   (600 s) inside its own execute, and a declared budget would kill exactly
 *   that ask. A read-only proxy never asks, so its budget only bounds a HUNG
 *   call (a stuck backend) instead of burning the whole-turn deadline.
 *
 * # INVARIANT: the transport is node:http with setTimeout(0), never fetch.
 *   Why: undici's default 300 s headersTimeout aborts a slow call mid-flight;
 *   the wait ceiling is the backend's, not the client's.
 */

import http from 'node:http'
import type { Context } from '@deepseek-ai/cordis'
import type { ContentBlock } from '@deepseek-ai/dsh-llm'
import type { ImageAttachmentRef, ImageMediaType } from '@deepseek-ai/dsh-attachment'
import type { JsonSchemaNode } from '@deepseek-ai/dsh-tools'
import { AgentToolRegistry } from '@deepseek-ai/dsh-tools/pipeline'
import type { JsonValue } from '@deepseek-ai/dsh-util-values'

import { askLoreApproval } from './approvals.ts'
import { childSessions, rootOf } from './ws-events.ts'

/** One Lore turn's tool-call identity + policy context, keyed by dsh session id. */
export interface TurnToolCtx {
  /** The Lore chat_session id — the verdict/hold join key (X-Agent-Session-Id). */
  loreSessionId: string
  /** The assistant message row this turn writes (X-Agent-Message-Id). */
  messageId: string
  /** The per-user delegated Tool-API credential from the turn payload. */
  agentKey: string
  /** 'auto' | 'confirm' — injected as `apply` on mutating calls. */
  applyMode: string
  /** The session's target document (the chat's pinned doc) — the report's
   * create_document parent_id. Null when the turn has no target. */
  document_id: string | null
  mutating: Set<string>
  holdable: Set<string>
  perCallApproval: Set<string>
  /** The turn model's vision bit (caps.ts, off the gateway roster) — the
   * gate of every image-result tool (the payload's `image_result_tools`). Same resolution the catalog upsert declares from,
   * so the tool gate and the entry never disagree. */
  vision: boolean
}

/** The STANDING half: identity +
 * the payload-derived tool sets, registered ONCE per chat session — they key
 * the SESSION's permissions, not one request. `TurnToolCtx` above is the
 * merged view this and the request half compose into. */
export interface SessionToolCtx {
  loreSessionId: string
  agentKey: string
  mutating: Set<string>
  holdable: Set<string>
  perCallApproval: Set<string>
}

/** The PER-REQUEST half: what THIS turn writes and where — stamped by each
 * /followup (the driver-owned turn) and cleared at that turn's end. */
export interface TurnRequestCtx {
  messageId: string
  applyMode: string
  document_id: string | null
  /** The turn model's vision bit — stamped from the turn's own caps resolve. */
  vision: boolean
}

// The Tool-API base: the compose service name constant; the env read is the
// TEST seam only (no compose sets LORE_TOOL_API_URL — plan
// component-wiring-not-settings step 2). Own literal copy — importing
// boot-env.ts from here is forbidden (its INVARIANT test: a re-import
// deadlocks the boot).
const TOOL_API = process.env.LORE_TOOL_API_URL || 'http://backend:8001'

/** The shared secret this driver and the backend already use on the driver's
 * own endpoints — sent on an APPROVED retry so the backend can tell our
 * verdict marker from any agent key's claim (see callToolApi). */
const DRIVER_SECRET = process.env.LORE_DRIVER_SECRET || ''

/** The machine-readable refusal code for a call that must be approved before
 * it applies (the backend's confirm cell — see _refuse_unconfirmable there). */
const CONFIRMATION_REQUIRED = 'confirmation_required'

/** The per-call hang bound READ-ONLY proxies declare (dsh's timeout-policy
 * arms it): a stuck backend call fails in 120 s instead of burning the
 * whole-turn wall-clock deadline. Mutating proxies declare NOTHING — an
 * approval ask legitimately parks for up to LORE_APPROVAL_MAX_S. */
export const READ_TOOL_TIMEOUT_MS = 120_000

/**
 * The image-result proxies — exactly the payload's `image_result_tools` (the
 * backend registry's `image_result` declaration; this module re-declares no
 * name) — are the only ones whose result is not a plain string. Their envelope
 * (`{image: {media_type, data}, ...meta}`) is parsed here, the bytes go
 * through the durable attachment store (the same seam a turn's own prompt
 * images take), and what dsh logs and renders carries the attachment
 * REFERENCE — never the base64 (the read_image pattern: the settled value
 * stays small, the image rides an image block). Every other proxy keeps
 * `{type:'string'}` output.
 */

/** The settled image-result value: the JSON meta the model (and the
 * person's thumbnail, from the same one contract) read, plus the durable
 * attachment reference. */
export interface ImageResultValue {
  meta: Record<string, unknown>
  image: ImageAttachmentRef
}

/** The output contract for the two shapes execute can settle on: the meta +
 * attachment reference on success, or the envelope's own text (errors,
 * `unavailable`, a non-vision model) — which render turns into one text block. */
const IMAGE_RESULT_OUTPUT_SCHEMA: JsonSchemaNode = {
  oneOf: [
    { type: 'string' },
    {
      type: 'object',
      additionalProperties: false,
      properties: {
        meta: { type: 'object' },
        image: { type: 'object' },
      },
      required: ['meta', 'image'],
    },
  ],
}

/** The settled value as content: the meta as ONE JSON text block (the model
 * reads it; the person's plate parses the same object for the thumbnail) plus
 * the image block itself. Text results — errors, `unavailable`, a non-vision
 * model — render as themselves, never swallowed. */
function renderImageResult(value: unknown): ContentBlock[] {
  if (typeof value === 'string') return [{ type: 'text', text: value }]
  const { meta, image } = value as ImageResultValue
  return [
    { type: 'text', text: JSON.stringify(meta) },
    { type: 'image', attachment: image },
  ]
}

/** Persist the envelope's image through the durable attachment store and hand
 * back the meta + reference. Without the turn's vision bit the model cannot
 * take an image part — the refusal names that, in text. The store's own
 * admission refusals (sniff, media type, limits) surface as text with their
 * stable code; a malformed envelope answers text too, so no arm can return
 * base64 inside a string the session log keeps. */
async function materializeImageResult(
  ctx: Context, exec: any, raw: string, name: string,
): Promise<string | ImageResultValue> {
  const envelope = parseEnvelope(raw)
  const image = envelope?.image
  if (!envelope || typeof image !== 'object' || image === null) return raw
  const dshId = String(exec?.agent?.session?.id ?? '')
  if (!loreTurnCtxFor(dshId)?.vision) {
    return `${name}: the current model does not accept images`
  }
  const store = ctx.get('attachments')
  if (!store) {
    return `${name}: the durable attachment service is not composed`
  }
  const { media_type: mediaType, data } = image as {
    media_type?: unknown
    data?: unknown
  }
  if (typeof mediaType !== 'string' || typeof data !== 'string') {
    return `${name}: malformed image envelope`
  }
  try {
    const ref = await store.saveImage({
      // Node's base64 decoder never throws — a corrupt payload decodes to
      // garbage bytes and the store's sniff names the loss (INVALID_IMAGE).
      data: Buffer.from(data, 'base64'),
      mediaType: mediaType as ImageMediaType,
    })
    // Meta = every envelope member except the bytes, then the STORED ref's
    // type and (possibly normalized) dimensions.
    const { image: _bytes, ...rest } = envelope
    const meta: Record<string, unknown> = {
      ...rest,
      media_type: ref.mediaType,
      width: ref.width,
      height: ref.height,
    }
    return { meta, image: ref }
  } catch (err) {
    const code = (err as { code?: unknown } | null)?.code
    return `${name}: ${typeof code === 'string' ? code : String(err)}`
  }
}

/**
 * The result-time presentation split — ONE generic path for every string
 * proxy, no tool name read. A Lore tool's response MAY carry a top-level
 * `presentation` object: the tool's own card for the chat chip, built by the
 * tool's handler in the backend. `render` publishes the response WITHOUT the
 * key (the model never reads a display artifact), `presentationMeta` publishes
 * the key itself, and dsh persists it as the tool result's `meta` while the
 * browser keeps the rendered text as the chip's raw-result disclosure. Any
 * other string — no key, a non-object key, not JSON at all — renders
 * byte-identical to the raw response and has no presentation.
 */
function splitPresentation(value: unknown): { text: string; presentation: JsonValue } {
  if (typeof value !== 'string') return { text: JSON.stringify(value), presentation: null }
  try {
    const parsed: unknown = JSON.parse(value)
    if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
      return { text: value, presentation: null }
    }
    const { presentation, ...rest } = parsed as { presentation?: JsonValue }
    if (presentation === undefined || presentation === null
        || typeof presentation !== 'object' || Array.isArray(presentation)) {
      return { text: value, presentation: null }
    }
    return { text: JSON.stringify(rest), presentation }
  } catch {
    // Not JSON — the raw string IS the result (an error text, a prose answer).
    return { text: value, presentation: null }
  }
}

function renderStringResult(_args: unknown, value: unknown): ContentBlock[] {
  return [{ type: 'text', text: splitPresentation(value).text }]
}

function stringPresentationMeta(_args: unknown, value: unknown): JsonValue {
  return splitPresentation(value).presentation
}

/** The registry, split: the
 * standing half per dsh session id, the per-request half per TURN. The
 * merged lookup answers only when BOTH halves exist — a tool call with no
 * turn in flight still errors (a deliberate refusal),
 * and between driver-owned turns only the standing half remains. */
const sessionCtx = new Map<string, SessionToolCtx>()
const requestCtx = new Map<string, TurnRequestCtx>()

/** The standing half: once per chat session (upsert — a later payload
 * refreshes identity/sets). Cleared on session delete. */
export function setSessionToolCtx(dshId: string, ctx: SessionToolCtx): void {
  sessionCtx.set(dshId, ctx)
}

export function clearSessionToolCtx(dshId: string): void {
  sessionCtx.delete(dshId)
}

/** The per-request half: stamped at each turn's start, cleared at its end. */
export function stampTurnRequestCtx(dshId: string, ctx: TurnRequestCtx): void {
  requestCtx.set(dshId, ctx)
}

export function clearTurnRequestCtx(dshId: string): void {
  requestCtx.delete(dshId)
}

/** The merged turn ctx — undefined unless BOTH halves exist (see the
 * registry comment). The approval bridge's registration input. */
export function loreTurnCtxFor(dshId: string): TurnToolCtx | undefined {
  const standing = sessionCtx.get(dshId)
  const request = requestCtx.get(dshId)
  if (!standing || !request) return undefined
  return {
    loreSessionId: standing.loreSessionId,
    messageId: request.messageId,
    agentKey: standing.agentKey,
    applyMode: request.applyMode,
    document_id: request.document_id,
    mutating: standing.mutating,
    holdable: standing.holdable,
    perCallApproval: standing.perCallApproval,
    vision: request.vision,
  }
}

/** The ctx a PROXY call runs under: the session's own turn ctx, or — for a
 * delegated child, which has no turn of its own — its ROOT session's (the
 * descendant map, see childSessions). The child's call then carries the root
 * turn's identity headers, so backend RBAC, the console-key gate and the
 * audit see the real user, and `sandbox_bash` runs in the root user's
 * workspace. WHY a second lookup beside loreTurnCtxFor: the approval bridge
 * and the no-retry veto read "no ctx" as "a subagent" and must keep doing so.
 * The child's tool surface is already set at its creation
 * (session-agents.ts installChildRestriction), so the bridge widens nothing. */
export function proxyTurnCtxFor(dshId: string): TurnToolCtx | undefined {
  const own = loreTurnCtxFor(dshId)
  if (own || !childSessions.has(dshId)) return own
  return loreTurnCtxFor(rootOf(childSessions, dshId))
}

/**
 * The ONE registry every Lore proxy lives in, included once in the plugin's
 * scope (index.ts apply). An Agent sees and runs only the names `set` for it:
 * a driving session its turn's served set (session-agents.ts onClaim), a
 * delegated child its allowed set (installChildRestriction); an Agent never
 * `set` sees none. The unscoped view is the process-lifetime union.
 */
export const loreToolRegistry = new AgentToolRegistry()

/** Registered proxy disposers by tool name (the process-lifetime union). */
const registered = new Map<string, () => void>()

/**
 * Register proxy tools for every payload schema not already registered.
 *
 * `includeMutating=false` is the READ-ONLY line (kept for bisection and
 * rollback): mutating tools stay unregistered, so the model cannot call what
 * does not exist. Production passes `true` — mutating proxies honour
 * the payload's mutating/holdable sets exactly.
 */
export function registerLoreTools(
  ctx: Context, tools: unknown[], includeMutating: boolean,
  mutating: Set<string>, imageResult: Set<string> = new Set(),
): void {
  for (const entry of Array.isArray(tools) ? tools : []) {
    const fn = (entry as any)?.function
    const name = typeof fn?.name === 'string' ? fn.name : ''
    if (!name || registered.has(name)) continue
    if (!includeMutating && mutating.has(name)) continue
    // Image-result proxies are chosen by the payload set (see the module
    // block above); every other tool's result stays a string, byte-identical
    // apart from the presentation split (splitPresentation).
    const isImageResult = imageResult.has(name)
    const dispose = loreToolRegistry.register({
      name,
      description: String(fn?.description ?? ''),
      parameters: (fn?.parameters ?? { type: 'object', properties: {} }) as Record<string, unknown>,
      output: isImageResult
        ? {
            schema: IMAGE_RESULT_OUTPUT_SCHEMA,
            render: (_args: unknown, value: unknown) => renderImageResult(value),
          }
        : {
            schema: { type: 'string' },
            render: renderStringResult,
            presentationMeta: stringPresentationMeta,
          },
      // No timeoutMs on MUTATING proxies — see the module INVARIANT (an
      // approval ask must outlive 600 s). Read-only proxies declare the hang
      // bound timeout-policy arms.
      ...(mutating.has(name) ? {} : { timeoutMs: READ_TOOL_TIMEOUT_MS }),
      async execute(args: unknown, exec: any): Promise<string | ImageResultValue> {
        const raw = await proxyExecute(name, args as Record<string, unknown>, exec)
        return isImageResult
          ? await materializeImageResult(ctx, exec, raw, name)
          : raw
      },
    })
    registered.set(name, dispose)
  }
}

export function disposeLoreTools(): void {
  for (const dispose of registered.values()) dispose()
  registered.clear()
}

/** The registered proxy names (the process-lifetime union) — what
 * `loreToolRegistry.set` accepts (it throws on an unregistered name, so a
 * served name the registration skipped must be clipped, never crashed). */
export function registeredLoreToolNames(): Set<string> {
  return new Set(registered.keys())
}

/** POST one Tool-API call, forwarding the identity headers the hold keys on. */
async function proxyExecute(
  tool: string, args: Record<string, unknown>, exec: any,
): Promise<string> {
  const dshId = String(exec?.agent?.session?.id ?? '')
  // INVARIANT(security): a delegated child calls only the proxies captured as
  // allowed at its creation — enforced here, not only by its registry set.
  // Why: a call that reaches the registry without an Agent resolves the
  // unscoped view (every registered proxy), and the bridge would run it under
  // the root user's identity.
  const child = childSessions.get(dshId)
  if (child && !child.allowed.includes(tool)) {
    return JSON.stringify({
      error: `${tool}: not available to a delegated subagent — report that the parent agent must run it`,
      status_code: 0,
    })
  }
  // INVARIANT(security): a delegated child never runs with the external-agent
  // credential — any value but an explicit false is refused here, before the
  // HTTP call. Why: the flag exports that credential into the sandbox run
  // (backend/routes/tool_api/sandbox/bash.py), and once the bridge carries
  // the root's identity the backend cannot tell a child from its root.
  const externalKey = args?.with_external_agent_key
  if (childSessions.has(dshId) && externalKey !== undefined && externalKey !== null
      && externalKey !== false) {
    return JSON.stringify({
      error: `${tool}: with_external_agent_key is not available to a delegated subagent — ` +
        'run the command without it, or report that the parent agent must run it',
      status_code: 0,
    })
  }
  const tctx = proxyTurnCtxFor(dshId)
  if (!tctx) {
    // A call outside a Lore-driven turn (nothing bridges the two session
    // identities). Explicit error, never a headerless anonymous call.
    const err = { error: `${tool}: no Lore turn context for this session`, status_code: 0 }
    return JSON.stringify(err)
  }
  const isMutating = tctx.mutating.has(tool)
  // Guard: a mutating tool ALWAYS needs arguments; empty means the
  // model's JSON was unparsable — answer an actionable error, never POST {}.
  if (isMutating && (!args || Object.keys(args).length === 0)) {
    return JSON.stringify({
      error: `malformed tool arguments: ${tool} received no parsable arguments — ` +
        're-emit the call with valid JSON',
    })
  }
  const body = isMutating ? { ...args, apply: tctx.applyMode } : args
  return await callToolApiWithApproval(tctx, tool, body, exec, dshId)
}

/**
 * The Tool-API hop WITH the approval retry: a 409 {code: confirmation_required}
 * is the backend asking the user first (the confirm cell — the single
 * authority for apply-mode resolution). The ask parks inside dsh's approval
 * service (approvals.ts bridges the verdict); allowed re-POSTs as
 * apply:auto + the X-Agent-Verdict marker, rejected returns the user's words
 * as the call's own result so the model replans inside the same turn.
 */
export async function callToolApiWithApproval(
  tctx: TurnToolCtx, tool: string, body: Record<string, unknown>,
  exec: any, dshId: string,
): Promise<string> {
  const raw = await callToolApi(tctx, tool, body, exec, dshId)
  const envelope = parseEnvelope(raw)
  if (envelope?.status_code !== 409
      || envelope.code !== CONFIRMATION_REQUIRED) {
    return raw
  }
  const ask = await askLoreApproval(
    exec, tctx, tool,
    `Lore mutating call ${tool} needs the user's approval before it applies`,
    envelope.ask_every_time === true,
    typeof envelope.grant_scope === 'string' ? envelope.grant_scope : undefined,
  )
  if (ask.outcome !== 'allowed-once') {
    console.error(`[lore-approvals] ${tool} 409 -> ${ask.outcome}, no retry`)
    return JSON.stringify({ status: 'rejected', reason: ask.reason || '' })
  }
  const retried = await callToolApi(
    tctx, tool, { ...body, apply: 'auto' }, exec, dshId, true,
  )
  console.error(`[lore-approvals] ${tool} 409 -> verdict retry status=${parseEnvelope(retried)?.status_code ?? 'ok'}`)
  return retried
}

/** Parse a result envelope (the proxy's own JSON shapes) without throwing. */
function parseEnvelope(raw: string): Record<string, any> | null {
  try {
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' ? parsed : null
  } catch {
    return null
  }
}

/** The HTTP hop itself (node:http, no timeout — the backend bounds the wait).
 * `approved` marks a call the user already allowed through dsh's approval
 * service: it applies as auto with the X-Agent-Verdict marker (the backend's
 * replacement for its own deleted verdict_approved flag).
 *
 * # INVARIANT(security): the marker rides WITH the driver secret. Why: the
 * backend honors it only on a driver-attested request — the Tool-API is
 * reachable by any agent-capable key, and an unattested marker would let its
 * holder self-approve every write the confirm cell exists to stop.
 * The secret rides on EVERY call: http_request honors the chat's auto mode
 * and a key's skip_approval only on an attested request. */
export async function callToolApi(
  tctx: TurnToolCtx, tool: string, body: Record<string, unknown>,
  exec: any, dshId: string, approved = false,
): Promise<string> {
  const started = Date.now()
  const payload = JSON.stringify(body)
  const url = new URL(`${TOOL_API}/api/tool/${tool}`)
  return await new Promise<string>((resolve, reject) => {
    const req = http.request({
      hostname: url.hostname,
      port: url.port,
      path: url.pathname,
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Content-Length': Buffer.byteLength(payload),
        Authorization: `Bearer ${tctx.agentKey}`,
        // The identity bridge: the approval keys on the CALL id, resolves through
        // the SESSION row, and re-renders under the MESSAGE id. callId is the
        // harness's own model-requested call id (exec.callId) — unique per
        // call, so no plugin-side minting can collide or drift.
        'X-Agent-Call-Id': String(exec?.callId ?? ''),
        'X-Agent-Session-Id': tctx.loreSessionId,
        'X-Agent-Message-Id': tctx.messageId,
        'X-Driver-Secret': DRIVER_SECRET,
        ...(approved ? { 'X-Agent-Verdict': 'allowed-once' } : {}),
      },
    }, res => {
      let buf = ''
      res.setEncoding('utf8')
      res.on('data', (c: string) => { buf += c })
      res.on('end', () => {
        const ms = Date.now() - started
        console.error(
          `[lore-tools] ${tool} session=${dshId} call=${exec?.callId ?? ''} ` +
          `status=${res.statusCode} ms=${ms}`)
        if ((res.statusCode ?? 0) >= 400) {
          // Error envelope: a non-2xx is a FAILURE and must reach the
          // model AND the backend chip classifier as one ({error,status_code}
          // are the keys _classify_outcome reads). The machine-readable `code`
          // rides along when the backend's refusal carried one (the approval
          // retry keys on confirmation_required).
          const envelope: Record<string, unknown> = {
            error: `${tool} failed ${res.statusCode}: ${buf.slice(0, 300)}`,
            status_code: res.statusCode,
          }
          const refusal = envelopeRefusal(buf)
          if (refusal.code) envelope.code = refusal.code
          // The system-doc confirm: asked on every call (approvals.ts).
          if (refusal.askEveryTime) envelope.ask_every_time = true
          // The chat grant's scope the backend named (http_request: the secret).
          if (refusal.grantScope) envelope.grant_scope = refusal.grantScope
          resolve(JSON.stringify(envelope))
          return
        }
        resolve(buf)
      })
    })
    // No timeout: an approval ask can park here for up to LORE_APPROVAL_MAX_S.
    req.setTimeout(0)
    // The turn's abort signal must tear the socket down AND keep the abort
    // THROWING (the loop's emergency-stop keys off the rejection).
    exec?.signal?.addEventListener('abort', () => req.destroy(new Error('aborted')))
    req.on('error', reject)
    req.write(payload)
    req.end()
  })
}

/** The refusal code (+ the `ask_every_time` flag and `grant_scope`) out of a
 * FastAPI error body — the confirm cell raises HTTPException(detail={"code":
 * ..., "ask_every_time"?: true, "grant_scope"?: str, "detail": ...}), so the
 * machine-readable fields sit NESTED under `detail` (a plain-string detail
 * carries none). */
function envelopeRefusal(
  buf: string,
): { code: string | null; askEveryTime: boolean; grantScope: string | null } {
  try {
    const parsed = JSON.parse(buf)
    if (parsed && typeof parsed === 'object') {
      if (typeof parsed.code === 'string') {
        return { code: parsed.code, askEveryTime: false, grantScope: null }
      }
      const nested = parsed.detail
      if (nested && typeof nested === 'object' && typeof nested.code === 'string') {
        return {
          code: nested.code,
          askEveryTime: nested.ask_every_time === true,
          grantScope: typeof nested.grant_scope === 'string' && nested.grant_scope
            ? nested.grant_scope : null,
        }
      }
    }
  } catch {
    // A plain-string detail — not machine-readable.
  }
  return { code: null, askEveryTime: false, grantScope: null }
}

