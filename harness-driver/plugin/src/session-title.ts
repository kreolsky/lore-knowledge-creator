/**
 * The chat title provider — the ONE `ctx.sessionTitle` registration
 * (`lore-first-exchange`, dsh's first-prompt cadence) plus the trigger that
 * re-derives a chat's title once, after its first exchange.
 *
 * # ARCH: two moments, one provider, both decided from the session LOG.
 *   - A fresh chat's first human message schedules the automatic call (the
 *     dsh service's own first-prompt rule): the title appears right away,
 *     from the message alone — a bare «привет» is titled «Приветствие», and
 *     a message that states its own subject is named after it already.
 *   - …the Lore turn's close (session-agents.ts awaitTreeThenClose) asks
 *     `retitleAfterFirstExchange`, which calls `ctx.sessionTitle.refresh`
 *     exactly when the log shows ONE eligible human message followed by a
 *     completed answer. The answer is context the first-message title never
 *     had: a subject the first message under-describes — buried in a pasted
 *     log, or surfaced by the agent's tools — is named from the exchange.
 *     (A message that already states its subject yields a paraphrase; that
 *     is the price of one extra title call per chat, paid once.) Never for
 *     a seeded session (a Lore branch keeps the title it inherited) or a
 *     subagent child, never after a second message (two human messages),
 *     never for an aborted or failed first turn (no completed answer to
 *     name the subject by). Nothing lives in memory: a driver restart
 *     changes the decision not at all.
 *   `generate` reads the answer off the log itself, so one code path serves
 *   both moments: with the answer the input is the message + the answer;
 *   without it, the message alone (the automatic call runs before any
 *   answer exists).
 *
 * WHY a Lore provider at all: the dsh title service feeds a provider only
 * the human `user/message` texts, and both shipped providers are
 * human-message-only — nothing in dsh hands a titler the agent's answer.
 * Everything model-facing stays dsh's: execution goes through
 * `executeSessionTitleLlm` (route, bounds, cancellation, the logged
 * `session/title-llm-request` record); the system prompt and the output
 * reading are the first-prompt provider's, plus one line telling the model
 * the answer is context.
 *
 * A hand-set title is NOT guarded here: Lore's rename writes Surreal
 * directly and dsh never learns of it, so the dsh-side title is never
 * user-sourced and a dsh-side check would be dead code. The backend's write
 * guard (`title_user_set`, backend/driver/persistence.py) is the whole
 * guard: the refresh runs, and the revision is refused at the write and
 * then never relayed.
 */

import type { Context } from '@deepseek-ai/cordis'
import type { ContentBlock, LlmResolvedModelInfo, ReasoningEffortId } from '@deepseek-ai/dsh-llm'
import type { SessionEvent } from '@deepseek-ai/dsh-session'
import {
  normalizeSessionTitle,
  SessionTitleProviderId,
  type SessionTitleUserMessage,
} from '@deepseek-ai/dsh-session-title'
import {
  executeSessionTitleLlm,
  resolveSessionTitleLlmConfig,
  type ResolvedSessionTitleLlmConfig,
  type SessionTitleLlmResponse,
} from '@deepseek-ai/dsh-session-title-llm'
import { assertNever } from '@deepseek-ai/dsh-util-values'

export const TITLE_PROVIDER_ID = 'lore-first-exchange'

// ── The provider's LLM policy: fixed, not configuration ── nothing in an
// admin panel varies it, and a composition row would only be a second home.
const TARGET_WORDS = 5
const TARGET_CJK_CHARACTERS = 10
export const TITLE_MAX_INPUT_BYTES = 4096
// WHY 2048 and not a title's worth of tokens: the cap counts a reasoning
// model's thinking too — 64 left a reasoning title model no room to reach
// the title text (finish max-tokens). A ceiling against runaway output, not
// a length target: the prompt keeps titles short.
const MAX_OUTPUT_TOKENS = 2048
const TIMEOUT_MS = 60000

/** The route the next title call rides: `{provider, model}` while the turn
 * names a title model, null while none is — the call then rides the session's
 * own logged route (the dsh executor's fallback). Per-turn state by design,
 * exactly as the config-editor edit it replaces was: set before every
 * followup (turn.ts buildUserContent), read by whichever title call comes
 * next — the automatic one during the first turn, the re-derived one after. */
let titleRoute: { readonly provider: string; readonly model: string } | null = null

/** Apply the turn's title model (payload `title_model` — admin
 * CHAT_TITLE_MODEL, else the backend's CHAT_MODEL): the pair while one is
 * named, none while it is empty. `provider` names the TITLE model's own
 * route (ROUTE_BY_API — an anthropic-api title model rides `anthropic`). */
export function setTitleRoute(provider: string, model: string): void {
  titleRoute = model ? { provider, model } : null
}

function resolvedConfig(): ResolvedSessionTitleLlmConfig {
  return resolveSessionTitleLlmConfig({
    maxInputBytes: TITLE_MAX_INPUT_BYTES,
    maxOutputTokens: MAX_OUTPUT_TOKENS,
    timeoutMs: TIMEOUT_MS,
    ...(titleRoute ?? {}),
  })
}

// ── The log readers ──

/** The text blocks of a message content, joined — dsh's own join for an
 * eligible human message. */
function textOf(content: readonly ContentBlock[]): string {
  return content
    .filter((block): block is Extract<ContentBlock, { type: 'text' }> => block.type === 'text')
    .map((block) => block.text)
    .join('\n')
}

/** One eligible human message — dsh's own eligibility test (session-title's
 * `sessionTitleUserMessageOf`, private there): a `user/message` whose source
 * kind is `user` (not an injected context, a time ground or a child's
 * settlement notice) and whose text is not blank. */
function humanMessageOf(event: SessionEvent): SessionTitleUserMessage | undefined {
  if (event.type !== 'user/message' || event.data.source.kind !== 'user') return undefined
  const text = textOf(event.data.content)
  if (normalizeSessionTitle(text, Number.MAX_SAFE_INTEGER).length === 0) return undefined
  return { seq: event.seq, text }
}

/** The completed assistant text of one event, or undefined for anything
 * else: a tool-call step without text, an `assistant/attempt` that committed
 * no surface message, or an interrupted prefix (`interrupted: true` — a
 * cancelled stream's delivered partial text is not a completed answer). */
function answerTextOf(event: SessionEvent): string | undefined {
  if (event.type !== 'assistant/message' || event.data.interrupted === true) return undefined
  const text = textOf(event.data.message.content)
  return text.trim() === '' ? undefined : text
}

/** The first completed assistant text logged after `seq`, or null. */
export function firstAnswerAfter(
  events: readonly SessionEvent[], seq: SessionTitleUserMessage['seq'],
): string | null {
  for (const event of events) {
    if (event.seq <= seq) continue
    const text = answerTextOf(event)
    if (text !== undefined) return text
  }
  return null
}

/** The session facts the once-per-chat decision reads — a live dsh Session's
 * header and log (structural, so the tests drive the decision with bare
 * events). */
export interface TitleSession {
  readonly id: { toString(): string }
  readonly header: { readonly isSeeded: boolean; readonly origin?: string }
  snapshotEvents(): readonly SessionEvent[]
}

/** Whether this session's title is due for its one re-derivation: the dsh
 * service's own first-prompt predicate, verbatim — a seeded session (a Lore
 * branch, sessions.ts seedForkSessionCreate) and a subagent child are never
 * titled automatically — plus exactly ONE eligible human message (the second
 * turn has two and never re-titles) followed by a completed answer (an
 * aborted or failed first turn has none: a refresh would only repeat the
 * first-message title at the cost of a model call). */
export function firstExchangeDue(session: TitleSession): boolean {
  const { isSeeded, origin } = session.header
  if (isSeeded || origin === 'subagent') return false
  const events = session.snapshotEvents()
  let first: SessionTitleUserMessage | undefined
  let humans = 0
  for (const event of events) {
    const message = humanMessageOf(event)
    if (message === undefined) continue
    humans += 1
    first ??= message
  }
  return humans === 1 && first !== undefined && firstAnswerAfter(events, first.seq) !== null
}

/** The title seam the refresh talks to (ctx.sessionTitle; duck-typed for
 * tests). */
export interface SessionTitleSeam {
  refresh(session: unknown): Promise<unknown>
}

/**
 * Re-derive the chat title once, after its first exchange: `refresh(session)`
 * when the log says this is the moment (firstExchangeDue), nothing otherwise.
 * Never throws: the caller hands it the turn's close and moves on — a failure
 * (the title model down, an oversized message the executor refuses) is
 * logged with the session id and the chat keeps the title it already has.
 */
export async function retitleAfterFirstExchange(
  titles: SessionTitleSeam, session: TitleSession,
): Promise<void> {
  const id = String(session.id)
  try {
    if (!firstExchangeDue(session)) return
    await titles.refresh(session)
  } catch (err) {
    console.error(`[lore-title] re-title after the first exchange failed session=${id}:`, err)
  }
}

// ── The provider: prompt, framing, output reading ──

/** The system instruction — the first-prompt provider's, with the exchange
 * named when an answer rides along: the answer is CONTEXT, and the subject
 * the person is after is the title (a chat that opens with «привет, помоги
 * с VPS» must not be titled «Приветствие»). */
function systemPrompt(withAnswer: boolean): string {
  return [
    withAnswer
      ? 'Create a concise title for an AI chat session from the supplied human message and the assistant\'s answer to it.'
      : 'Create a concise title for an AI chat session from the supplied human messages.',
    'Return only the title on one line, **in plain text of natural language**, with no quotes, prefix, explanation, Markdown, XML, or terminal control codes. No code is allowed.',
    `Use the language of the ${withAnswer ? 'message' : 'messages'}.`,
    `Aim for about ${TARGET_WORDS} words in non-CJK languages or ${TARGET_CJK_CHARACTERS} CJK characters.`,
    ...(withAnswer
      ? ['The assistant\'s answer is context: name the subject the person is after, not a greeting or a pleasantry.']
      : []),
    'If the messages give little to name, still return a short best-effort title, such as Greeting, instead of explaining.',
  ].join('\n')
}

const ANSWER_FRAME = 'Generate the session title from this JSON object holding the human\'s message and the assistant\'s answer to it:\n'
const MESSAGES_FRAME = 'Generate the session title from this JSON array of human messages:\n'

function frameAnswer(first: SessionTitleUserMessage, answer: string): string {
  return ANSWER_FRAME + JSON.stringify({ message: first.text, answer })
}

/** Frame the messages as JSON so user text cannot break structural
 * delimiters — the first-prompt provider's framing, verbatim (the automatic
 * call's input). */
function frameMessages(messages: readonly SessionTitleUserMessage[]): string {
  return MESSAGES_FRAME + JSON.stringify(messages)
}

/**
 * The input for one title call: the message and the answer when both fit,
 * the answer cut from its end (its start kept) when they do not, the message
 * alone when no part of the answer fits. The person's message is never cut;
 * over budget alone, the executor's refusal stands exactly as it does for
 * the automatic call.
 *
 * WHY measured on the FRAMED string: JSON escaping lengthens quotes and
 * newlines, so a raw-text measure would pass an input the executor then
 * refuses (it refuses an oversized input instead of truncating). The cut
 * lands on a code-point boundary — `Array.from` splits code points, never a
 * surrogate pair — and the framed length is non-decreasing in the prefix
 * length, so a binary search finds the longest prefix that fits.
 */
export function fitInput(
  first: SessionTitleUserMessage, answer: string | null, maxInputBytes: number,
): string {
  if (answer === null) return frameMessages([first])
  const points = Array.from(answer)
  const framed = (k: number): string => frameAnswer(first, points.slice(0, k).join(''))
  const fits = (k: number): boolean => Buffer.byteLength(framed(k), 'utf8') <= maxInputBytes
  if (fits(points.length)) return framed(points.length)
  let low = 0
  let high = points.length - 1
  while (low < high) {
    const mid = Math.ceil((low + high) / 2)
    if (fits(mid)) low = mid
    else high = mid - 1
  }
  return low > 0 ? framed(low) : frameMessages([first])
}

/** Select the route's least supported reasoning effort for a title call. */
const selectReasoningEffort = (model: Readonly<LlmResolvedModelInfo>): ReasoningEffortId | undefined =>
  model.reasoning?.efforts[0]?.id

/** Asterisk emphasis wrapping a whole line, such as `**Title**`. */
const EMPHASIS_WRAPPER = /^(?<marker>\*{1,3})(?<inner>\S(?:.*\S)?)\k<marker>$/u

/**
 * Take the title from model output: the first non-empty line, without
 * asterisk emphasis that wraps that whole line. Models that disregard the
 * one-line instruction put the title first and commentary after it. A line
 * that is entirely `*` emphasis loses the marker pair even when the model
 * meant it literally; the inner-marker check keeps emphasis inside a longer
 * line, and the system instruction forbids Markdown.
 */
function titleFromOutput(text: string): string {
  const line = text.split(/\r?\n/u).map(item => item.trim()).find(item => item.length > 0) ?? ''
  const groups = EMPHASIS_WRAPPER.exec(line)?.groups
  const marker = groups?.['marker']
  const inner = groups?.['inner']
  return marker === undefined || inner === undefined || inner.includes(marker) ? line : inner
}

/** Reject terminal tool-call or max-token outcomes and derive one non-empty title from the text blocks. */
function titleFromResponse(response: SessionTitleLlmResponse): string {
  switch (response.finish.kind) {
    case 'stop':
      break
    case 'tool-calls':
      throw new Error('session-title-llm: title output must contain text only')
    case 'max-tokens':
      throw new Error('session-title-llm: title output reached maxOutputTokens')
    /* v8 ignore next -- closed SessionTitleLlmFinish union exhaustiveness guard */
    default: return assertNever(response.finish, 'SessionTitleLlmFinish')
  }
  if (response.blocks.some(block => block.type === 'tool-call')) {
    throw new Error('session-title-llm: title output must contain text only')
  }
  const text = response.blocks
    .filter((block): block is Extract<(typeof response.blocks)[number], { type: 'text' }> => block.type === 'text')
    .map(block => block.text)
    .join(' ')
  const title = normalizeSessionTitle(titleFromOutput(text), Number.MAX_SAFE_INTEGER)
  if (title.length === 0) throw new Error('session-title-llm: title model produced no text')
  return title
}

/**
 * Register the provider — once, at the plugin's apply. The dsh service
 * accepts exactly ONE provider, so dsh's own titler row stays disabled in
 * the composition: a mounted dsh row registers first and this throws.
 */
export function registerSessionTitle(ctx: Context): void {
  const titleProvider = SessionTitleProviderId(TITLE_PROVIDER_ID)
  ctx.sessionTitle.register({
    id: titleProvider,
    automatic: 'first-prompt',
    async generate(request) {
      const first = request.messages[0]
      if (first === undefined) throw new Error(`${TITLE_PROVIDER_ID}: one human message is required`)
      // The same log read the title service itself makes for `messages`
      // (session-title's get and runProvider): the answer is read where the
      // question already was.
      const answer = firstAnswerAfter(request.session.snapshotEvents(), first.seq)
      const response = await executeSessionTitleLlm(ctx, resolvedConfig(), request, titleProvider, {
        system: systemPrompt(answer !== null),
        input: fitInput(first, answer, TITLE_MAX_INPUT_BYTES),
        messageSeqs: [first.seq],
        selectReasoningEffort,
      })
      return {
        title: titleFromResponse(response),
        messageSeqs: [first.seq],
        model: response.model,
      }
    },
  })
}
