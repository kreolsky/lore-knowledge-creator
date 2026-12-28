/**
 * Pure replay projection: a session's dsh event log → per-turn frame lists.
 *
 * # SYSTEM: harness-driver (replay half) — the RELOAD input of the one
 *   projection. The frames this returns are the SAME frames the live
 *   channel delivers (map.ts's verbatim `dsh_event` relay + the
 *   `lore/verdict-ask` and `lore/halt` mints), grouped by turn, so a reload
 *   and the live stream agree by
 *   construction rather than by two synchronized copies of the timeline.
 *   One declared addition: for a session with no registered driver-owned
 *   turn, every closed turn's frames end with the transport terminal
 *   `turn_closed` (see projectSessionEntries's `terminals`) — the live
 *   channel pushes the same fact best-effort and unsequenced, and only the
 *   replay can recover its loss.
 *   PURE — no ctx, no http (test/entries.test.ts).
 *
 * # ARCH: ONE projection over ONE log per call. /session-entries replays
 *   the DRIVING session's log; /child-entries (sessions.ts childEntries)
 *   replays a subagent child's OWN log through this same function, into a
 *   frame list in the child's own seq space. The driving log records its
 *   children (`subagent/catalog` facts, data.childId), so a child is
 *   addressable; its frames are never grafted onto the driving turn's — the
 *   caller assembles them apart (map.ts's child ARCH note).
 *
 * # ARCH: the replay does not fold the log into a step timeline —
 *   it emits the events VERBATIM (toRelayFrame, the same builder map.ts uses)
 *   and the browser assembles the conversation from them. A reply asked for
 *   `light` differs from the live frames in exactly two places (lightenReplay):
 *   a `request/header` names its tool list by hash, the list itself travels
 *   once in `tool_lists`; and a finished `assistant/message` that carries its
 *   `usage` has no `stream`, the token-by-token record of the text its
 *   `message` holds. The mints are the
 *   two whose anchors sit inside dsh session events: `lore/verdict-ask` (on
 *   `approval/asked`) and `lore/halt` (on a `turn/end` whose reason dsh
 *   renders no node for). The other lore facts are minted Lore-side on
 *   reload: the backend's timeline attach mints `lore/image-gen` from the
 *   row's gen_steps, `lore/halt` from the row's halt column, and
 *   `lore/compaction-mint` from the compaction/end frame's mint outcome.
 */

import { createHash } from 'node:crypto'

import type { SessionAssistantStreamBaseline } from '@deepseek-ai/dsh-api-session-controller/types'

import { mapEvent, newTurnMapState, type DshEvent } from './map.ts'

/** One replayed Lore turn: the frames the live stream sent, in log order.
 * Usually one dsh turn; a delegation and the dsh turns that answer its
 * settlement are joined into one (joinTurns). `end_seqs` lists the log seq of
 * every closing `turn/end` in it, `end_seq` is the last — the SAME ids the
 * backend stamps on the turn's assistant row (messages.driver_seq: the last
 * one it saw, so a reply cut during the wait names an earlier end), so the
 * read path keys rows to turns by stamp instead of position (a fork re-seeds
 * the log to the active lineage, breaking any positional pairing). `end_seq`
 * ABSENT marks an OPEN turn (no closing row — a mid-turn replay): the resync primitive;
 * which record a session renders for it, this open turn or the halt card, is
 * the consumer's split (the replay-split INVARIANT below). An open turn may
 * also carry `assistant_stream` — the live-stream fold's snapshot (see
 * projectSessionEntries), the reload's streamed-text baseline. */
export interface ReplayedTurn {
  frames: Record<string, unknown>[]
  end_seq?: number
  end_seqs: number[]
  assistant_stream?: SessionAssistantStreamBaseline
}

/** The whole session-entries reply: the turns plus the log's tail seq — the
 * anchor a turn-less lore mint uses when no terminal frame exists (the
 * backend's reload `lore/halt` mint for an abnormally ended turn).
 * `tool_lists` only on a light reply (lightenReplay). */
export interface ReplayedSession {
  turns: ReplayedTurn[]
  tail_seq: number | null
  tool_lists?: Record<string, unknown[]>
}

/** Which turns a caller needs: closed ones by any of their `end_seqs`, or any turn
 * holding a frame at one of `anchorSeqs` (a halted turn's row knows no end). */
export interface TurnSelection {
  endSeqs: ReadonlySet<number>
  anchorSeqs: ReadonlySet<number>
}

/** Keep the turns the caller asked for, and always the open one.
 *
 * INVARIANT(corruption): the open turn is never filtered out, and `tail_seq`
 * stays the whole log's. Why: the backend reads "a turn is running" from the
 * open turn and anchors an old halt card at the tail; without them a reload
 * closes a live answer or places the card inside another turn. */
export function selectTurns(replay: ReplayedSession, want: TurnSelection): ReplayedSession {
  return {
    ...replay,
    turns: replay.turns.filter((t) => t.end_seq === undefined
      || t.end_seqs.some((s) => want.endSeqs.has(s))
      || t.frames.some((f) => want.anchorSeqs.has((f as { seq?: number }).seq as number))),
  }
}

/** The same reply without its repeated weight: each `request/header` frame's
 * `data.header.tools` becomes `tools_ref`, a key of the reply's `tool_lists`,
 * and `assistant/message` frames that carry `data.usage` lose `data.stream`.
 *
 * INVARIANT: a message without `usage` keeps its `stream`.
 * Why: dsh's turn token usage reads the count from the stream then
 * (vendor/dsh/packages/llm/token-meter/src/turn-usage.ts), and a missing stream
 * throws there: a chat with one stopped reply did not open at all.
 *
 * INVARIANT(corruption): `assistant/attempt` keeps its `stream`.
 * Why: a failed attempt has no `message`; the stream is the only copy of the
 * text the reader already saw. */
export function lightenReplay(replay: ReplayedSession): ReplayedSession {
  const toolLists: Record<string, unknown[]> = {}
  const lighten = (frame: Record<string, unknown>): Record<string, unknown> => {
    const data = frame.data as Record<string, unknown> | null
    if (frame.kind === 'assistant/message' && data?.usage != null) {
      const { stream: _stream, ...rest } = data
      return { ...frame, data: rest }
    }
    const header = data?.header as Record<string, unknown> | undefined
    if (frame.kind !== 'request/header' || !Array.isArray(header?.tools)) return frame
    const { tools, ...rest } = header
    const ref = createHash('sha256').update(JSON.stringify(tools)).digest('hex')
    toolLists[ref] = tools as unknown[]
    return { ...frame, data: { ...data, header: { ...rest, tools_ref: ref } } }
  }
  const turns = replay.turns.map((t) => ({ ...t, frames: t.frames.map(lighten) }))
  return { ...replay, turns, tool_lists: toolLists }
}

/** The replayed transport terminal's fractional offset after the closing
 * turn/end's seq — the LORE_SEQ_OFFSETS PATTERN (a fractional seq between the
 * anchor event and the next one), not that table: turn_closed is TRANSPORT
 * state, not an assembler fact, so it never enters the lore registry. The
 * value sits above every lore offset (0.5/0.6/0.7/0.8) so the terminal always
 * orders after a mint anchored at the same turn/end — the halt mint included. */
const TURN_CLOSED_OFFSET = 0.9

/** One dsh turn as the log holds it, before the join. */
interface DshTurn {
  frames: Record<string, unknown>[]
  /** The dsh turn number its `turn/start` carries. */
  turn: unknown
  /** The turn/start row's seq — the coordinate the fold's active attempt
   * must clear (startedAfterSeq at or above it) to seat on this turn while it
   * is open. Undefined on a seq-less start row: unprovable, so nothing seats. */
  startSeq: number | undefined
  /** Absent while the dsh turn has no `turn/end`. */
  endSeq?: number
  /** It holds a person's own message. */
  user: boolean
  /** It holds a subagent's settlement notice. */
  settled: boolean
}

/** Group dsh turns into Lore turns; `open` = the group holds the turn that
 * opened the Lore turn still running (`openTurn`). */
function joinTurns(
  dshTurns: DshTurn[], openTurn: number | null | undefined,
): { parts: [DshTurn, ...DshTurn[]]; open: boolean }[] {
  const groups: { parts: [DshTurn, ...DshTurn[]]; open: boolean }[] = []
  for (const t of dshTurns) {
    const opens = openTurn != null && t.turn === openTurn
    const prev = groups.at(-1)
    // INVARIANT(corruption): a dsh turn continues the reply before it when it
    // holds a `subagent-settled` message and no `user` message; behind the
    // turn that opened the running Lore turn, any turn without a `user`
    // message does.
    // Why: the answer to a settlement belongs to the row that delegated, and
    // that row names one end only — unjoined, the other part vanishes on
    // reload. dsh logs `turn/start` well before the settlement message, so a
    // running reply cannot wait for it; closed history must, or a person's
    // turn stopped before its message was written would join the reply before.
    if (prev && !opens && !t.user && (t.settled || prev.open)) prev.parts.push(t)
    else groups.push({ parts: [t], open: opens })
  }
  return groups
}

/**
 * Group a session log into turns and map each turn's events to relay frames.
 *
 * A dsh turn is `turn/start` … `turn/end`; joinTurns then groups them into
 * Lore turns, before the `sinceSeq` filter and the terminals — a filtered-out
 * settlement message would hide the relation, and a `turn_closed` between two
 * parts would close the reply early. Events OUTSIDE any turn — a fork seed's
 * leading rows, the session-level bookkeeping dsh writes between turns — buffer
 * into the next turn that opens, so nothing is dropped for sitting BETWEEN two
 * turns. Events sitting after the LAST `turn/end` get no turn to flush into and
 *   are NOT replayed, although the live channel relayed them. That is harmless
 * because of what actually lands there: over 283 real gray session logs, only 4
 * carry such a tail, and its every event is `agent/inbox/spliced` (2) or
 * `session/end-seed` (2) — neither renders. The inbox definition publishes
 * `'none'` (it only accumulates state for LATER nodes, and there are none after
 * the last turn), and `session/end-seed` has no conversation node definition at
 * all. A kind that DID render would change what a reader sees on reload, so a
 * new trailing kind is a decision, not a detail. A log whose last turn never
 * ended yields an OPEN ReplayedTurn — its frames, no `end_seq`. That is the
 * NORMAL reload case once the driver owns the turn lifecycle (a read happens
 * mid-turn), and the abnormal case (a driver crash, a deadline trip) is told
 * apart Lore-side, not here — see the replay-split INVARIANT at the emitting
 * branch.
 *
 * `sinceSeq` (optional, the resync boundary): the last frame seq a consumer
 * HOLDS — mints included, so the value may be fractional. Filtering happens
 * AFTER mapping, never before: the map state still evolves over the whole log
 * (it resets per turn at `turn/start`), so the surviving frames are the SAME
 * frames the live channel relayed above that seq — a resync is a subsequence
 * of the full replay, not a re-derivation. A closed turn left with no
 * surviving frames drops (the consumer already holds it whole, `turn/end`
 * included); the OPEN turn never drops — zero new frames still answers "the
 * turn is open". `tail_seq` stays the WHOLE log's tail regardless: it anchors
 * the reload halt mint and the log's high-water mark, neither of which is a
 * frame.
 *
 * `assistantStream` (optional): the live-stream fold's snapshot
 * (stream-baselines.ts, dsh's SessionAssistantStreamAccumulator). It rides
 * the OPEN turn only, and only while it holds an ACTIVE attempt that BEGAN
 * inside its unfinished dsh turn — `startedAfterSeq` at or above that dsh turn's own
 * `turn/start` seq, recorded in the same projection pass (one id space, one
 * log — never a boundary seq from outside it): a turn that died without a
 * stream `end` (a driver crash) leaves its attempt active in the fold, and
 * serving its baseline onto a LATER open turn would seat dead text on a live
 * turn. A revision-only fold (nothing streaming, or a missed frame reset it)
 * seats nothing on a reload and is not carried. The resync keeps it beside
 * the surviving frames for the same reason the reload carries it: the
 * browser re-seats the transient tail from it.
 *
 * `openTurn` (optional): the dsh turn that opened the Lore turn still running
 * (session-agents.ts sessionOpenTurn). Its joined turn is emitted OPEN even
 * when every dsh turn in it has ended — the agent is idle while a subagent
 * works. One the log does not hold yet marks nothing.
 *
 * `terminals` (optional, default off): append the transport terminal
 * `turn_closed` (seq-anchored at each closed turn's `end_seq` +
 * TURN_CLOSED_OFFSET) after the joined turn's last frame. The caller gates it
 * on liveness — the session's agent is NOT running a turn (the same
 * sessionAgentLive the crash closers branch on) and no Lore turn is open: a live session's running
 * turn is OPEN (no end_seq → no terminal) and its previous turns' terminals
 * are the LIVE push's to deliver, never the replay's. Why the replay carries
 * it at all: the plugin's live push is best-effort and NOT a log entry, so a
 * socket gap that swallows it would leave the browser's only terminal
 * undeliverable — with the terminal INSIDE the frames list, the since_seq
 * filter and the per-turn grouping handle it like any frame (a consumer that
 * holds through the terminal drops the turn whole; one that holds only
 * through the last mint receives the terminal alone).
 */
export function projectSessionEntries(
  events: DshEvent[], sinceSeq?: number,
  assistantStream?: SessionAssistantStreamBaseline,
  terminals?: boolean,
  askPerCall?: (callId: string) => boolean,
  openTurn?: number | null,
): ReplayedSession {
  const dshTurns: DshTurn[] = []
  let pending: DshEvent[] = []
  let open: (DshTurn & { state: ReturnType<typeof newTurnMapState> }) | null = null
  let tail: number | null = null

  for (const ev of events) {
    if (typeof ev.seq === 'number') tail = Math.max(tail ?? Number.NEGATIVE_INFINITY, ev.seq)
    if (ev.type === 'turn/start') {
      open = {
        frames: [], state: newTurnMapState(), turn: ev.data?.turn, startSeq: ev.seq,
        user: false, settled: false,
      }
      for (const buffered of pending) {
        open.frames.push(...mapEvent(buffered, open.state, undefined, askPerCall))
      }
      pending = []
    }
    if (!open) {
      pending.push(ev)
      continue
    }
    open.frames.push(...mapEvent(ev, open.state, undefined, askPerCall))
    if (ev.type === 'user/message') {
      const source = ev.data?.source?.kind
      if (source === 'user') open.user = true
      if (source === 'subagent-settled') open.settled = true
    }
    if (ev.type === 'turn/end') {
      open.endSeq = ev.seq
      dshTurns.push(open)
      open = null
    }
  }
  if (open) dshTurns.push(open)
  // INVARIANT(replay-split): the still-open Lore turn is EMITTED (frames verbatim,
  // no end_seq) and the projection never states death — a log cannot tell a
  // mid-turn read (the turn is alive) from a driver crash (it is dead), so it
  // must not render either verdict. The halt-vs-open split is the consumer's:
  // Lore's reload keys rows by `end_seqs` (backend/routes/chat/timeline_attach.py,
  // _assign_frames_by_stamp), so an open turn pairs only with a row stamped by
  // an earlier dsh turn of the same reply (cut during the wait) and a halted
  // row's `lore/halt` mint (whose qualifier is "frames is None") stays that
  // turn's ONE record; a resync consumer instead assembles the open turn by
  // seq and renders it live. Why: emitting the open turn AND letting the halt
  // mint land on the same turn would render two records for one dead turn.
  const turns = joinTurns(dshTurns, openTurn).map(({ parts, open: running }): ReplayedTurn => {
    const last = parts.at(-1) ?? parts[0]
    const frames = parts.flatMap((p) => p.frames)
    const end_seqs = parts.flatMap((p) => p.endSeq === undefined ? [] : [p.endSeq])
    if (last.endSeq !== undefined && !running) {
      // After mapEvent's own output (the verbatim turn/end relay + the halt
      // mint when the reason mints one) — the terminal always orders last.
      if (terminals) frames.push({ type: 'turn_closed', seq: last.endSeq + TURN_CLOSED_OFFSET })
      return { frames, end_seq: last.endSeq, end_seqs }
    }
    // The gate: only an attempt that began inside the dsh turn that is really
    // open seats — startedAfterSeq at or above THAT turn's start, never the
    // joined turn's (see the param doc).
    const seats = last.endSeq === undefined
      && assistantStream?.activeAttempt !== undefined
      && last.startSeq !== undefined
      && assistantStream.activeAttempt.startedAfterSeq >= last.startSeq
    return { frames, end_seqs, ...(seats ? { assistant_stream: assistantStream } : {}) }
  })
  if (sinceSeq === undefined) return { turns, tail_seq: tail }
  return {
    turns: turns
      .map((t) => ({
        ...t,
        // Every frame today anchors a numeric seq (dsh_event = its event's,
        // a mint = its fractional anchor); one that did not could not be
        // ordered against the boundary, so under resync it is not replayed.
        frames: t.frames.filter((f) => {
          const seq = (f as { seq?: unknown }).seq
          return typeof seq === 'number' && seq > sinceSeq
        }),
      }))
      .filter((t) => t.frames.length > 0 || t.end_seq === undefined),
    tail_seq: tail,
  }
}
