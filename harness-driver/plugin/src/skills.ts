/**
 * The skills half — the lore-skills provider + the served-toolset filter.
 *
 * # SYSTEM: harness-driver (skills half). dsh's skill/* IS the skill
 *   vocabulary: the
 *   registry (`ctx.skills`) owns discovery, tool-skill publishes the durable
 *   catalog and serves the model-facing `skill` loader, and THIS module feeds
 *   Lore's per-turn payload skills into that machinery as a provider whose
 *   bodies are already in memory.
 *
 * # ONE PARSER: the backend
 *   ships the skill DOCUMENTS raw (the lookup — project heads, instance rows,
 *   the shipped files, the admin-disabled names) and parses NOTHING; the
 *   frontmatter parse + validation live HERE, against the pinned harness. The
 *   name grammar is the library's own `isSkillName` (@deepseek-ai/dsh-skill —
 *   the same grammar dsh-skill-filesystem enforces on disk skills); the
 *   frontmatter split mirrors that package's parseFrontmatter (module-local
 *   there, so the ~15-line adapter repeats the FILE FORMAT, not the
 *   validation rules — the rules have exactly one source, the library
 *   import). Catalog assembly is also ours: the overlay (project > instance
 *   > shipped — a copy shadows the layer below by name), the admin off-switch
 *   (a disabled instance row served as a NAME suppresses the shipped skill it
 *   names) and the served-toolset gate (a skill whose whole pack is unserved
 *   is not advertised) all need parsed
 *   names, so they run here, post-parse.
 *
 * # The tool list is FIXED for a chat's life, so a skill load keeps the prompt
 *   cache: every served tool is listed and callable from the first step, the
 *   tools of skills that are not preloaded in a SHORT form (shortenTools);
 *   loading the skill delivers the full text with its body (toolSpecsSection).
 *   Activation bounds only what a delegated child inherits (restrictDenyNames).
 *   It is detected from the dsh session log itself (the `skill` tool/call +
 *   tool/result rows ARE the persisted activation — the plugin's `registered`
 *   map is a process-lifetime union and would leak activation across sessions
 *   and lose it on restart).
 *
 * Pure: no ctx, no http — everything here is a function of its arguments.
 */

import { isSkillName, type SkillCandidate, type SkillDefinition, type SkillProvider } from '@deepseek-ai/dsh-skill'
// js-yaml, not the `yaml` lib dsh-skill-filesystem uses: pnpm does not hoist
// `yaml` to the workspace root, so it does not resolve from /dsh/lore-driver
// (build-time tests AND runtime). The split only needs tolerant object/array
// discrimination of skill frontmatter (name/description/tools — no tags, no
// anchors in practice); the name GRAMMAR — the rule that matters — comes from
// the library import above, not from this module.
import jsYaml from 'js-yaml'

/** One RAW skill document from the turn payload (backend lookup — no parse). */
export interface SkillDocWire {
  location: string
  content: string
  child_docs: { id: string; title: string }[]
}

/** The payload's skills field: the raw lookup the backend walked this turn.
 * `instance` / `instance_tombstones` (the instance-settings admin layer) are
 * optional only for pre-instance payloads — the backend sends both. */
export interface SkillCatalogWire {
  project: SkillDocWire[]
  instance?: SkillDocWire[]
  shipped: SkillDocWire[]
  instance_tombstones?: string[]
}

/** One catalog-resolved skill: parsed metadata + the in-memory body the
 * `skill` loader serves (no Tool-API round trip — the body rode the same
 * snapshot that built the catalog, so a stale-index race cannot exist). */
export interface ResolvedSkill {
  name: string
  description: string
  tools: string[]
  location: string
  body: string
  child_docs: { id: string; title: string }[]
}

/** dsh's model-facing skill loader tool — the activation surface. */
export const SKILL_TOOL = 'skill'

/** The provider name this module registers under (Lore document skills). */
export const LORE_SKILL_PROVIDER = 'lore-skills'

/**
 * Parse one raw skill document's frontmatter. Mirrors
 * dsh-skill-filesystem's parseFrontmatter tolerance: the first line must be
 * exactly `---`, closed by a lone `---` line; the YAML must parse to a plain
 * object. `name` is required and must pass the library's grammar
 * (`isSkillName` — kebab-case, the SAME check dsh applies to on-disk skills);
 * `description` is required (trimmed, non-empty). `tools` is Lore's
 * app-extension (which tool pack the skill activates): coerced to a list of
 * non-empty strings, anything else = no pack. Returns null when the document
 * is not a skill.
 */
type ParsedSkillDoc = { name: string; description: string; tools: string[]; body: string }

export function parseSkillDoc(content: string): ParsedSkillDoc | null {
  const r = parseSkillDocOrReason(content)
  return typeof r === 'string' ? null : r
}

/** The parse, or why the doc is not a skill (the string the drop log prints). */
function parseSkillDocOrReason(content: string): ParsedSkillDoc | string {
  const raw = String(content ?? '')
  const firstLineEnd = raw.indexOf('\n')
  if (firstLineEnd < 0 || raw.slice(0, firstLineEnd).replace(/\r$/, '') !== '---') return 'no frontmatter'
  let yamlStart = firstLineEnd + 1
  let yamlEnd = -1
  let bodyStart = -1
  while (yamlStart <= raw.length) {
    const nextNewline = raw.indexOf('\n', yamlStart)
    const lineEnd = nextNewline < 0 ? raw.length : nextNewline
    if (raw.slice(yamlStart, lineEnd).replace(/\r$/, '') === '---') {
      yamlEnd = yamlStart
      bodyStart = nextNewline < 0 ? raw.length : nextNewline + 1
      break
    }
    if (nextNewline < 0) return 'no frontmatter'
    yamlStart = nextNewline + 1
  }
  if (yamlEnd < 0) return 'no frontmatter'
  const body = raw.slice(bodyStart).trim()
  let data: unknown
  try {
    data = jsYaml.load(raw.slice(firstLineEnd + 1, yamlEnd))
  } catch (err) {
    // js-yaml's message carries a multi-line code frame; the log line wants
    // one line — the error's own reason, else the message's first line.
    const reason = (err as { reason?: unknown })?.reason
    return `YAML error: ${typeof reason === 'string' && reason
      ? reason : String(err).split('\n')[0]}`
  }
  if (typeof data !== 'object' || data === null || Array.isArray(data)) return 'frontmatter is not a mapping'
  const fm = data as Record<string, unknown>
  const name = fm.name
  const description = fm.description
  if (typeof name !== 'string' || !name || !isSkillName(name)) return `bad name: ${JSON.stringify(name)}`
  if (typeof description !== 'string' || !description.trim()) return 'empty description'
  const rawTools = fm.tools
  const tools = Array.isArray(rawTools)
    ? rawTools.filter((t): t is string => typeof t === 'string' && !!t)
    : []
  return { name, description: description.trim(), tools, body }
}

/**
 * Parse one wire layer into resolved skills, skipping unparseable documents.
 * The layer loops (project, instance, shipped) were the same nine lines; the
 * shipped caller keeps ITS skip predicate (name already taken / admin-disabled)
 * at the call site — it filters the parsed result, not the parse.
 */
function parseLayer(docs: SkillDocWire[] | undefined): ResolvedSkill[] {
  const out: ResolvedSkill[] = []
  for (const doc of docs ?? []) {
    const parsed = parseSkillDocOrReason(doc?.content)
    if (typeof parsed === 'string') {
      console.error(`[lore-skills] skill doc dropped (${String(doc?.location ?? '')}): ${parsed}`)
      continue
    }
    out.push({
      name: parsed.name, description: parsed.description, tools: parsed.tools,
      location: String(doc.location ?? ''), body: parsed.body,
      child_docs: Array.isArray(doc.child_docs) ? doc.child_docs : [],
    })
  }
  return out
}

/**
 * The catalog: parse the payload's raw lookup, then apply — in this order —
 * the overlay (project > instance > shipped: a copy shadows the layer below
 * by name ENTIRELY — head + pack), the admin off-switch (a disabled instance
 * row's NAME suppresses the shipped skill it names) and the served-toolset
 * gate (a skill with a non-empty pack is advertised only when at least one
 * member is served — an EMPTY pack is a
 * prose-only skill and is always relevant). Project skills first in subtree
 * order, then surviving instance skills in row order, then surviving shipped
 * skills in file order.
 *
 * INVARIANT(off-switch): a shipped or admin skill cannot be turned off per
 * project — it is off for everyone (the admin disabled it: a disabled
 * instance_skills row, served as a NAME) or for no one. A skill none of whose
 * tools is served is not advertised (the served gate below). A DELETED
 * document in a project's Skills folder suppresses nothing; a LIVE one with
 * the same name overrides the skill in that project (the overlay).
 * Why: a deleted document is invisible — it sits in the project trash, no UI
 * names it, and the admin page says the skill is enabled.
 */
export function resolveSkillCatalog(
  wire: SkillCatalogWire, servedNames: Set<string>,
): ResolvedSkill[] {
  const project = parseLayer(wire.project)
  const instance = parseLayer(wire.instance)
  const instanceTombstoneNames = new Set<string>(
    (wire.instance_tombstones ?? [])
      .map((n) => String(n ?? ''))
      .filter(Boolean),
  )
  const out = [...project]
  const takenNames = new Set(project.map((s) => s.name))
  for (const skill of instance) {
    if (takenNames.has(skill.name)) continue
    out.push(skill)
    takenNames.add(skill.name)
  }
  for (const skill of parseLayer(wire.shipped)) {
    if (
      takenNames.has(skill.name)
      || instanceTombstoneNames.has(skill.name)
    ) continue
    out.push(skill)
  }
  // WHY `some`, not `every`: a pack stays advertised while ANY of its tools is
  // served — with web search `off` the web-search/deep-research packs still
  // reach the model through sandbox_bash (curl). Web access in some form is the
  // baseline the operator expects, so a partial pack beats a hidden one.
  return out.filter((s) => !s.tools.length || s.tools.some((t) => servedNames.has(t)))
}

/**
 * The pack tools of the HIDDEN skills that NO visible skill also lists —
 * withheld from the served set, so they are neither core nor callable.
 * One rule for every reason a skill can be absent from the catalog: the
 * admin disabled it (disabledPackTools) or the persona hides it
 * (splitVisibleSkills).
 *
 * INVARIANT(security): an absent skill's tools are not callable — the caller
 * removes these names from the served set before core/active/deny.
 * Why: dropping only the skill from the catalog lands its pack tools in the
 * always-active core (core = served minus the VISIBLE packs), so "hidden"
 * would expose more than "visible"; hidden means the agent neither sees nor
 * uses the tools. A tool another visible skill also lists stays: it is reached
 * through that skill, and its instructions travel with it.
 */
export function withheldPackTools(
  hidden: readonly ResolvedSkill[], visible: readonly ResolvedSkill[],
): Set<string> {
  const visibleTools = new Set(visible.flatMap((s) => s.tools))
  const out = new Set<string>()
  for (const s of hidden) {
    for (const t of s.tools ?? []) if (!visibleTools.has(t)) out.add(t)
  }
  return out
}

/**
 * The pack tools of the admin-disabled SHIPPED skills that NO resolved
 * (enabled) skill also lists — withheld from the served set (the rule and
 * its INVARIANT live in withheldPackTools). Only shipped skills are
 * covered: a disabled instance-only skill never reaches the wire, so its
 * exclusive tools are not withheld here. A tombstone names a shipped skill; a
 * live project or instance copy of the same name overrides it (the overlay)
 * and disables nothing.
 */
export function disabledPackTools(
  wire: SkillCatalogWire, skills: ResolvedSkill[],
): Set<string> {
  const tombstones = new Set((wire.instance_tombstones ?? []).map((n) => String(n ?? '')))
  const enabled = new Set(skills.map((s) => s.name))
  const disabled: ResolvedSkill[] = []
  for (const doc of wire.shipped ?? []) {
    const parsed = parseSkillDoc(doc?.content)
    if (!parsed || !tombstones.has(parsed.name) || enabled.has(parsed.name)) continue
    disabled.push({ ...parsed, location: String(doc.location ?? ''), child_docs: [] })
  }
  return withheldPackTools(disabled, skills)
}

/**
 * One entry of the persona's `skills` / `allow` / `deny` lists (the payload's
 * `preload_skills`, `skill_allow`, `skill_deny`): an exact skill name, or a
 * PREFIX mask written with a TRAILING `*` — `main-*` names every skill whose
 * name starts with `main-`, and `*` alone names every skill. Nothing else is
 * a mask: `a*b` is a (non-matching) name.
 *
 * WHY the backend carries the same rule for ONE name
 * (backend/persona_settings.py skill_entry_matches): the plugin owns the
 * catalog, so masks expand only here — but chat-recall's memory gate has to
 * be decided before the turn leaves. The two agree; change both.
 */
export function skillEntryMatches(name: string, entry: string): boolean {
  return entry.endsWith('*') ? name.startsWith(entry.slice(0, -1)) : name === entry
}

/** The payload's `skill_allow` / `skill_deny`: non-empty strings, deduplicated
 * in order. Anything else degrades to [] — a malformed field is no reason to
 * fail a turn. */
export function parseSkillEntries(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  const entries = value.filter((s): s is string => typeof s === 'string' && s !== '')
  return [...new Set(entries)]
}

/** A catalog skill the persona hides, and why: `deny <entry>` (the entry that
 * named it) or `outside allow`. */
export interface HiddenSkill { skill: ResolvedSkill; reason: string }

/**
 * The persona's VISIBLE set — ONE set drives everything the turn does with a
 * skill: the catalog the provider lists (so the model cannot load the rest),
 * the preloads, the restored activations and the withheld pack tools.
 *
 * Visible = (allow absent ? the whole catalog : names matching allow) minus
 * names matching deny. Precedence, one order for every name:
 * deny > allow > skills — a name that matches both an allow and a deny entry,
 * by exact name or by mask, is hidden: a ban always beats a permission.
 * `skills` (the preloads) never widens the visible set — a preload outside it
 * is skipped (resolvePreloads logs why).
 *
 * # ARCH: masks expand HERE, against the RESOLVED catalog — the backend sends
 * the raw lists and parses no skill document (agent_config.py
 * build_prompt_and_skill_docs). Why: which skills exist is known only after
 * the overlay, the admin off-switch and the served gate ran, and all three
 * run on the pinned harness's grammar in this module.
 */
export function splitVisibleSkills(
  skills: readonly ResolvedSkill[], allow: readonly string[], deny: readonly string[],
): { visible: ResolvedSkill[]; hidden: HiddenSkill[] } {
  const visible: ResolvedSkill[] = []
  const hidden: HiddenSkill[] = []
  for (const skill of skills) {
    const ban = deny.find((entry) => skillEntryMatches(skill.name, entry))
    if (ban !== undefined) {
      hidden.push({ skill, reason: `deny ${ban}` })
    } else if (allow.length && !allow.some((entry) => skillEntryMatches(skill.name, entry))) {
      hidden.push({ skill, reason: 'outside allow' })
    } else {
      visible.push(skill)
    }
  }
  return { visible, hidden }
}

/**
 * A skill FILE is a child whose title is a relative path under `scripts/` or
 * `references/` (the grammar of backend models.SKILL_FILE_PATH_RE — the
 * Agent Skills bundle layout). The loader runs in the plugin, which has no
 * SFTP, so the body can only SAY where the files are: `## Files` lists them
 * and one fixed sentence names the tool that materializes them.
 */
export const SKILL_FILE_TITLE_RE = /^(scripts|references)\/[A-Za-z0-9_.-]+(\/[A-Za-z0-9_.-]+)?$/
export const SKILL_FILES_SENTENCE =
  'Files of this skill — materialized by `sandbox_fetch_skill` (pass this ' +
  'skill\'s name); the result names the directory; run from there:'

/**
 * The body the `skill` loader serves: the head body — plus, for a
 * folder-shaped skill, the child index (each material document's title + id,
 * so the model can read_document the ones the head references) and the
 * `## Files` listing for path-titled children — wrapped in
 * the `<skill name location>` directive block. Byte-identical to the deleted
 * Python frame_skill_body/render_skill_body pair: a skill body is
 * INSTRUCTIONS, and the directive block keeps the content framed as
 * authoritative inside dsh's own <skill_content> rendering.
 */
export function frameSkillBody(skill: ResolvedSkill): string {
  let body = skill.body
  const files = skill.child_docs.filter((c) => SKILL_FILE_TITLE_RE.test(c.title || ''))
  const material = skill.child_docs.filter((c) => !SKILL_FILE_TITLE_RE.test(c.title || ''))
  if (material.length) {
    const listing = material
      .map((c) => `- ${c.title || c.id} (${c.id})`)
      .join('\n')
    body = `${body}\n\n## Material\n\nChild documents of this skill — ` +
      `read_document them by id as the instructions above direct:\n${listing}`
  }
  if (files.length) {
    const listing = files.map((c) => `- ${c.title}`).join('\n')
    body = `${body}\n\n## Files\n\n${SKILL_FILES_SENTENCE}\n${listing}`
  }
  return `<skill name="${skill.name}" location="${skill.location}">\n\n${body}\n</skill>`
}

/**
 * The lore-skills provider: the resolved catalog is the payload; the body of
 * each skill is already in memory (it rode the same snapshot that built the
 * catalog — there is no fetch and therefore nothing to propagate or drop on
 * the load path). `get` resolves undefined only for a name outside the
 * catalog (dsh refuses those driver-side anyway) or an empty body.
 */
export function loreSkillProvider(skills: ResolvedSkill[]): SkillProvider {
  const byName = new Map(skills.map((s) => [s.name, s]))
  return {
    name: LORE_SKILL_PROVIDER,
    async list() {
      return skills.map((s) => ({
        name: s.name,
        description: s.description,
        invocation: { modelInvocable: true, userInvocable: true },
        source: 'project',
        provider: LORE_SKILL_PROVIDER,
        rank: 250,
        locator: s.location,
      })) satisfies SkillCandidate[]
    },
    async get(candidate) {
      const skill = byName.get(candidate.name)
      if (!skill) return undefined
      const content = frameSkillBody(skill)
      if (content === '') return undefined
      return {
        name: skill.name,
        description: skill.description,
        invocation: { modelInvocable: true, userInvocable: true },
        source: 'project',
        provider: LORE_SKILL_PROVIDER,
        content,
      } satisfies SkillDefinition
    },
  }
}

/** The harness's own search tool (dsh tool-web) — never in the backend payload. */
export const WEB_SEARCH_TOOL = 'web_search'

/**
 * The names the catalog's served gate counts: the payload's tools plus
 * `web_search`, ALWAYS — the tool has no off state (it is always offered to
 * the model; a provider without a key fails its calls loudly).
 * WHY a separate set, not a wider `servedNames`: web_search is not a
 * registered proxy, so the restriction can neither deny nor grant it — it is
 * always callable. Folding it into core/active would log it as pruned while
 * the model can still call it.
 */
export function catalogServedNames(servedNames: Set<string>): Set<string> {
  return new Set([...servedNames, WEB_SEARCH_TOOL])
}

/** The always-active CORE set: every served tool EXCEPT the union of all
 * SERVED skill pack tools (an unserved pack tool is not pruned — it is not
 * served anyway). Order-preserving.
 *
 * Empty BY DESIGN: every Lore tool belongs to a skill — the document tools to
 * the shipped `main-*` skills, preloaded by default (backend/agent_skills.py
 * ARCH). The `active tools resolved` log counts `core`, and anything above 0
 * is a served tool whose instructions travel nowhere: callable from the first
 * step, taught by its description alone. */
export function computeCoreTools(servedNames: Set<string>, skills: ResolvedSkill[]): string[] {
  const packNames = new Set<string>()
  for (const s of skills) {
    for (const t of s.tools ?? []) {
      if (servedNames.has(t)) packNames.add(t)
    }
  }
  return [...servedNames].filter((n) => !packNames.has(n))
}

/**
 * The ACTIVE set — ONE formula for both consumers (the turn's active-tools
 * log and the delegated child's deny-set): the core plus every ACTIVATED skill's pack
 * tools, clipped to the SERVED names. The dsh `skill` loader needs no forcing
 * here: it is a harness-native tool, never a registered proxy, so the deny
 * list (registered ∖ active) cannot touch it.
 */
export function computeActiveTools(
  servedNames: Set<string>, skills: ResolvedSkill[], activated: Set<string>,
): string[] {
  const active = new Set(computeCoreTools(servedNames, skills))
  for (const s of skills) {
    if (!activated.has(s.name)) continue
    for (const t of s.tools ?? []) active.add(t)
  }
  return [...active].filter((n) => servedNames.has(n))
}

/**
 * A delegated CHILD's deny list — the EXACT complement of its parent's
 * active set in `registered`, nothing hand-rolled beside it: denying
 * SUBTRACTS, so an activated skill's pack tools leave the deny-set even while
 * an INACTIVE skill still lists them (three shipped packs share
 * `sandbox_bash`; unioning the inactive packs kept it denied after one
 * activation). Unregistered names stay out (restrict fails loud on unknowns,
 * so config drift must be pre-filtered rather than kill the turn), and
 * unserved-but-registered proxies land here because the active set is
 * served-clipped — a name this turn never served is never active, whatever
 * `registered` (a process-lifetime union across sessions) still carries.
 *
 * A driving session's own list is `unservedNames`: sharing that one would hand
 * every child the packs its parent never loaded.
 *
 * Sorted for deterministic logs.
 */
export function restrictDenyNames(
  registered: Set<string>, served: Set<string>, skills: ResolvedSkill[],
  activated: Set<string>,
): string[] {
  const active = new Set(computeActiveTools(served, skills, activated))
  return [...registered].filter((n) => !active.has(n)).sort()
}

/**
 * A driving session's scoped `tools.restrict({deny})` list. A pack that is
 * not loaded yet is NOT here: the model could always lift that itself.
 *
 * INVARIANT(security): a session denies every registered tool this turn does
 * not serve: deny = registered ∖ served.
 * Why: `tools.restrict` hides a tool from the prompt AND rejects its
 * execution, and `served` already excludes the packs of admin-disabled and
 * persona-hidden skills — this list is what enforces both.
 */
export function unservedNames(registered: Set<string>, served: Set<string>): string[] {
  return [...registered].filter((n) => !served.has(n)).sort()
}

/**
 * The tools shown in the short form → EVERY skill listing each: the served
 * pack tools minus those of the preloaded skills.
 * WHY preloads and never the activated set: that one grows on a skill load,
 * and the tool list must not move with it.
 */
export function shortToolSkills(
  served: Set<string>, skills: ResolvedSkill[], preloads: ResolvedSkill[],
): Map<string, string[]> {
  const full = new Set(preloads.flatMap((s) => s.tools ?? []))
  const out = new Map<string, string[]>()
  for (const s of skills) {
    for (const t of new Set(s.tools ?? [])) {
      if (served.has(t) && !full.has(t)) out.set(t, [...(out.get(t) ?? []), s.name])
    }
  }
  return out
}

const SHORT_DESCRIPTION_CHARS = 60

/** A JSON schema without its prose. A PROPERTY named `description` stays: its
 * value is a schema, not a string. */
function withoutDescriptions(schema: unknown): unknown {
  if (Array.isArray(schema)) return schema.map(withoutDescriptions)
  if (schema === null || typeof schema !== 'object') return schema
  return Object.fromEntries(Object.entries(schema)
    .filter(([key, value]) => !(key === 'description' && typeof value === 'string'))
    .map(([key, value]) => [key, withoutDescriptions(value)]))
}

/**
 * The model-facing definitions with every mapped tool in its short form: the
 * start of its description, the skills that explain it, and its parameters
 * without their prose. Pure; unmapped tools pass through.
 * WHY the parameter names and types stay: given an open `{"type":"object"}`
 * the local models answer with empty arguments even right after reading the
 * full definition in a loaded skill.
 */
export function shortenTools<T extends { name: string; description: string; parameters: unknown }>(
  tools: readonly T[], short: ReadonlyMap<string, readonly string[]>,
): T[] {
  return tools.map((tool) => {
    const owners = short.get(tool.name)?.map((n) => `\`${n}\``)
    if (!owners?.length) return tool
    const text = tool.description.replace(/\s+/g, ' ').trim()
    const head = text.length <= SHORT_DESCRIPTION_CHARS
      ? text : `${text.slice(0, SHORT_DESCRIPTION_CHARS + 1).replace(/\s\S*$/, '').slice(0, SHORT_DESCRIPTION_CHARS)}…`
    const load = owners.length === 1
      ? `Load skill ${owners[0]} first: it describes the arguments.`
      : `Load ${owners.slice(0, -1).join(', ')} or ${owners.at(-1)} first: it describes the arguments.`
    return {
      ...tool, description: `${head} ${load}`, parameters: withoutDescriptions(tool.parameters),
    } as T
  })
}

/** The full definitions of a loaded skill's short tools, appended to its body
 * ('' = none). */
export function toolSpecsSection(
  definitions: readonly { name: string; description: string; parameters: unknown }[],
): string {
  if (!definitions.length) return ''
  const specs = definitions.map((d) =>
    `### ${d.name}\n\n${d.description}\n\nParameters: ${JSON.stringify(d.parameters)}`)
  return `\n\n## Tools of this skill\n\n${specs.join('\n\n')}`
}

/** A tool/call event's skill-load identity, or null. `arguments` is the
 * lossless-JSON STRING dsh carries; a malformed payload yields null (never
 * a crash on model output). */
export function skillLoadCallName(ev: any): { callId: string; name: string } | null {
  if (ev?.type !== 'tool/call' || ev.data?.name !== SKILL_TOOL) return null
  const callId = String(ev.data.callId ?? '')
  if (!callId) return null
  try {
    const args = JSON.parse(String(ev.data.arguments ?? '{}')) as Record<string, unknown>
    const name = typeof args?.name === 'string' ? args.name : ''
    return name ? { callId, name } : null
  } catch {
    return null
  }
}

/**
 * Resolve a tool/result event against the pending skill loads.
 *
 * SUCCESS = the body was delivered: dsh's `skill` tool renders the loaded
 * definition as the result's text, so a non-empty text on a non-error result
 * IS the delivery (a failed load lands as an error result — no activation:
 * tools visible with no instructions is a divergence, not a gift). The
 * pending entry is CONSUMED either way, so a late duplicate result cannot
 * double-activate.
 */
export function skillLoadResultName(ev: any, pending: Map<string, string>): string | null {
  if (ev?.type !== 'tool/result') return null
  const message = ev?.data?.message
  // WHY: dsh session format v4 only — the pin never rolls back, so no reader for an older shape exists; a shape change is fixed forward here.
  // The result is a FLAT tool message (role 'tool'): callId on its typed
  // source, isError on the message, the text directly in the blocks.
  const callId = String(message?.source?.callId ?? '')
  if (!callId || !pending.has(callId)) return null
  const name = pending.get(callId)!
  pending.delete(callId)
  if (message?.isError) return null
  const blocks: any[] = Array.isArray(message?.content) ? message.content : []
  const text = blocks
    .map((b: any) => (b?.type === 'text' ? String(b.text ?? '') : ''))
    .join('')
  return text ? name : null
}

/** Restore the session's activated skill names from its event log: every
 * `skill` load round-trip that DELIVERED a body, intersected with the CURRENT
 * payload's skills (a skill document deleted mid-session drops out — the
 * restored set is a function of the live catalog, not a stale memory). */
export function restoreActivatedSkills(events: any[], payloadSkills: ResolvedSkill[]): Set<string> {
  const payloadNames = new Set(payloadSkills.map((s) => s.name))
  const pending = new Map<string, string>()
  const activated = new Set<string>()
  for (const ev of Array.isArray(events) ? events : []) {
    const call = skillLoadCallName(ev)
    if (call) {
      pending.set(call.callId, call.name)
      continue
    }
    const name = skillLoadResultName(ev, pending)
    if (name && payloadNames.has(name)) activated.add(name)
  }
  return activated
}

/** The served/core/active delta the turn logs:
 * served-minus-active IS the activation
 * mechanism's observable — the cheapest permanent proof the backend served
 * the pack. */
export function skillsDelta(
  served: Set<string>, core: string[], active: string[],
): { served: number; core: number; active: number; pruned: string[] } {
  return {
    served: served.size,
    core: core.length,
    active: active.length,
    pruned: [...served].filter((n) => !active.includes(n)).sort(),
  }
}

/**
 * Normalize the lore-turn prompt section's text (string or block list). The
 * skills index concatenation is GONE: dsh's tool-skill publishes
 * the durable catalog as its own session message — the handed-over prompt is
 * the COMPLETE section, verbatim.
 */
export function assembleTurnPrompt(systemPrompt: unknown): string {
  if (typeof systemPrompt === 'string') return systemPrompt
  if (Array.isArray(systemPrompt)) {
    return systemPrompt
      .map((b: any) => (typeof b === 'string' ? b : b?.type === 'text' ? String(b.text ?? '') : ''))
      .join('')
  }
  return ''
}
