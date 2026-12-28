"""Timeline attach for chat-message reads: stamp the driver's replayed log
onto the assistant rows, mark the open/running turn, read the queue.

Part of SYSTEM: chat-messages (See SYSTEM: chat-messages) — the reload path's
timeline half. No SYSTEM marker
(internal extraction; the chat-messages entry stays in messages.py). The module
reaches the harness (driver.timeline, driver.reload_mints), so it stays
route-resident under routes/chat/ — backend/chat_sessions/__init__.py keeps
harness-reaching code route-resident; the routes→routes import of
routes.chat.fanout is legal.
"""
import logging

from fastapi import HTTPException

from routes.chat.fanout import ensure_fanout

logger = logging.getLogger(__name__)


# ARCH: the TRANSCRIPT is the driver's session log, not a Lore column. The Lore row owns
# what is ours — the id, the author, created_at, the
# images, and the abnormal-end halt card — and the ordered
# timeline (text, reasoning, tool chips, the neutral dsh chips) rides here as
# `frames`, replayed by the plugin through the same mapEvent the live stream
# used. The frontend reduces the live stream and these frames with ONE
# reducer, so a reloaded turn and the streamed turn agree by construction.
#
# INVARIANT(corruption): a row receives the frames of the ONE joined turn whose
# `end_seqs` hold its OWN `driver_seq`, never another turn's. Why: a reply that
# waited for a subagent spans several dsh turns, and one cut during the wait is
# stamped with an earlier end than the last; a session's rows resolve
# only against the session's OWN log (dsh id = Lore id; a seeded branch's
# log carries the copied prefix under the SAME seqs), so the per-session stamp map below is the whole
# pairing (an unseeded branch reads its seed source's log instead — see
# _fetch_session_turns). An abnormally ended turn has no stamp (no `turn/end`
# reached the row) and pairs by its halt's stored `anchor_seq` instead — the
# turn holding a frame at exactly that seq, never a turn a stamp already
# claimed. Rows that resolve neither way (a pre-harness turn, a halt stored
# before the anchor was) keep no `frames` key and the client renders what the
# row carries.
def _assign_frames_by_stamp(assistants: list[dict], turns: list[dict]) -> None:
    """Key each assistant row to its turn by the driver's own id — the row's
    `driver_seq` over the projection's per-turn `end_seqs`, within THIS
    session's own log (the per-session stamp map) — and a halted unstamped
    row by its halt's `anchor_seq`."""
    by_seq: dict[int, dict] = {}
    for t in turns:
        for s in _turn_ends(t):
            by_seq[s] = t
    claimed = {id(by_seq[r["driver_seq"]]) for r in assistants if r.get("driver_seq") in by_seq}
    for r in assistants:
        t = by_seq.get(r.get("driver_seq"))
        if t is None and r.get("driver_seq") is None:
            t = _turn_at_halt_anchor(r, turns, claimed)
            if t is not None:
                # WHY: the dead turn's log closer is the /stop our own breach
                # sent, so its `lore/halt` says "aborted"; the row's halt column
                # carries the real reason and is minted in its place
                # (attach_reload_lore_mints).
                t = {**t, "frames": [
                    f for f in t.get("frames") or []
                    if not (isinstance(f, dict) and f.get("type") == "lore/halt")
                ]}
        if t is not None:
            # The replay of a NON-live session ends every closed turn with a
            # seq-anchored `turn_closed` (plugin entries.ts `terminals`) —
            # TRANSPORT state for the resync consumer (the channel's dispatch
            # arm), never timeline content: the rows' frames are the
            # assembler's input, so it is dropped here.
            r["frames"] = [
                f for f in t.get("frames") or []
                if not (isinstance(f, dict) and f.get("type") == "turn_closed")
            ]


def _turn_ends(turn: dict) -> list[int]:
    """Every dsh `turn/end` seq the replayed turn holds."""
    ends = turn.get("end_seqs") or [turn.get("end_seq")]
    return [s for s in ends if isinstance(s, int) and not isinstance(s, bool)]


def _turn_at_halt_anchor(row: dict, turns: list[dict], claimed: set[int]) -> dict | None:
    """The replayed turn a halted unstamped row died in: the one carrying a
    frame at the halt's `anchor_seq` (the last seq the live projection relayed
    for that turn). None for a row with no halt/anchor or no unclaimed match."""
    anchor = _halt_anchor(row)
    if anchor is None:
        return None
    for t in turns:
        if id(t) in claimed:
            continue
        # INVARIANT(corruption): a halted row takes only the turn holding a
        # frame at EXACTLY its anchor seq, and never a turn a stamp claimed.
        # Why: whatever a turn showed before it died stays on reload — but a
        # looser match would show one turn's tool calls under another's answer.
        if any(isinstance(f, dict) and f.get("seq") == anchor for f in t.get("frames") or []):
            claimed.add(id(t))
            return t
    return None


def _open_turn_is_taken(assistants: list[dict], turns: list[dict]) -> bool:
    """A trailing open turn a row's stamp names (a reply cut while its subagent
    still works), or a halted row takes by its anchor, is that row's turn,
    never a running one to hand to another row."""
    ends = _turn_ends(turns[-1])
    return any(r.get("driver_seq") in ends for r in assistants) or any(
        r.get("driver_seq") is None and _turn_at_halt_anchor(r, turns[-1:], set()) is not None
        for r in assistants
    )


def _log_shows_open_turn(turns: list[dict]) -> bool:
    """Whether the projection's trailing turn is still open (no `end_seq`)."""
    return bool(turns) and isinstance(turns[-1], dict) and turns[-1].get("end_seq") is None


def _mark_open_turn(
    assistants: list[dict], turns: list[dict], *, running: bool,
) -> None:
    """Attach the OPEN turn (the projection's trailing turn with no `end_seq`)
    to the row that turn is writing, flagged
    `open_turn`: the reload's streaming re-seat input (a reload mid-turn
    renders the open turn as STREAMING, never a settled partial row that
    flips on the next live frame). The open turn's `assistant_stream` (the
    plugin's live-stream fold — the streamed text the log does not hold yet)
    passes through VERBATIM beside the mark: the browser seats the transient
    tail from it. Only the trailing OPEN turn's field is read — a closed
    turn never carries one (entries.ts attaches it to the open turn only).

    # INVARIANT(replay-split, corruption, read side): a row that carries `halt`
    # never takes the open mark. Why: the plugin's read closes a dead turn's
    # log with dsh's closers, so a trailing open turn marks a REGISTERED turn —
    # and the one dead shape left is the breach whose /stop failed while the
    # plugin turn still runs (halt card written, session live). Beside that
    # card the open frames would render TWO records for one turn; the halt
    # column is the splitter, mirroring entries.ts's emitting branch.
    """
    if not _log_shows_open_turn(turns) or _open_turn_is_taken(assistants, turns):
        if running:
            _mark_running_turn(assistants)
        return
    open_frames = [
        f for f in turns[-1].get("frames") or [] if isinstance(f, dict)
    ]
    candidates = [
        r for r in assistants
        if r.get("halt") is None
        and r.get("driver_seq") is None
        and r.get("frames") is None
    ]
    if not candidates:
        # The trailing turn's row does not exist here (a stamped row already
        # claimed the head, or the open turn is unclaimed — a backend restart
        # mid-turn): nothing claims the open turn this read.
        return
    newest = max(candidates, key=lambda r: r.get("created_at") or "")
    newest["frames"] = list(open_frames)
    newest["open_turn"] = True
    baseline = turns[-1].get("assistant_stream")
    if isinstance(baseline, dict):
        newest["assistant_stream"] = baseline


def _mark_running_turn(assistants: list[dict]) -> None:
    """Mark the running turn the log cannot show yet: the NEWEST assistant row,
    only if it is the open turn's shape (unstamped, no halt, no frames).
    No frames and no `assistant_stream` — nothing streamed is
    logged yet."""
    newest = max(assistants, key=lambda r: r.get("created_at") or "")
    # INVARIANT(corruption): a running dsh agent marks the open turn even when
    # the driver log shows none. Why: between dsh's claim and its log flush
    # the timeline cannot show the turn, and an unmarked reload makes the
    # browser close a live turn as 'lost'. The newest
    # row only — an older abnormally-ended unstamped row is never marked; a
    # `halt` row never is (the halt INVARIANT above keeps priority).
    if (
        newest.get("halt") is None
        and newest.get("driver_seq") is None
        and newest.get("frames") is None
    ):
        newest["frames"] = []
        newest["open_turn"] = True


def log_lineage(session: dict, session_id: str) -> tuple[str, int | None]:
    """The dsh log a chat's turns live under, and the seed boundary when that
    log is an UNSEEDED branch's seed source (None otherwise). A compaction
    continuation's turns run under the SOURCE session's log (`completions.py`:
    `compacted_from or session_id`). Shared by the messages read and the
    subagent child read, so both name the same log."""
    lineage = session.get("compacted_from") or session_id
    seed_seq = session.get("seed_source_seq")
    seeded_from = (
        session.get("seed_source_session")
        if isinstance(seed_seq, int) and not isinstance(seed_seq, bool) else None
    )
    if seeded_from:
        # INVARIANT(corruption): an unseeded branch reads its SEED SOURCE log.
        # Why: the copies keep the source's seqs, so the source's turns up to
        # the boundary ARE the prefix's frames; the branch's own (empty) log
        # renders the prefix text-only — every chip gone until a first turn
        # succeeds. The read is cut at the boundary (_cut_at_seed) so the
        # source's later turns or live open turn never graft onto the branch.
        return str(seeded_from), seed_seq
    return str(lineage), None


def _halt_anchor(row: dict) -> int | None:
    """The last seq relayed for the turn a halted row died in, None without one."""
    halt = row.get("halt")
    anchor = halt.get("anchor_seq") if isinstance(halt, dict) else None
    return anchor if isinstance(anchor, int) and not isinstance(anchor, bool) else None


async def _fetch_session_turns(
    session: dict, session_id: str, assistants: list[dict],
) -> dict:
    """The driver's replayed session for this thread's log — the plugin's
    ReplayedSession `{turns, tail_seq, tool_lists}` (light), narrowed to the turns `assistants` can pair
    with (_assign_frames_by_stamp: a row's stamp, or its halt's anchor) plus the open one.

    The turns of a compaction continuation run under the SOURCE session's log
    (`completions.py`: `compacted_from or session_id`), so the read names the
    same lineage — asking for the continuation's own chat id yields an empty
    turn list for an id the driver has never seen, and the rows never get
    frames. The returned id is also the mint identity the reload lore mints
    key on (the compaction window's source side).
    """
    from driver.timeline import DriverTimelineUnavailable, fetch_session_entries
    lineage, seed_seq = log_lineage(session, session_id)
    try:
        replay = await fetch_session_entries(
            lineage,
            end_seqs=[r["driver_seq"] for r in assistants if r.get("driver_seq") is not None],
            anchor_seqs=[a for r in assistants if (a := _halt_anchor(r)) is not None],
            light=True,
        )
    except DriverTimelineUnavailable as exc:
        # No silent degradation: an unreadable transcript is an explicit
        # failure, never an empty thread (DriverTimelineUnavailable's
        # INVARIANT names why).
        logger.warning("agent timeline unavailable session=%s: %s", session_id, exc)
        raise HTTPException(
            status_code=502, detail="The agent timeline could not be read",
        ) from exc
    if seed_seq is not None:
        replay = _cut_at_seed(replay or {}, seed_seq)
    return {"lineage": lineage, **(replay or {})}


async def _read_session_status(session: dict, session_id: str) -> dict:
    """The live dsh agent's `{status, queue, seq}` for this chat's DRIVER
    session (compacted_from or the chat id — the session its sends queue in).
    An unreadable status is a 502, the same arm as an unreadable timeline:
    the reload's open-turn mark and queue derive from it."""
    from driver.timeline import DriverTimelineUnavailable, fetch_session_status
    driver_session_id = session.get("compacted_from") or session_id
    try:
        status = await fetch_session_status(driver_session_id)
    except DriverTimelineUnavailable as exc:
        logger.warning("agent status unavailable session=%s: %s", session_id, exc)
        raise HTTPException(
            status_code=502, detail="The agent timeline could not be read",
        ) from exc
    if status["status"] == "running" or status["queue"]:
        await _ensure_fanout_quietly(session_id, driver_session_id)
    return status


async def _ensure_fanout_quietly(session_id: str, driver_session_id: str) -> None:
    """Re-attach the fan-out for a session whose turns run or wait. WHY: the
    subscription lives in memory and only a completion opened it, so after a
    backend restart the queue's next claims would reach no listener and get
    no rows. Best-effort: the read itself must not fail over it — the next
    send opens it anyway."""
    try:
        await ensure_fanout(session_id, driver_session_id=driver_session_id)
    except Exception:
        logger.warning(
            "fan-out re-attach failed session=%s", session_id, exc_info=True)


def _cut_at_seed(replay: dict, seed_seq: int) -> dict:
    """The seed source's replay as the unseeded branch sees it: closed turns
    ending at or before the boundary only (an open turn is the source's own
    live turn, never this branch's), the tail capped at the boundary."""
    turns = [
        t for t in replay.get("turns") or []
        if isinstance(t, dict) and isinstance(t.get("end_seq"), int)
        and not isinstance(t.get("end_seq"), bool) and t["end_seq"] <= seed_seq
    ]
    tail = replay.get("tail_seq")
    if isinstance(tail, int) and tail > seed_seq:
        tail = seed_seq
    return {**replay, "turns": turns, "tail_seq": tail}


def _inbox_snapshot(status: dict) -> dict:
    """The status read as the client's inbox snapshot. WHY `running`: status
    frames report transitions only, so a reload mid-turn would read idle."""
    return {"queue": status["queue"], "queue_seq": status["seq"],
            "running": status["status"] == "running"}


async def _attach_timeline(
    session: dict, session_id: str, out: list[dict], *, offset: int,
) -> dict:
    """Stamp each assistant row with the driver's frames for its turn, then
    mint the reload-side lore events onto the rows. Returns the reply's
    chat-level fields: the queue — `{queue, queue_seq, running}` from the live dsh
    agent (`_inbox_snapshot`), read also for a chat with no rows yet (a first message
    may be queued) — and, when frames were read, `tool_lists`.

    A note thread never runs a turn — no driver read. A thread with no
    assistant row reads only the status (its first message may be queued).
    An abnormally ended turn (no stamp) takes its frames by its halt's anchor;
    rows the log has no turn for (pre-harness, a halt with no stored anchor)
    keep no `frames` key — and the reload mints add exactly what the row owns
    (the `halt` card at its anchor, else at the log tail; a gen_steps image run whose
    dispatching call the replay carries). The client feeds the rows' frames
    to the assembler, so the mints ride the same input as the replay.
    """
    if session.get("is_note") is True:
        return {"queue": [], "queue_seq": None, "running": False}
    assistants = [m for m in out if m.get("role") == "assistant"]
    if assistants and offset:
        # The page starts mid-thread, so the page's rows alone cannot anchor
        # the pairing. Refusing is the honest answer — a silently
        # mis-aligned timeline would show one turn's tool calls under
        # another's answer.
        raise HTTPException(
            status_code=400,
            detail="Paginated message reads cannot resolve the agent timeline; use offset=0",
        )
    if not assistants:
        status = await _read_session_status(session, session_id)
        return _inbox_snapshot(status)
    replay = await _fetch_session_turns(session, session_id, assistants)
    turns = replay.get("turns") or []
    tail_seq = replay.get("tail_seq")
    logged = bool(turns) or tail_seq is not None
    if logged:
        _assign_frames_by_stamp(assistants, turns)
    status = await _read_session_status(session, session_id)
    # The open turn: AFTER the stamp pass — its row is by definition
    # unstamped, so the two never contend for one row.
    _mark_open_turn(assistants, turns, running=status["status"] == "running")
    if logged:
        from driver.reload_mints import attach_reload_lore_mints
        await attach_reload_lore_mints(
            assistants, tail_seq=tail_seq,
        )
    # The lists the frames' `request/header` entries name by `tools_ref`.
    return {**_inbox_snapshot(status), "tool_lists": replay.get("tool_lists") or {}}
