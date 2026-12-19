/**
 * The send's prep and the session endpoints — the config gate
 * (turnConfigProblem), the multimodal prompt blocks, the catalog-backed user
 * content, the per-send prep (buildTurnPrep) and the POST /followup, POST
 * /stop, POST /inbox/discard and GET /session-status handlers over the
 * session agents (session-agents.ts). index.ts re-exports the public surface.
 */

import { randomUUID } from 'node:crypto'
import http from 'node:http'
import type { Context } from '@deepseek-ai/cordis'
import { ReasoningEffortId } from '@deepseek-ai/dsh-llm'
import type { ContentBlock } from '@deepseek-ai/dsh-llm'
import type { ModelSelection } from '@deepseek-ai/dsh-agent'
import type { ImageAttachmentRef, ImageMediaType } from '@deepseek-ai/dsh-attachment'
import type { ContextPressureProjection } from '@deepseek-ai/dsh-token-meter'

import {
  gatewayOf, piAiEffortKey,
  resolveModelCaps,
  type Gateway, type ModelApi,
} from './caps.ts'
import { parseTimeStamps } from './time-stamps.ts'
import { parseBlock, parseMemoryPersona, parsePreloadNames, parseRecallAppend, resolvePreloads } from './preload.ts'
import { parseMcpServers, visibleMcpServers, withMcpSkills } from './mcp-servers.ts'
import type { EventsChannel, SessionEventTap } from './ws-events.ts'
import {
  assembleTurnPrompt, catalogServedNames, computeActiveTools, shortToolSkills, computeCoreTools,
  disabledPackTools, parseSkillEntries, resolveSkillCatalog, skillsDelta,
  splitVisibleSkills, withheldPackTools, type SkillCatalogWire,
} from './skills.ts'
import { registerLoreTools } from './tools.ts'
import {
  AGENT_KEY_REF, ROUTE_DEFAULT_CONTEXT_WINDOW, ROUTE_DEFAULT_MAX_TOKENS, REQUEST_IMAGE_MAX_BYTES, PROVIDER,
  ROUTE_RETRY_POLICY,
  ensureAgentKey, ensureModelEntry, ensureTitleEntry, ensureWebSearch,
  type ConfigEditorSeam, type CredentialsSeam, type LoreRouteScaffold, type SettingsSeam,
} from './ensure.ts'
import { setTitleRoute, retitleAfterFirstExchange } from './session-title.ts'
import { resumeOrCreate, restoreActivation, type SessionMap } from './sessions.ts'
import { authorized, readBody } from './http.ts'
import {
  AGENT_IDLE_DISPOSE_MS, discardQueued, enqueueFollowup, sessionAgentLive, sessionStatus, stopSession,
  type SessionAgentDeps, type TurnPrep,
} from './session-agents.ts'

/** A send the harness cannot run as configured (no model, no gateway URL or
 * key). The followup answers 422 with the reason naming the admin setting and
 * queues nothing — the person reads the reason instead of "service
 * unreachable". */
export class TurnConfigError extends Error {
  constructor(readonly dshId: string, message: string) {
    super(message)
  }
}

const ADMIN_MODELS = 'Admin panel → Models & APIs'

/** The turn's configuration refusal, or null when it can run: every value
 * arrives from the backend per turn (admin panel, else the backend's env) —
 * the harness holds no fallback of its own. */
export function turnConfigProblem(model: string, gateway: Gateway): string | null {
  if (!model) return `No chat model is set — set it in ${ADMIN_MODELS}.`
  if (!gateway.base) return `No AI API URL is set — set it in ${ADMIN_MODELS}.`
  if (!gateway.key) return `No AI API key is set — set it in ${ADMIN_MODELS}.`
  return null
}

// ── The multimodal turn prompt.
//
// # ARCH: an image_url part ARRIVING is the backend's assertion that this
// model takes images — the backend's vision gate (capability from the
// driver's /capability reply, caps.ts) already stripped the images otherwise
// and warned `image_not_delivered`. The plugin carries NO capability field and NO
// media-type list: it persists each data-URI image through the durable
// attachment seam (dsh sniffs the bytes and rejects a declared type that does
// not match them), and a part that cannot become an image block becomes a
// text block naming what was lost — the whole bug this replaces was a silent
// drop.

/** One image admission into the durable attachment store (ctx.attachments). */
export type SaveImage = (input: {
  data: Uint8Array
  mediaType: string
}) => Promise<ImageAttachmentRef>

const IMAGE_DATA_URI_RE = /^data:(image\/[a-z0-9.+-]+);base64,(.*)$/is

function notDelivered(reason: string): ContentBlock {
  return { type: 'text', text: `[attachment not delivered: ${reason}]` }
}

/** dsh content blocks out of the turn contract's `prompt` (string | block
 * list: text parts + image_url data-URI parts). `images` counts the image
 * blocks actually persisted — the signal for the per-turn capability upsert. */
export async function promptContent(
  prompt: unknown,
  saveImage: SaveImage,
): Promise<{ blocks: ContentBlock[]; images: number }> {
  if (typeof prompt === 'string') return { blocks: [{ type: 'text', text: prompt }], images: 0 }
  if (!Array.isArray(prompt)) return { blocks: [{ type: 'text', text: '' }], images: 0 }
  const blocks: ContentBlock[] = []
  let images = 0
  for (const part of prompt as unknown[]) {
    if (typeof part === 'string') {
      if (part !== '') blocks.push({ type: 'text', text: part })
      continue
    }
    if (part === null || typeof part !== 'object') {
      blocks.push(notDelivered('unusable prompt part'))
      continue
    }
    const p = part as Record<string, unknown>
    if (p.type === 'text') {
      const text = typeof p.text === 'string' ? p.text : ''
      if (text !== '') blocks.push({ type: 'text', text })
      continue
    }
    if (p.type === 'image_url') {
      const url = (p.image_url as Record<string, unknown> | undefined)?.url
      const match = typeof url === 'string' ? IMAGE_DATA_URI_RE.exec(url) : null
      // WHY undefined checks, not truthiness: an EMPTY payload still reaches the
      // store, which reports it with its own reason.
      if (match?.[1] === undefined || match[2] === undefined) {
        blocks.push(notDelivered('image url is not a data URI'))
        continue
      }
      // Node's base64 decoder never throws — it skips what it cannot read, so
      // a corrupt payload decodes to garbage BYTES and the store's sniff is
      // what names the loss (INVALID_IMAGE). No catch here to dead-code.
      const data = Buffer.from(match[2], 'base64')
      try {
        const ref = await saveImage({ data, mediaType: match[1].toLowerCase() })
        blocks.push({ type: 'image', attachment: ref })
        images += 1
      } catch (err) {
        // The store's stable code (INVALID_IMAGE, IMAGE_TYPE_MISMATCH, …) is
        // the reason — the model, and the session log, see exactly what was
        // lost and why.
        const code = (err as { code?: unknown } | null)?.code
        blocks.push(notDelivered(
          typeof code === 'string' ? code : `save failed: ${String(err)}`))
      }
      continue
    }
    blocks.push(notDelivered(
      `unsupported prompt part${typeof p.type === 'string' ? ` "${p.type}"` : ''}`))
  }
  if (blocks.length === 0) blocks.push({ type: 'text', text: '' })
  return { blocks, images }
}

/** The `lore` route scaffold (openai-completions): null when there is no
 * base (no fallback — the turn is refused, never pretends to a route). */
export function loreRoute(baseURL: string): LoreRouteScaffold | null {
  if (!baseURL) return null
  return {
    apiKeyEnv: AGENT_KEY_REF,
    api: 'openai-completions',
    baseURL,
    requestImageMaxBytes: REQUEST_IMAGE_MAX_BYTES,
    compat: {
      supportsDeveloperRole: false,
      maxTokensField: 'max_tokens',
      thinkingFormat: 'openai',
    },
    defaultContextWindow: ROUTE_DEFAULT_CONTEXT_WINDOW,
    defaultMaxTokens: ROUTE_DEFAULT_MAX_TOKENS,
    retryPolicy: ROUTE_RETRY_POLICY,
  }
}

/** The `anthropic` route scaffold (anthropic-messages): the gateway base with
 * a trailing `/v1` or `/v1/` removed — the Anthropic SDK inside pi-ai appends
 * its own request paths, so the URL it gets is the bare origin
 * (`AI_API_URL=http://api.ai.gray/v1` → `http://api.ai.gray`). NO `api` and
 * NO route `compat`: the route name is the pi-ai INSTALLED-CATALOG provider
 * id, so the catalog's shared `anthropic-messages` protocol applies to every
 * model the catalog does not describe, the catalog's own compat inherits
 * onto the ids it does, and compat a model needs beyond that is per model —
 * the router's `/v1/models` entry carries it (caps.ts), never the route.
 * `defaultContextWindow` because the router leaves such a model bare and
 * dsh's own schema default (262144) would silently change the
 * context_usage denominator. Null on an empty base, same refusal path as
 * loreRoute. */
export function anthropicRoute(baseURL: string): LoreRouteScaffold | null {
  if (!baseURL) return null
  return {
    apiKeyEnv: AGENT_KEY_REF,
    baseURL: baseURL.replace(/\/v1\/?$/, ''),
    requestImageMaxBytes: REQUEST_IMAGE_MAX_BYTES,
    defaultContextWindow: ROUTE_DEFAULT_CONTEXT_WINDOW,
    defaultMaxTokens: ROUTE_DEFAULT_MAX_TOKENS,
    retryPolicy: ROUTE_RETRY_POLICY,
  }
}

/** The route names this composition serves. `anthropic` is the pi-ai
 * installed-catalog provider id — that name is load-bearing: a configured
 * model spreads the installed entry of the same id under it (`...base` in
 * llm-pi-ai's catalog), the only way the Claude flags dsh withholds from
 * configuration (supportsMidConvoEffort, supportsMidConvoSystemMessages,
 * supportsMidConvoToolChanges) reach a model. */
export type RouteName = 'lore' | 'anthropic'

/** ONE map: the caps api (the router's `/v1/models` `api` field) names the
 * route every site uses — agentOptions, the selection, the title pair, the
 * catalog upsert. */
export const ROUTE_BY_API: Readonly<Record<ModelApi, RouteName>> = {
  'openai-completions': 'lore',
  'anthropic-messages': 'anthropic',
}

/** The scaffold builder for a route name — the one place a route name
 * becomes its scaffold. */
function routeScaffoldFor(provider: RouteName, baseURL: string): LoreRouteScaffold | null {
  return provider === 'anthropic' ? anthropicRoute(baseURL) : loreRoute(baseURL)
}

/** The user-message content for one turn: the mapped prompt blocks plus the
 * catalog upsert that must land BEFORE the followup. EVERY turn upserts (the
 * entry's `maxTokens` is the router-sourced output cap — see
 * ensureModelEntry); on image turns AND on vision-model turns (`vision`, the
 * turn's own caps resolve) the same entry also declares image capability —
 * pi-ai's `[text]` input default would otherwise refuse an image block before
 * it is attached, and a tool result image arrives on turns whose own prompt
 * carried none; whenever the gateway advertises effort levels the entry also
 * carries the `reasoningEfforts` declaration (an undeclared level dies in dsh
 * before network I/O); the entry lands under `provider`'s route section with
 * its scaffold, and its `compat` rides verbatim when the router's entry
 * carries one. A missing settings seam fails LOUD on every turn — the cap is
 * not optional metadata. */
export async function prepareUserContent(
  prompt: unknown,
  saveImage: SaveImage,
  settings: SettingsSeam | undefined,
  model: string,
  contextWindow: number,
  maxOutputTokens: number,
  effortLevels: readonly string[] | null,
  vision: boolean = false,
  scaffold: LoreRouteScaffold | null = null,
  compat: Record<string, unknown> | null = null,
  provider: string = PROVIDER,
): Promise<ContentBlock[]> {
  const { blocks, images } = await promptContent(prompt, saveImage)
  if (!settings) {
    throw new Error('the settings service is not composed — cannot declare the model catalog entry')
  }
  await ensureModelEntry(
    settings, model, contextWindow, maxOutputTokens, images > 0 || vision, effortLevels,
    false, scaffold, compat, provider,
  )
  return blocks
}

/** The session-projection seam the context-usage read needs (duck-typed: a
 * composition without the service passes undefined, and the tests fake it). */
export interface SessionProjectionsSeam {
  snapshot(session: unknown, keys?: readonly string[]): { values: Record<string, unknown> }
}

/**
 * The per-turn context_usage frame off the driving session's `contextPressure`
 * projection — the harness's own occupancy accounting (uncached + cache
 * read/write of the last request, plus the surface's signed movement since
 * that sample), NOT a local sum of the raw usage chunk. Why the local sum was
 * deleted: a raw usage chunk is protocol-shaped, not occupancy — the old
 * route subtracted cache reads out of `inputTokens`, and pi-ai folds
 * reasoning tokens into output usage — so with prompt caching or reasoning
 * on, the local sum is a fraction (or a distortion) of real occupancy and
 * can DECREASE as the conversation grows.
 *
 * # ARCH: read the projection's WIRE VIEW (snapshot), never `stateOf` — the
 *   raw state has no `projectedTokens`; it is derived only in the wire view.
 *   Numerator: `projectedTokens ?? pressureTokens` — the projected figure is
 *   the only one that reacts to a compaction (which reports no usage of its
 *   own). Denominator: the driver's OWN gateway resolution (caps.ts) is the
 *   authority; the projection's `contextWindow` is the fallback when the
 *   resolution carries no number (unserved id → defaultContextWindow shows up
 *   here). Null when nothing is known — the caller then emits nothing.
 */
export function contextUsageFrame(
  projections: SessionProjectionsSeam | undefined,
  session: unknown,
  cap: number,
): Record<string, unknown> | null {
  if (!projections) return null
  let values: Record<string, unknown> | undefined
  try {
    values = projections.snapshot(session, ['contextPressure'])?.values
  } catch (err) {
    // Loud degrade, never a mid-turn throw: the turn's outcome is already on
    // the wire and must not convert to an error over a gauge read.
    console.error('[lore-driver] contextPressure snapshot failed:', err)
    return null
  }
  const pressure = values?.contextPressure as ContextPressureProjection | null | undefined
  if (!pressure || typeof pressure !== 'object') return null
  if (typeof pressure.pressureTokens !== 'number') return null
  const used = typeof pressure.projectedTokens === 'number'
    ? pressure.projectedTokens
    : pressure.pressureTokens
  const window = cap > 0 ? cap : pressure.contextWindow
  return typeof window === 'number' && window > 0
    ? { type: 'context_usage', used, cap: window }
    : null
}

/** One send's prep: payload parse, capability resolve, model selection, the
 * skills catalog, the tool-ctx halves and the user-content prep. Built at
 * POST and frozen — the session agent applies it at this message's claim.
 *
 * WHY frozen at send time: a queued message runs with the system prompt,
 * model and context the user had when sending, even if an earlier queued turn
 * edited a document — it re-reads through its tools when it needs the newer
 * state. */
async function buildTurnPrep(ctx: Context, map: SessionMap, body: Record<string, any>) {
  const loreId = typeof body.session_id === 'string' && body.session_id
    ? body.session_id
    : `lore-${randomUUID()}`
  // The model comes only from the turn: the backend resolves body.model →
  // the session row → admin CHAT_MODEL and refuses a model-less turn itself;
  // a body that still names none dies here in the named refusal
  // (turnConfigProblem) — never runs on a guess.
  const model = typeof body.model === 'string' && body.model ? body.model : ''
  // The gateway rides the turn (admin panel, else the backend's env): the
  // admin always wins, and the harness env is only the fallback.
  const gateway = gatewayOf(body.ai_api_url, body.ai_api_key)
  const problem = turnConfigProblem(model, gateway)
  if (problem) throw new TurnConfigError(map.get(loreId), problem)
  // The title model rides the turn (admin CHAT_TITLE_MODEL, else the backend's
  // CHAT_MODEL — the backend folds the fallback); its route pair is set on
  // the title provider in buildUserContent, after the catalog declares the
  // model.
  const titleModel = (typeof body.title_model === 'string' ? body.title_model : '').trim()
  // The turn's ground (backend-owned bytes: user timezone, `[chat started]`
  // root anchor, root-fork stability — completions_turn._turn_time_stamps;
  // then the open-document line — completions_turn._open_doc_line).
  // Kept per send; the setup's pre-step listener emits them — see ARCH in
  // time-stamps.ts.
  const timeStamps = parseTimeStamps(body.time_stamps)
  // The per-turn reasoning effort, in the GATEWAY's spelling:
  // null = Default — no explicit selection, NO reasoning_effort field on the
  // wire, and the provider's own default applies. The backend sends the field
  // only when the session row carries one, already validated against the
  // model's advertised list (and nameable in pi-ai — the picker's twin
  // filter). The selection below translates the spelling to the pi-ai level
  // KEY the adapter declares (identity for pi-ai's own names, `none` → `off`).
  const effort = typeof body.reasoning_effort === 'string' && body.reasoning_effort
    ? body.reasoning_effort
    : null
  // The driver resolves the model's capability itself: the gateway
  // /v1/models numbers and /v1/capabilities levels do not arrive in the
  // payload. An unserved id or an unreadable gateway → no numbers — the
  // composition's named defaults apply (defaultContextWindow in
  // cordis.patch.yml; dsh's own maxTokens), and cap=0 makes contextUsageFrame
  // fall back to the projection's own window.
  const caps = await resolveModelCaps(model, { gateway })
  const cap = caps.contextWindow ?? 0
  const maxOut = caps.maxOutputTokens ?? Number.NaN
  console.error(`[lore-caps] turn model=${model} known=${caps.known} `
    + `vision=${caps.vision} window=${caps.contextWindow ?? '-'} `
    + `maxOut=${caps.maxOutputTokens ?? '-'} api=${caps.api} `
    + `efforts=${caps.effortLevels === null ? '-' : JSON.stringify(caps.effortLevels)}`)
  // The ROUTE comes off the caps api (the router names the wire protocol per
  // model): one map, one scaffold builder per route — every site below reads
  // `provider`, never a literal.
  const provider = ROUTE_BY_API[caps.api]
  const route = routeScaffoldFor(provider, gateway.base)
  const dshId = map.get(loreId)
  const agentOptions = { provider, model }

  // The per-send model selection: dsh's own seam re-applies {provider, model,
  // reasoningEffort} to every step's request config and CLEARS any inherited
  // effort when the selection defines none — so Default sends no effort field
  // (the provider default applies) and a previously explicit effort never
  // leaks into a later Default turn (the session agent swaps the selection in
  // at each claim, from THIS send's body). `agentOptions` keeps its
  // {provider, model} runtime shape — the effort rides the selection only.
  // An untranslatable spelling is sent VERBATIM with a loud log — the adapter
  // then refuses it (UNSUPPORTED_REASONING_EFFORT) rather than the turn
  // silently degrading to Default.
  let piEffort: string | null = null
  if (effort !== null) {
    piEffort = piAiEffortKey(effort)
    if (piEffort === null) {
      console.error(`[lore-driver] reasoning effort "${effort}" has no pi-ai level `
        + '— sending verbatim; the adapter refuses undeclared levels')
      piEffort = effort
    }
  }
  const selection: ModelSelection = {
    provider,
    model,
    ...(piEffort ? { reasoningEffort: ReasoningEffortId(piEffort) } : {}),
  }

  // ── The served-toolset filter (activation half: restoreActivation above).
  // The payload's skills field is the RAW lookup
  // (the backend parses NOTHING);
  // parsing + overlay + admin off-switch + the served gate happen in
  // resolveSkillCatalog, against the pinned harness's grammar.
  const catalogWire: SkillCatalogWire = (body.skills && typeof body.skills === 'object'
    && !Array.isArray(body.skills)) ? body.skills as SkillCatalogWire : { project: [], shipped: [] }
  const payloadNames = new Set<string>(
    (Array.isArray(body.tools) ? body.tools : [])
      .map((e: any) => String(e?.function?.name ?? '')),
  )
  // The on-demand MCP servers join the catalog as skills BEFORE the visible
  // set is split, so a chat that loaded one gets it back from its own log and
  // a persona's allow/deny reaches it like any skill.
  const catalog = withMcpSkills(
    resolveSkillCatalog(catalogWire, catalogServedNames(payloadNames)),
    parseMcpServers(body))
  // The persona's visible set (skills.ts splitVisibleSkills): ONE set drives
  // the catalog the provider lists, the preloads, the restored activations and
  // the withheld packs. A hidden skill is not in `skills`, so the model cannot
  // load it; its pack tools are withheld below like a disabled skill's.
  const { visible, hidden } = splitVisibleSkills(
    catalog.skills, parseSkillEntries(body.skill_allow), parseSkillEntries(body.skill_deny))
  const skills = visible
  if (hidden.length) {
    console.error(`[lore-skills] hidden by the persona — ${
      hidden.map(({ skill, reason }) => `${skill.name} (${reason})`).join(', ')}`)
  }
  // A disabled OR hidden skill's pack leaves the served set (INVARIANT in
  // skills.ts withheldPackTools): no core, no load, denied like any unserved
  // proxy — a tool another visible skill also lists stays.
  const withheld = new Set([
    ...disabledPackTools(catalogWire, skills),
    ...withheldPackTools(hidden.map((h) => h.skill), skills),
  ])
  const servedNames = new Set([...payloadNames].filter((n) => !withheld.has(n)))
  if (withheld.size) {
    console.error(`[lore-skills] packs withheld: ${[...withheld].sort().join(',')}`)
  }
  // An on-demand server is a skill until loaded (mcp-servers.ts ARCH): hiding
  // that skill hides the server — it leaves the prep's list, and syncMcpServers
  // disposes at the claim whatever mount an earlier persona of this chat left.
  const visibleNames = new Set(skills.map((s) => s.name))
  const mcpServers = visibleMcpServers(catalog.servers, visibleNames)
  const activated = await restoreActivation(ctx, dshId, skills)
  // The persona's preloaded skills (see ARCH in preload.ts): each name or mask
  // that resolves in THIS catalog is activated before the active set is
  // computed, so its pack tools are shown in full from the first step; its body
  // enters as the setup's `lore-preload` context message. An entry that
  // resolves to nothing is logged (unknown, or hidden by the persona) and skipped.
  const preloads = resolvePreloads(parsePreloadNames(body.preload_skills), skills, hidden)
  for (const skill of preloads) activated.add(skill.name)
  const coreNames = computeCoreTools(servedNames, skills)
  // The active set is this log line and what a delegated child may inherit
  // (restrictDenyNames) — the session's own enforcement is unservedNames.
  const activeNames = computeActiveTools(servedNames, skills, activated)
  console.error(
    `[lore-skills] active tools resolved ${JSON.stringify(
      skillsDelta(servedNames, coreNames, activeNames))}`)

  // The tool-call identity bridge: everything the
  // proxies and the map frames need to speak Lore's session identity. The
  // derived sets come from the PAYLOAD (single backend source), and the
  // registration is read-only first.
  const mutating = new Set<string>(Array.isArray(body.mutating_tools) ? body.mutating_tools : [])
  // The split view: the standing half is registered per session; the
  // per-request half is stamped at each claim and cleared at its turn's end.
  const standingCtx = {
    loreSessionId: loreId,
    agentKey: String(body.agent_key ?? ''),
    mutating,
    holdable: new Set<string>(Array.isArray(body.holdable_tools) ? body.holdable_tools : []),
    perCallApproval: new Set<string>(
      Array.isArray(body.per_call_approval_tools) ? body.per_call_approval_tools : [],
    ),
  }
  const requestCtx = {
    messageId: String(body.assistant_msg_id ?? ''),
    applyMode: String(body.apply_mode ?? 'confirm'),
    document_id: typeof body.document_id === 'string' && body.document_id
      ? body.document_id : null,
    // The turn's own caps resolve — the image-result gate reads it off the
    // merged turn ctx (tools.ts), the same roster the catalog upsert declares
    // from (one source, caps.ts).
    vision: caps.vision,
  }
  const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : [])
  const prep: TurnPrep = {
    loreId, model, cap, selection,
    systemPrompt: assembleTurnPrompt(body.system_prompt),
    timeStamps, servedNames, skills, activated, standingCtx, requestCtx,
    preloads, shortTools: shortToolSkills(servedNames, skills, preloads),
    memoryBlock: parseBlock(body.memory_block),
    recallBlock: parseBlock(body.recall_block),
    recallAppend: parseRecallAppend(body.recall_append),
    memoryPersona: parseMemoryPersona(body.memory_persona),
    keepToolTrace: body.keep_tool_trace !== false,
    mcpServers,
    claim: {
      user_msg_id: String(body.user_msg_id ?? ''),
      assistant_msg_id: requestCtx.messageId,
      user_text: typeof body.user_text === 'string' ? body.user_text : '',
      images: list(body.images),
      files: list(body.files),
      warnings: list(body.warnings),
    },
  }

  registerLoreTools(
    ctx, body.tools, true, mutating,
    new Set(Array.isArray(body.image_result_tools) ? body.image_result_tools : []),
  )

  // The multimodal turn prompt: dsh's saveImage normalizes pixels
  // (decode→scale→encode, up to seconds per image).
  // Everything not deliverable degrades to a text block naming the loss
  // (promptContent) — never a silent drop.
  const saveImage: SaveImage = (input) => {
    // Risk 2: no guard of our own beyond naming the seam — a missing store
    // becomes that part's `[attachment not delivered: …]` reason.
    const store = ctx.get('attachments')
    if (!store) throw new Error('the durable attachment service is not composed')
    return store.saveImage({
      ...input,
      // No media-type list here by design: forward the
      // type the data URI declares and let dsh sniff the bytes.
      mediaType: input.mediaType as ImageMediaType,
    })
  }
  const buildUserContent = async () => {
    await ensureAgentKey(ctx.get('credentials') as CredentialsSeam | undefined, gateway.key)
    // The per-send admin config (web search has no off state; the provider is
    // always pinned and the credential rides even when empty — the loud
    // no-key failure). Awaited before the followup, so an admin change
    // reaches THIS send's calls.
    await ensureWebSearch(
      ctx.get('configEditor') as ConfigEditorSeam | undefined,
      ctx.get('credentials') as CredentialsSeam | undefined,
      typeof body.web_search_provider === 'string' ? body.web_search_provider : '',
      typeof body.web_search_credential === 'string' ? body.web_search_credential : '',
      gateway.base,
    )
    const blocks = await prepareUserContent(
      body.prompt, saveImage, ctx.get('settings'), model, cap, maxOut,
      caps.effortLevels, caps.vision, route, caps.compat, provider)
    // After the chat model's own upsert (which carries the route scaffold);
    // the titler runs after the turn's first request, so this lands first.
    // The TITLE model resolves its OWN route off the same gateway — its api
    // may differ from the turn model's (an openai-protocol chat with an
    // anthropic-protocol titler, or the reverse).
    let titleProvider: RouteName = provider
    if (titleModel && titleModel !== model) {
      const titleCaps = await resolveModelCaps(titleModel, { gateway })
      titleProvider = ROUTE_BY_API[titleCaps.api]
      await ensureTitleEntry(
        ctx.get('settings') as SettingsSeam, titleModel, titleProvider,
        routeScaffoldFor(titleProvider, gateway.base), titleCaps.compat)
    }
    // The pair the next title call rides (the automatic one in this turn,
    // the re-derived one after it): the title model's own route while one is
    // named, none while the payload's title_model is empty — the call then
    // rides the session's own logged route.
    setTitleRoute(titleProvider, titleModel)
    return blocks
  }

  return { loreId, dshId, agentOptions, prep, buildUserContent }
}

/** The plugin's wiring of the session agents (session-agents.ts). */
function agentDeps(ctx: Context, tap: SessionEventTap, channel: EventsChannel): SessionAgentDeps {
  return {
    ctx, channel, tap,
    open: (dshId, agentOptions, setup) => resumeOrCreate(ctx, dshId, agentOptions, setup),
    idleMs: AGENT_IDLE_DISPOSE_MS,
    contextUsage: (session, cap) => contextUsageFrame(
      (ctx as any).get?.('sessionProjections'), session, cap),
    // Fire-and-forget by contract: the module decides from the log whether
    // a refresh is due and logs a failure with the session id.
    retitle: (session) => { void retitleAfterFirstExchange(ctx.sessionTitle, session) },
  }
}

function json(res: http.ServerResponse, status: number, body: unknown): void {
  res.writeHead(status, { 'Content-Type': 'application/json' })
  res.end(JSON.stringify(body))
}

// ── POST /followup — queue one send into the session's dsh inbox: the
// request returns `accepted` with the dsh message id; the turn runs when dsh
// claims it, and its frames flow on /ws/events (map.ts's mints through the
// standing channel, the claim and turn-lifecycle frames from
// session-agents.ts). A busy session queues — it is never refused.
export async function followup(
  ctx: Context, map: SessionMap, tap: SessionEventTap,
  channel: EventsChannel | null,
  req: http.IncomingMessage, res: http.ServerResponse,
): Promise<void> {
  if (!authorized(req)) {
    res.writeHead(401).end('unauthorized')
    return
  }
  if (!channel) {
    // No silent degradation: without the standing channel the driver-owned
    // turn has NO delivery path — refuse explicitly rather than run a turn
    // whose frames reach nobody.
    res.writeHead(503).end('event channel unavailable')
    return
  }
  const body = JSON.parse(await readBody(req)) as Record<string, any>
  let drive: Awaited<ReturnType<typeof buildTurnPrep>>
  try {
    drive = await buildTurnPrep(ctx, map, body)
  } catch (err) {
    if (!(err instanceof TurnConfigError)) throw err
    // Nothing is queued: the reason goes back to the caller, who toasts it.
    console.error(`[lore-driver] turn refused: ${err.message}`)
    json(res, 422, { detail: err.message })
    return
  }
  const { dshId, loreId } = drive
  const messageId = await enqueueFollowup(
    agentDeps(ctx, tap, channel), dshId, drive.agentOptions, drive.prep, drive.buildUserContent)
  json(res, 200, {
    accepted: true, dsh_session_id: dshId, message_id: messageId, lore_session_id: loreId,
  })
}

/** The request's `session_id` resolved to its dsh id, or null after a 422. */
function sessionIdOf(
  map: SessionMap, raw: unknown, res: http.ServerResponse,
): string | null {
  const loreId = typeof raw === 'string' ? raw : ''
  if (!loreId) {
    res.writeHead(422).end('session_id is required')
    return null
  }
  return map.get(loreId)
}

// ── POST /stop — cancel the session's running turn through the ONE cancel
// arm (stopSession). `return_queue: true` (the person's Stop) also empties
// the inbox and answers its messages as `returned`; otherwise the queue stays
// parked and the next send starts it. Idempotent: nothing running answers
// {stopped:false}.
export async function stop(
  map: SessionMap, req: http.IncomingMessage, res: http.ServerResponse,
): Promise<void> {
  if (!authorized(req)) {
    res.writeHead(401).end('unauthorized')
    return
  }
  const body = JSON.parse(await readBody(req)) as { session_id?: unknown; return_queue?: unknown }
  const dshId = sessionIdOf(map, body.session_id, res)
  if (dshId === null) return
  json(res, 200, { ...stopSession(dshId, body.return_queue === true), session_id: body.session_id })
}

// ── POST /inbox/discard — ✕ on a queued message. A message claimed in the
// meantime answers {removed:false} (200, not an error): its claim splice and
// its turn are the user's feedback.
export async function inboxDiscard(
  map: SessionMap, req: http.IncomingMessage, res: http.ServerResponse,
): Promise<void> {
  if (!authorized(req)) {
    res.writeHead(401).end('unauthorized')
    return
  }
  const body = JSON.parse(await readBody(req)) as { session_id?: unknown; message_id?: unknown }
  const dshId = sessionIdOf(map, body.session_id, res)
  if (dshId === null) return
  const messageId = typeof body.message_id === 'string' ? body.message_id : ''
  if (!messageId) {
    res.writeHead(422).end('message_id is required')
    return
  }
  json(res, 200, { removed: await discardQueued(dshId, messageId) })
}

// ── GET /session-status?session_id= — the live agent's status and its
// next-turn queue with the seq the snapshot includes (no agent ⇒ idle,
// empty): the reload's open-turn mark and queue seed.
export async function sessionStatusRoute(
  map: SessionMap, req: http.IncomingMessage, res: http.ServerResponse,
): Promise<void> {
  if (!authorized(req)) {
    res.writeHead(401).end('unauthorized')
    return
  }
  const query = new URL(req.url ?? '/', 'http://lore-driver')
  const dshId = sessionIdOf(map, query.searchParams.get('session_id'), res)
  if (dshId === null) return
  json(res, 200, sessionStatus(dshId))
}

// ── POST /running-sessions {session_ids} — which of these chats have a turn
// RUNNING (dsh's agent status, the same read as /session-status): the chat
// list's 'working' mark after a reload. Answers the lore ids it was given.
export async function runningSessionsRoute(
  map: SessionMap, req: http.IncomingMessage, res: http.ServerResponse,
): Promise<void> {
  if (!authorized(req)) {
    res.writeHead(401).end('unauthorized')
    return
  }
  const body = JSON.parse(await readBody(req)) as { session_ids?: unknown }
  if (!Array.isArray(body.session_ids)) {
    res.writeHead(422).end('session_ids must be a list')
    return
  }
  const ids = body.session_ids.filter((id): id is string => typeof id === 'string' && id !== '')
  json(res, 200, { running: ids.filter(id => sessionAgentLive(map.get(id))) })
}
