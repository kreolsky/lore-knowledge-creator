"""One session's frame state machine — `_Subscription`: dedup, the claim that opens a turn, the dispatch, the close, the breach.

Subsystem overview and ARCH notes live in client.py.
See SYSTEM: driver-client (entry: driver/client.py).
"""
import asyncio
import logging
from dataclasses import dataclass, field

import settings
from chat_sessions import recall as chat_recall
from token_usage import record_chat_usage

# The persistence writes are read through the OWNING module's attribute at
# call time (never a top-level `from persistence import _persist_content` —
# a frozen binding makes a patch on `driver.persistence._persist_content`
# succeed while inert), so tests string-patch the owner and every consumer
# — the subscription and the relay arms alike — sees the fake.
from driver import persistence
from driver.deadline import _HoldPausedDeadline
from driver.frames import (
    _relay_frame,
    _result_call_id,
    _session_title_arm,
)
from driver.projection import _TurnProjection
from driver.timeline import post_stop

logger = logging.getLogger(__name__)

#: A listener that fell this far behind is dropped (drop + client resync,
#: never reorder) — the browser's own backpressure policy lives in the
#: fan-out (routes.chat.fanout); this bound is the channel's safety net.
_LISTENER_QUEUE_BOUND = 10_000


@dataclass
class _ChannelTurn:
    """One driver-owned turn's channel state: the relay projection (the same
    _TurnProjection the relay arms advance) plus its deadline machinery and
    the verdict-hold call ids."""

    projection: _TurnProjection
    deadline: _HoldPausedDeadline
    user_id: str = ""
    project_id: str = ""
    held_calls: set[str] = field(default_factory=set)


@dataclass
class _Subscription:
    """Per lore session: the driver-side identity, the resync anchor, the
    started-but-unclaimed turn's held `turn/start`, the open turn, and the
    fan-out listeners. Its methods are the frame state machine the channel
    routes into: `dispatch_frame` dedups and sorts a frame into the turn's
    arms, `emit` fans the output out, and the turn opens at its claim and
    closes at its terminal frame or a deadline breach."""

    lore_session_id: str
    dsh_session_id: str | None = None
    subscribed: bool = False
    #: The last delivered seq (fractional-aware — the mints anchor halves).
    #: None = nothing delivered yet (fresh anchor on an empty log).
    last_seq: float | None = None
    #: The anchor/replay bookkeeping ran once (fresh subscribe anchored at
    #: the log tail); a reconnect replays since last_seq.
    anchored: bool = False
    #: dsh's `turn/start` precedes the claim on the wire; it is held here
    #: and replayed into the projection after the claim's preamble.
    held_start: dict | None = None
    turn: _ChannelTurn | None = None
    ack: asyncio.Event = field(default_factory=asyncio.Event)
    listeners: set[asyncio.Queue] = field(default_factory=set)
    #: The channel's connected flag — copied at construction and on every
    #: transition (set_connected), which already visits each subscription:
    #: the deadline pause reads it HERE, per subscription.
    connected: bool = False

    # ── the frame dispatch ───────────────────────────────────────────────

    async def dispatch_frame(self, frame: dict) -> None:
        """One frame into the session's dispatch: dedup, the replayed
        transport terminal, the claim that opens a turn, then progress, holds,
        the relay arms, the terminal close."""
        if self._consumed_as_child_activity(frame):
            return
        seq = frame.get("seq")
        if isinstance(seq, (int, float)) and not isinstance(seq, bool):
            if self.last_seq is not None and seq <= self.last_seq:
                return  # replay/live overlap — already delivered
            self.last_seq = seq
            if frame.get("type") == "turn_closed":
                await self._dispatch_replayed_terminal()
                return
        if frame.get("type") == "lore/claim":
            await self._on_claim(frame)
            return
        if self.turn is None:
            if await self._held_outside_turn(frame):
                return
            await self._dispatch_outside_turn(frame)
            return
        await self._dispatch_in_turn(frame)

    async def _dispatch_in_turn(self, frame: dict) -> None:
        """A frame of the open turn: progress, holds, the relay arms, the
        terminal close."""
        turn = self.turn
        assert turn is not None
        etype = frame.get("type")
        if etype == "turn_closed":
            # The plugin's LIVE terminal: it follows the last dsh turn of this
            # Lore turn, after the subagent tree settled.
            await self._close_turn()
            self.emit([frame])
            return
        turn.deadline.note_progress()
        if etype == "lore/verdict-ask":
            cid = (frame.get("data") or {}).get("callId") or ""
            if cid:
                turn.held_calls.add(cid)
        elif etype == "dsh_event" and frame.get("kind") == "tool/result":
            turn.held_calls.discard(
                _result_call_id(frame.get("data") or {}))
        elif etype == "dsh_event" and frame.get("kind") == "assistant/message":
            # WHY on the event, not at finalize: an errored or stopped turn
            # spent its tokens too. See SYSTEM: token-usage.
            await record_chat_usage(
                data=frame.get("data") or {},
                dsh_session_id=turn.projection.dsh_session_id or self.dsh_session_id,
                fallback_model=turn.projection.model, user_id=turn.user_id,
                project_id=turn.project_id, session_id=turn.projection.session_id)
        self._update_deadline_pause()
        out = await _relay_frame(turn.projection, frame)
        self.emit(out)
        # INVARIANT(persisted): a graceful dsh turn/end does not close the Lore
        # turn — turn_closed does; an abnormal end closes at once.
        # Why: a subagent's settlement notice wakes an idle parent into a
        # further dsh turn that answers it; that answer belongs to the same
        # assistant row, and an unclaimed turn is never persisted.
        projection = turn.projection
        if projection.finished and (projection.errored or not projection.finalize_pending):
            await self._close_turn()

    async def _dispatch_replayed_terminal(self) -> None:
        """The REPLAYED transport terminal — the plugin appends it
        seq-anchored after its turn's end for a non-live session; the LIVE
        push carries no seq and takes the raw outside-turn relay. The
        browser's ONLY terminal, delivered during the replay: a gap spanning
        several closed turns delivers several — a browser that already ended
        the turn drops them at its own door (no registration), and a
        duplicate after a DELIVERED live push is the one shape the
        unsequenced push cannot dedup — accepted, for that same browser-side
        drop to cover.

        GUARD: a turn still open means this terminal names an OLDER turn —
        emitting it would close the newer turn's browser registration (the
        follow-up renders nothing), so it is a no-op. The seq already
        advanced last_seq: the channel has consumed this terminal either way."""
        if self.turn is not None and self.turn.projection.finished:
            # A finished turn left open for its turn_closed: this sequenced
            # terminal sits past its turn/end, so it is that turn's.
            await self._close_turn()
        if self.turn is None:
            self.emit([{"type": "turn_closed"}])

    async def _held_outside_turn(self, frame: dict) -> bool:
        """Hold a `turn/start` until its claim; release a held one raw when
        its turn ends unclaimed. True = the frame was consumed here.

        dsh starts the turn, then claims the inbox message — so `turn/start`
        precedes `lore/claim` on the wire. Held, it is replayed into the
        projection right after the claim's preamble: the browser keeps
        seeing `ids` first, and the projection gets its turn number. A turn
        whose message was discarded between wake and claim ends with NO claim:
        its held start and its `turn/end` relay raw, without persistence (a
        turn nobody claimed has no row, and inventing one would write to a
        message that is not ours)."""
        if frame.get("type") != "dsh_event":
            return False
        kind = frame.get("kind")
        if kind == "turn/start":
            if self.held_start is not None:
                self.emit([self.held_start])
            self.held_start = frame
            return True
        if kind == "turn/end" and self.held_start is not None:
            held, self.held_start = self.held_start, None
            logger.warning(
                "driver channel: unclaimed turn session=%s — frames relay "
                "without persistence", self.lore_session_id)
            self.emit([held])
        return False

    async def _on_claim(self, claim: dict) -> None:
        """dsh claimed a queued send: mint its row pair into the head chat,
        emit the preamble (ids/context_warning), open the turn, then
        replay the held `turn/start` into it. The claim itself is not relayed
        — the browser learns the turn from `ids`, which carries the user's
        text (a queued message has no optimistic row to take it from) but not
        the image data URLs (the sending tab holds them; a reload reads them
        from the row).

        # ARCH: the claim is the turn's ONE opening edge — dsh serializes the
        # turns of a session, so the pair, the preamble and the projection
        # are created in claim order and the chain stays linear by
        # construction. A claim with no live head chat (the chat was deleted
        # while its message waited) still opens the turn: the frames relay,
        # nothing persists into a row that does not exist."""
        if self.turn is not None:
            logger.warning(
                "driver channel: claim over an open turn session=%s — closing it",
                self.lore_session_id)
            await self._close_turn()
        head, preamble = await _mint_claim(self.lore_session_id, claim)
        self.emit(preamble)
        self.turn = await self._open_turn(
            assistant_msg_id=str(claim.get("assistant_msg_id") or ""),
            user_id=str((head or {}).get("user_id") or ""),
            project_id=str((head or {}).get("project_id") or ""),
        )
        held, self.held_start = self.held_start, None
        if held is not None:
            await self._dispatch_in_turn(held)

    async def _dispatch_outside_turn(self, frame: dict) -> None:
        """A frame no open turn claims: relayed raw, except the one kind that
        still settles state — a title revision. The plugin's LIVE
        turn_closed push (unsequenced) is one of these raw frames: the
        replayed twin (sequenced) never gets here — the dispatch arm above
        owns it, guards and all."""
        if frame.get("type") == "dsh_event" and frame.get("kind") == "session/title":
            # WHY: the titler runs beside the turn — a short answer closes the
            # turn before a slow (reasoning) title model answers, and the LLM
            # title then arrives after turn/end; relayed raw, it never reached
            # the chat row and the chat kept its fallback title forever.
            self.emit(await _session_title_arm(
                self.lore_session_id, frame.get("data") or {}))
            return
        self.emit([frame])

    async def _open_turn(
        self, *, assistant_msg_id: str,
        user_id: str, project_id: str,
    ) -> _ChannelTurn:
        # The turn budgets resolve per turn through instance settings, so an
        # admin override reaches the next turn.
        budgets = await settings.get_all(["TURN_MAX_WALL_S", "TURN_HOLD_MAX_S"])
        turn = _ChannelTurn(
            projection=_TurnProjection(
                assistant_msg_id=assistant_msg_id,
                persist_content=persistence._persist_content,
                persist_extras=persistence._persist_projection_extras,
                persist_turn_seq=persistence._persist_turn_seq,
                session_id=self.lore_session_id,
                # WHY: the turn opens on its claim, which was routed here
                # through _dsh_index by its dsh id (the subscribe ack's
                # re-key), so this is the session the turn runs in.
                dsh_session_id=self.dsh_session_id,
            ),
            deadline=_HoldPausedDeadline(
                no_progress_s=await settings.get("TURN_PROGRESS_GRACE_S"),
                wall_s=budgets["TURN_MAX_WALL_S"],
                pause_cap_s=budgets["TURN_HOLD_MAX_S"],
            ),
            user_id=user_id,
            project_id=project_id,
        )
        self._update_deadline_pause()
        return turn

    async def _close_turn(self) -> None:
        """The terminal close for a turn that
        ENDED (graceful finalize + context stamp, telemetry on an errored
        turn; abnormal persists already ran inside the arms).

        # ARCH: this emits NO turn_closed of its own — the turn was closed by
        # a LIVE terminal frame, and the plugin's followup task pushes
        # turn_closed after every mapped frame of that same event (the halt
        # mint included). An emit here would race AHEAD of that mint and make
        # the browser drop the card. The gap cover is the REPLAY's: the
        # plugin appends a seq-anchored terminal to every closed turn of a
        # non-live session, so a resync delivers what the best-effort push
        # lost (a turn that ended live before the gap, or a turn/end lost
        # mid-gap) — see dispatch_frame's terminal arm."""
        turn, self.turn = self.turn, None
        if turn is None:
            return
        projection = turn.projection
        if projection.finalize_pending:
            try:
                await projection.finalize()
            except Exception:
                logger.exception(
                    "driver channel: turn finalize failed session=%s msg=%s",
                    self.lore_session_id, projection.assistant_msg_id,
                )
            else:
                await chat_recall.schedule_chat_index(
                    turn.user_id, turn.project_id,
                    turn_end_msg_id=projection.assistant_msg_id,
                    chat_id=self.lore_session_id,
                )
            if projection.context_usage:
                try:
                    await persistence._persist_context_usage(
                        self.lore_session_id,
                        int(projection.context_usage["used"]),
                    )
                except Exception:
                    logger.warning(
                        "driver channel: context_usage persist failed session=%s",
                        self.lore_session_id, exc_info=True,
                    )
        if projection.errored:
            await self._record_error_quietly(turn, "error_event", "error_event")

    # ── the deadline breach ──────────────────────────────────────────────

    async def breach(self, turn: _ChannelTurn) -> None:
        """The deadline breach: an explicit error frame, the
        abnormal persist (content + halt card anchored at the window tail),
        turn_timeout telemetry, and a best-effort /stop so a turn the channel
        declared dead is cancelled driver-side too. No live lore/halt mint —
        the reload mints it from the row's halt column."""
        self.turn = None
        projection = turn.projection
        projection.finalize_pending = False
        if turn.deadline.breached_budget() == "wall":
            note = (
                f"Agent turn timed out — it hit the {turn.deadline.wall_s:g}s hard "
                "ceiling (excluding time held for approval)"
            )
        else:
            note = (
                "Agent turn timed out — no driver frames for over "
                f"{turn.deadline.no_progress_s:g}s (excluding time held for approval)"
            )
        logger.warning(
            "driver channel: turn deadline breached budget=%s msg=%s session=%s",
            turn.deadline.breached_budget(),
            projection.assistant_msg_id, self.lore_session_id,
        )
        self.emit([{
            "type": "error", "message": note, "halt_reason": "turn_timeout",
        }])
        try:
            await projection.abnormal_finalize("turn_timeout", note)
        except Exception:
            logger.exception(
                "driver channel: breach persist failed session=%s",
                self.lore_session_id,
            )
        await self._record_error_quietly(turn, "turn_timeout", "turn_timeout")
        await self.stop_quietly()
        # The transport terminal: a breach ends the turn
        # BACKEND-side and the driver may be exactly what is dead — the
        # plugin's own turn_closed push cannot be relied on here. The browser
        # closes its streaming slot on this frame (nothing follows it: the
        # breach mints no live halt — the reload mints it from the row).
        self.emit([{"type": "turn_closed"}])

    async def _record_error_quietly(
        self, turn: _ChannelTurn, reason: str, source: str,
    ) -> None:
        try:
            await persistence._record_turn_error(
                assistant_msg_id=turn.projection.assistant_msg_id,
                session_id=turn.projection.session_id,
                reason=reason, source=source,
                user_id=turn.user_id, project_id=turn.project_id,
                halt=turn.projection.halt_reason, message=turn.projection.halt_note,
            )
        except Exception:
            logger.warning(
                "driver channel: turn-error telemetry failed", exc_info=True)

    async def stop_quietly(self) -> None:
        try:
            await post_stop(self.lore_session_id)
        except Exception as exc:
            logger.warning(
                "driver channel: POST /stop failed session=%s: %s",
                self.lore_session_id, exc,
            )

    # ── connected state and the fan-out ──────────────────────────────────

    def set_connected(self, flag: bool) -> None:
        """A connected-state transition re-evaluates the open turn's deadline
        pause — a disconnect is an UNOBSERVABLE channel, not a dead turn (the
        grant cap still bounds the total pause)."""
        self.connected = flag
        self._update_deadline_pause()

    def _update_deadline_pause(self) -> None:
        turn = self.turn
        if turn is None:
            return
        if not self.connected or turn.held_calls:
            turn.deadline.pause()
        else:
            turn.deadline.resume()

    def emit(self, frames: list[dict]) -> None:
        for queue in list(self.listeners):
            if queue.qsize() >= _LISTENER_QUEUE_BOUND:
                self.listeners.discard(queue)
                # The close sentinel (DriverChannel.add_listener's
                # WHY(listener-close)): the dropped consumer reads its queued
                # frames, then None, then exits — drop + client resync, never
                # an undetected silent death.
                queue.put_nowait(None)
                logger.warning(
                    "driver channel: listener past the queue bound dropped "
                    "(session=%s; it resyncs from its last delivered seq)",
                    self.lore_session_id,
                )
                continue
            for frame in frames:
                queue.put_nowait(frame)

    def _consumed_as_child_activity(self, frame: dict) -> bool:
        """A descendant (subagent) session's heartbeat — the plugin's
        `lore/child-activity`, addressed to the driving session: re-arms the open
        turn's silence budget, so a parent waiting on a working child is not
        killed at the grace while a hung child still is. True = consumed."""
        if frame.get("type") != "lore/child-activity":
            return False
        # INVARIANT: the heartbeat only re-arms an open turn's deadline — it is
        # never relayed and never opens a turn.
        # Why: relayed, it would enter the browser's assembler as an unknown frame;
        # opening a turn, it would bind the followup to a child's activity instead
        # of the driving session's own turn/start.
        if self.turn is not None:
            self.turn.deadline.note_progress()
        return True


# ─── the claim's row mint ────────────────────────────────────────────────────


def _claim_preamble(claim: dict, chat_id: str | None) -> list[dict]:
    """The browser's opening frames of a claimed turn: `ids` first, then the
    context warnings the send's prep carried. `ids` names the
    chat the pair was minted into (None: no live chat took it)."""
    preamble: list[dict] = [{
        "type": "ids",
        "user_message_id": claim.get("user_msg_id"),
        "assistant_message_id": claim.get("assistant_msg_id"),
        "user_text": claim.get("user_text") or "",
        "chat_id": chat_id,
    }]
    for warning in claim.get("warnings") or []:
        if isinstance(warning, dict):
            preamble.append({"type": "context_warning", **warning})
    return preamble


async def _mint_claim(lore_session_id: str, claim: dict) -> tuple[dict | None, list[dict]]:
    """Mint a claim's row pair; return the head chat (None: no live chat took
    it, or the mint failed) and the frames that open the turn in the browser."""
    try:
        head = await persistence._mint_claim_rows(lore_session_id, claim)
    except Exception:
        logger.exception(
            "driver channel: claim row mint failed session=%s msg=%s",
            lore_session_id, claim.get("assistant_msg_id"))
        # WHY: the turn still runs and streams, but with no rows a reload
        # shows nothing of it — say so instead of letting it vanish. Raw (not
        # through the projection): there is no row to stamp a halt on.
        return None, [*_claim_preamble(claim, None), {
            "type": "error",
            "message": "This turn could not be saved — it will not be "
                       "in the chat after a reload.",
        }]
    if head is None:
        logger.warning(
            "driver channel: claim without a live head chat session=%s",
            lore_session_id)
    return head, _claim_preamble(claim, (head or {}).get("cid"))
