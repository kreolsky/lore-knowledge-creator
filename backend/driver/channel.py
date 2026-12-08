"""Driver event channel — the backend's standing subscription to the
driver's /ws/events endpoint.

Subsystem overview and ARCH notes live in client.py.
See SYSTEM: driver-client (entry: driver/client.py).

The driver owns the turn lifecycle; the backend holds ONE WebSocket to the
driver, subscribes per lore session id, and receives every frame the driver's
standing channel mints — ENVELOPED as ``{type:'session_frame', session_id:<dsh
id>, frame}`` (the frame itself carries no session attribution, so the shared
socket could not route a bare one; the frame inside is mapEvent verbatim).
Received frames flow through the relay arms (frames._relay_frame): no
per-turn HTTP — the accumulation, the persistence and the done/error products
live there. The per-session half of this channel — the dedup, the claim that
opens a turn, the dispatch into the arms, the close and the deadline breach —
is `_Subscription` (subscription.py); the running half — the socket, the
subscribe/resync handshake, the routing into the registry and the deadline
sweep — is `_ConnectionWorker` (connection.py); this module is the registry
and the public surface.

# ARCH: the channel is the driver-owned lifecycle's backend half. A turn is:
# the turn path POSTs /followup (dsh queues it in the session's inbox); when
# dsh claims it the plugin pushes `lore/claim` carrying the send's prep facts,
# and HERE (the session's `_Subscription`) the row pair is minted, the
# preamble emitted and the turn's projection opened; the driver pushes the
# turn's frames; the projection persists them. Live/reload parity is by
# construction — the channel relays the same mints, and a reconnect resyncs
# through the SAME projection the reload reads (POST /session-entries with
# since_seq = the last delivered seq; the projection replays the open turn as
# a ReplayedTurn with no end_seq, so a mid-turn gap CONTINUES the live
# projection rather than building a second timeline).
# The resync INVARIANT lives with its enforcer, `_on_connection`
# (connection.py).

Scope boundary (deliberate): the channel keeps its per-session state IN
MEMORY. A backend restart mid-turn loses the open turn's projection — its
frames survive in the driver's log; `lore/claim` is a live push, never
replayed, so a turn claimed while no backend listened gets no rows; the
browser adopts an orphaned open turn from the messages GET's open_turn mark,
never from this channel.
"""

import asyncio
import logging
from collections.abc import Callable

from driver.connection import _ConnectionWorker
from driver.subscription import _Subscription

logger = logging.getLogger(__name__)


class DriverChannel:
    """The standing backend→driver event channel — one socket, subscribe per
    lore session id, reconnect + resync on loss.

    Lifecycle: `subscribe()` registers a session and anchors its dedup at the
    driver's log tail; the connection worker (`_ConnectionWorker`,
    connection.py) connects (lazily, on the first subscription), subscribes,
    replays any gap, and reads. `lore/claim`
    mints the turn's rows and opens the projection; the terminal frames close
    it (graceful finalize + context stamp). Listeners (the fan-out) receive the
    relay arms' output frames in delivery order. The per-session half of all
    that is `_Subscription` (subscription.py), the running half is the
    worker: this class owns the registry and the public surface.
    """

    def __init__(self) -> None:
        self._subs: dict[str, _Subscription] = {}
        #: In-flight subscribes — concurrent callers for one session share it.
        self._subscribing: dict[str, asyncio.Future[None]] = {}
        self._dsh_index: dict[str, _Subscription] = {}
        self._worker = _ConnectionWorker(
            subs=self._subs, dsh_index=self._dsh_index)

    # ── public surface ──────────────────────────────────────────────────────

    async def subscribe(self, lore_session_id: str) -> None:
        """Subscribe to a session's frames — idempotent.

        Anchors the dedup at the driver's CURRENT log tail first (the past
        belongs to the reload path, not to the live channel), then registers
        the subscription and waits for the driver's ack. Raises
        DriverTimelineUnavailable (anchor fetch) or RuntimeError (ack
        timeout) — an unsubscribed session is never left half-registered.

        The anchor-before-subscribe rule: _ConnectionWorker.subscribe_once.
        """
        # INVARIANT(data-loss): one subscribe per session at a time — a concurrent caller
        # awaits the in-flight one. Why: two concurrent subscribes of one
        # session both passed the `in self._subs` check before either
        # registered; the second sub replaced the first, the first's ack
        # never came, and its timeout popped the LIVE subscription — a failed
        # request and a session left with no frames (its turn's content is
        # never persisted).
        pending = self._subscribing.get(lore_session_id)
        if pending is None:
            if lore_session_id in self._subs:
                return
            pending = asyncio.ensure_future(
                self._worker.subscribe_once(lore_session_id))
            self._subscribing[lore_session_id] = pending

            def _forget(done: asyncio.Future[None]) -> None:
                if self._subscribing.get(lore_session_id) is done:
                    self._subscribing.pop(lore_session_id, None)

            pending.add_done_callback(_forget)
        # WHY shield: one caller's cancellation (its request went away) must
        # not cancel the subscribe the other callers wait on.
        await asyncio.shield(pending)

    async def unsubscribe(self, lore_session_id: str) -> None:
        """Drop a session's subscription.

        Mid-turn this is the client-disconnect semantics — persist the
        partial product + a `disconnected` halt card (a reload must not show
        a silent empty message) — plus a best-effort POST /stop so the turn
        the backend stopped listening to is cancelled driver-side, not left
        running into an unread log.
        """
        sub = self._subs.pop(lore_session_id, None)
        if sub is None:
            return
        sub.held_start = None
        # Close the listeners FIRST (the None sentinel — see add_listener):
        # the fan-out pumps below may block in queue.get() while the disconnect
        # finalize below runs its own awaits.
        for queue in sub.listeners:
            queue.put_nowait(None)
        if sub.dsh_session_id:
            self._dsh_index.pop(sub.dsh_session_id, None)
        await self._worker.send_unsubscribe(lore_session_id)
        if sub.turn is not None:
            turn, sub.turn = sub.turn, None
            try:
                await turn.projection.disconnect_finalize()
            except Exception:
                logger.exception(
                    "driver channel: disconnect persist failed session=%s",
                    lore_session_id,
                )
            await sub.stop_quietly()

    def add_listener(
        self, lore_session_id: str,
    ) -> tuple[asyncio.Queue, Callable[[], None]]:
        """Receive this session's relayed frames (the relay arms' OUTPUT —
        mints, done and error frames included) in delivery order. The remove
        closure detaches.

        WHY(listener-close): the queue yields None as the CLOSE signal —
        bound-breach drop, session unsubscribe, or channel close. The
        consumer (the fan-out pump) parks on get(); without an
        explicit close it would hang past the listener's death while frames
        continue flowing to nobody. Frames queued before the close still
        deliver first (order is never violated by the close); the
        subscription itself may OUTLIVE the listener (a bound-breach drop
        detaches the queue only — a later add_listener re-attaches).
        """
        sub = self._subs.get(lore_session_id)
        if sub is None:
            raise RuntimeError(
                f"driver channel: listener on unsubscribed session {lore_session_id}")
        queue: asyncio.Queue = asyncio.Queue()
        sub.listeners.add(queue)

        def remove() -> None:
            sub.listeners.discard(queue)

        return queue, remove

    async def aclose(self) -> None:
        """Tear the channel down (tests, process shutdown)."""
        await self._worker.aclose()


_channel: DriverChannel | None = None


def get_driver_channel() -> DriverChannel:
    """The process-wide channel (lazily built — a deployment with no harness
    sessions opens no socket)."""
    global _channel
    if _channel is None:
        _channel = DriverChannel()
    return _channel
