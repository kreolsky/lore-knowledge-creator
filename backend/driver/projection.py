"""The turn's Lore-domain accumulator — `_TurnProjection`: content, model, step count, the abnormal writes.

Subsystem overview and ARCH notes live in client.py.
See SYSTEM: driver-client (entry: driver/client.py).
"""
import logging

logger = logging.getLogger(__name__)


class _TurnProjection:
    """The turn's Lore-domain accumulator (content, model, step count).

    # ARCH: this is NOT a transcript. The dsh session log is the canonical
    # timeline and the driver projects it on reload (`POST /session-entries`);
    # the reload==live parity obligation lives in the browser's assembler.
    #
    # What stays is what the dsh log cannot answer, because it is ours:
    # `content` (the product row's own field, read by the chat-list previews
    # through SQL truncation — never through the driver), the active model,
    # and the count of finished tool calls that an ABNORMAL end reports on
    # its halt card.
    """

    def __init__(
        self, *, assistant_msg_id: str,
        persist_content, persist_extras=None,
        persist_turn_seq=None,
        session_id: str = "",
        dsh_session_id: str | None = None,
    ) -> None:
        self.assistant_msg_id = assistant_msg_id
        # The Lore chat session this turn belongs to — threaded for the relay
        # arms that write chat_sessions (the harness title relay) and mint
        # backend-side lore events (the compaction continuation).
        self.session_id = session_id
        # The dsh session this turn runs in — stamped beside driver_seq, since
        # a seq names a boundary only inside its own session's log.
        self.dsh_session_id = dsh_session_id
        self.content_acc: list[str] = []
        self.model: str | None = None
        # The dsh log seq of this turn's `turn/end` (the terminal frame's own
        # `seq`) — with dsh_session_id, the row's link into the driver's id
        # space; stamped on every persist path when a terminal frame carried one.
        self.driver_seq: int | None = None
        # INVARIANT: the ONLY thing retained about the tool timeline is HOW
        # MANY calls finished. Why: an abnormal end's halt card reports the
        # honest position ("N tool calls"), and that count is the whole of it —
        # keeping the steps themselves would re-grow the second transcript.
        self.steps_count = 0
        self.finished = False
        self.context_usage: dict | None = None  # last {used,cap}; persisted at the terminal close
        # Set when the turn ends in an ERROR frame — distinct from a graceful
        # halt. Surfaces to the façade so turn-error telemetry fires once per
        # errored turn, not on every finished turn.
        self.errored = False
        # The halt reason + note of the abnormal end, for the turn-error telemetry row:
        # without them the row says only THAT a turn failed, never why.
        self.halt_reason = ""
        self.halt_note = ""
        # False once the turn ends in a way that must NOT finalize (error /
        # exception). The façade gates finalize() on this flag.
        self.finalize_pending = True
        # The OPEN dsh turn number (turn/start) — the lore mints' turn
        # coordinate.
        self.turn_no: int | None = None
        # The window tail: the last dsh seq relayed this turn. The anchor a
        # backend-minted lore event uses when no terminal frame exists.
        self.last_seq: int | None = None
        self._persist_content = persist_content
        self._persist_extras = persist_extras
        self._persist_turn_seq = persist_turn_seq

    def content(self) -> str:
        """The row's content: the turn's step texts, one paragraph each.

        # INVARIANT: steps join with a blank line, never back to back.
        # Why: between two steps sat a tool run the copy drops; glued, the
        # next step's first line merges into the previous step's last block
        # (a list item swallows the following paragraph).
        """
        return "\n\n".join(p.lstrip("\n").rstrip() for p in self.content_acc if p.strip())

    async def _stamp_driver_seq(self) -> None:
        """Persist the row's driver-turn seq when the terminal frame carried
        one. Skipped for turns that ended without a `turn/end` (deadline
        breach, disconnect: no seq exists) — the fork seam then walks to the
        nearest stamped ancestor instead of reading a fabricated value."""
        if self.driver_seq is not None and self._persist_turn_seq is not None:
            await self._persist_turn_seq(
                self.assistant_msg_id, self.driver_seq, self.dsh_session_id)

    async def finalize(self) -> None:
        """Persist the final assistant content.

        Called by the façade only on normal turn end. Nothing else is written:
        the turn's timeline is read back from the driver's own log.
        """
        content = self.content()
        await self._persist_content(self.assistant_msg_id, content)
        await self._stamp_driver_seq()

    async def _persist_abnormal(self, reason: str, content: str) -> None:
        """The shared abnormal write: content + the halt card naming what
        stopped the turn and how far it got.

        # INVARIANT: an abnormal end is persisted HERE, not read back from the
        # driver. Why: a client disconnect and OUR deadline breach are
        # Lore-side facts the dsh log never records — and an abnormally ended
        # turn usually has no `turn/end`, so the replay yields no entry for it
        # at all. Without this write a reload shows the text with no reason,
        # which is the silent degradation the halt card exists to prevent.
        """
        # No `type` key: the card IS the row's `halt` column — reason/steps
        # carry the shape the renderer takes.
        halt: dict = {"reason": reason}
        if self.steps_count:
            halt["steps"] = self.steps_count
        # INVARIANT(persisted): the halt column stores WHERE the live mint
        # stood — the window tail it anchored at, and the turn it belonged to
        # — whenever each is known. Why: without the stored anchor a reload
        # card's only position is the WHOLE log's tail, which drags it out of
        # its own turn and forces the newest-halted-row-only restriction (two
        # tail mints collide on seq). The stored sentence is NOT part of this:
        # the message lives in the row's `content`, so a reload card shows
        # reason + steps only.
        if self.last_seq is not None:
            halt["anchor_seq"] = self.last_seq
        if self.turn_no is not None:
            halt["turn"] = self.turn_no
        await self._persist_content(self.assistant_msg_id, content)
        await self._stamp_driver_seq()
        if self._persist_extras is not None:
            await self._persist_extras(self.assistant_msg_id, {
                "model": self.model,
                "halt": halt,
            })

    async def abnormal_finalize(self, reason: str, note: str = "") -> None:
        """Persist the turn's product on an ABNORMAL end (deadline breach, line
        unreachable, mid-stream failure, error frame).

        # ARCH: persisting the product is NOT finalize(): the context stamp
        # stays skipped (an abnormal turn has no honest final context state)
        # — but skipping the stamp never meant the work itself should be lost.

        When NOTHING was produced, `note` becomes the content — an empty
        assistant row is never an honest record (the reader cannot tell an
        empty answer from a lost one). The note is the same sentence the live
        error frame carried, so a reload shows exactly what the live user
        saw, naming the deadline/line/stream as the reason — and nothing else.

        Never raises: it runs on a turn that is already failing, and a persist
        error here must not mask the primary failure (logged — not silent).
        """
        self.halt_reason, self.halt_note = reason, note
        try:
            if not self.content():
                self.content_acc.append(note)
            await self._persist_abnormal(reason, self.content())
        except Exception:
            logger.exception(
                "abnormal persist failed msg=%s reason=%s",
                self.assistant_msg_id, reason,
            )

    async def disconnect_finalize(self) -> None:
        """Persist a partial result + position on a mid-stream client disconnect.

        A disconnect kills the turn before the agent composed a final answer, so
        `content` is often empty and (unlike the budget halts) finalize() never ran.
        Without this, a reload shows a silent empty message: the live halt never
        reached the client (it disconnected) and finalize() was skipped. We persist
        the streamed text + a `disconnected` halt card carrying how far the run got,
        so a reload says WHAT stopped and WHERE."""
        await self._persist_abnormal("disconnected", self.content())
