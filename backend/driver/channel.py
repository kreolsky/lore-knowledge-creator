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
is `_Subscription` (subscription.py); this module is the socket, the
registry and the routing into it.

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

# INVARIANT(resync): live frames are never dispatched past a pending replay.
# Why: on (re)connect the channel subscribes first, buffers any frames that
# arrive before the replay phase completes, replays from each session's last
# delivered seq, and only then dispatches the buffer — anything else would
# let a live frame outrun the gap it belongs after, and the seq-anchored
# dedup below would then DROP the gap's own replay as "already seen",
# silently losing it. The dedup rule itself: a frame with seq <= the
# session's last delivered seq is a replay/live overlap — the mints anchor
# fractional seqs, so the comparison is on floats and both sides of the
# boundary (a mint at 8.5 against last_seq 8.5) agree.

Scope boundary (deliberate): the channel keeps its per-session state IN
MEMORY. A backend restart mid-turn loses the open turn's projection — its
frames survive in the driver's log; `lore/claim` is a live push, never
replayed, so a turn claimed while no backend listened gets no rows; the
browser adopts an orphaned open turn from the messages GET's open_turn mark,
never from this channel.
"""

import asyncio
import json
import logging
from collections.abc import Callable

from driver.client import DriverLine, resolve_driver_line
from driver.subscription import _Subscription
from driver.timeline import fetch_session_entries

logger = logging.getLogger(__name__)

#: Reconnect backoff bounds — the driver is allowed to be down; the channel
#: retries while any subscription stands.
_RECONNECT_MIN_S = 0.5
_RECONNECT_MAX_S = 30.0
#: How long subscribe() waits for the driver's `subscribed` ack before
#: surfacing an explicit failure (the caller decides what that means).
_SUBSCRIBE_ACK_TIMEOUT_S = 10.0
#: Deadline sweep cadence — a breach fires within one tick of its deadline.
_WATCHDOG_TICK_S = 2.0


async def _ws_connect(url: str, headers: dict):
    """The transport seam — open the backend→driver WebSocket.

    Injected in tests (FakeConnector). The real transport is `websockets`
    (the uvicorn[standard] extra, pinned in requirements.txt because this is
    now a direct import): the 14+ asyncio client, `additional_headers`.
    """
    import websockets

    # WHY: no frame-size cap — the peer is our own driver, and a `lore/claim`
    # carries the user's text plus image data URLs (the whole attachment
    # budget). The library's 1 MiB default refused such a frame by dropping
    # the channel, and the live claim, never replayed, took its turn's rows
    # with it.
    return await websockets.connect(url, additional_headers=headers, max_size=None)


def _events_url(line: DriverLine) -> str:
    """`http(s)://host/ws/events` → `ws(s)://…` — the channel rides the same
    compose-network address the HTTP endpoints use (no host port)."""
    base = line.url
    if base.startswith("https://"):
        return base.replace("https://", "wss://", 1) + "/ws/events"
    if base.startswith("http://"):
        return base.replace("http://", "ws://", 1) + "/ws/events"
    return base + "/ws/events"


class DriverChannel:
    """The standing backend→driver event channel — one socket, subscribe per
    lore session id, reconnect + resync on loss.

    Lifecycle: `subscribe()` registers a session and anchors its dedup at the
    driver's log tail; the background worker connects (lazily, on the first
    subscription), subscribes, replays any gap, and reads. `lore/claim`
    mints the turn's rows and opens the projection; the terminal frames close
    it (graceful finalize + context stamp). Listeners (the fan-out) receive the
    relay arms' output frames in delivery order. The per-session half of all
    that is `_Subscription` (subscription.py): this class owns the socket,
    the registry and the routing into it.
    """

    def __init__(self) -> None:
        self._subs: dict[str, _Subscription] = {}
        #: In-flight subscribes — concurrent callers for one session share it.
        self._subscribing: dict[str, asyncio.Future[None]] = {}
        self._dsh_index: dict[str, _Subscription] = {}
        self._run_task: asyncio.Task | None = None
        self._watchdog_task: asyncio.Task | None = None
        self._socket = None
        self._connected = False
        self._closing = False
        self._wake = asyncio.Event()
        self._send_lock = asyncio.Lock()

    # ── public surface ──────────────────────────────────────────────────────

    async def subscribe(self, lore_session_id: str) -> None:
        """Subscribe to a session's frames — idempotent.

        Anchors the dedup at the driver's CURRENT log tail first (the past
        belongs to the reload path, not to the live channel), then registers
        the subscription and waits for the driver's ack. Raises
        DriverTimelineUnavailable (anchor fetch) or RuntimeError (ack
        timeout) — an unsubscribed session is never left half-registered.

        # INVARIANT: the anchor is fetched BEFORE the subscribe frame is
        # sent. Why: every frame pushed after registration carries a seq
        # appended after the anchor read, so the seq-anchored dedup can never
        # drop a live frame as "already replayed". The cost is a first-window
        # gap — events logged between the anchor read and the registration
        # are not pushed — which any later resync recovers through the same
        # projection (they live in the log).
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
            pending = asyncio.ensure_future(self._subscribe_once(lore_session_id))
            self._subscribing[lore_session_id] = pending

            def _forget(done: asyncio.Future[None]) -> None:
                if self._subscribing.get(lore_session_id) is done:
                    self._subscribing.pop(lore_session_id, None)

            pending.add_done_callback(_forget)
        # WHY shield: one caller's cancellation (its request went away) must
        # not cancel the subscribe the other callers wait on.
        await asyncio.shield(pending)

    async def _subscribe_once(self, lore_session_id: str) -> None:
        """subscribe()'s body — anchor, register, await the driver's ack."""
        payload = await fetch_session_entries(lore_session_id)
        sub = _Subscription(lore_session_id=lore_session_id, connected=self._connected)
        sub.last_seq = payload.get("tail_seq")
        sub.anchored = True
        self._subs[lore_session_id] = sub
        self._ensure_tasks()
        self._wake.set()
        try:
            await asyncio.wait_for(
                sub.ack.wait(), timeout=_SUBSCRIBE_ACK_TIMEOUT_S)
        except asyncio.TimeoutError as exc:
            if self._subs.get(lore_session_id) is sub:
                self._subs.pop(lore_session_id, None)
            raise RuntimeError(
                f"driver channel: no subscribe ack for {lore_session_id} "
                f"within {_SUBSCRIBE_ACK_TIMEOUT_S:g}s"
            ) from exc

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
        sock = self._socket
        if sock is not None and self._connected:
            try:
                await self._send(sock, {
                    "type": "unsubscribe", "session_id": lore_session_id,
                })
            except Exception:
                logger.warning(
                    "driver channel: unsubscribe send failed session=%s",
                    lore_session_id, exc_info=True,
                )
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
        self._closing = True
        self._wake.set()
        tasks = [t for t in (self._run_task, self._watchdog_task) if t is not None]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        # Close every listener (the None sentinel) AFTER the workers stop —
        # a consumer parked on get() must not outlive the channel.
        for sub in self._subs.values():
            for queue in sub.listeners:
                queue.put_nowait(None)
        sock, self._socket = self._socket, None
        if sock is not None:
            try:
                await sock.close()
            except Exception:
                # WHY: shutdown path — the socket is already dead or dying;
                # teardown must run on, there is nothing left to salvage.
                pass

    # ── the connection worker ───────────────────────────────────────────────

    def _ensure_tasks(self) -> None:
        if self._closing:
            return
        if self._run_task is None or self._run_task.done():
            self._run_task = asyncio.ensure_future(self._run())
        if self._watchdog_task is None or self._watchdog_task.done():
            self._watchdog_task = asyncio.ensure_future(self._watchdog())

    async def _run(self) -> None:
        backoff = _RECONNECT_MIN_S
        while not self._closing and self._subs:
            line = await resolve_driver_line()
            if line is None:
                logger.warning(
                    "driver channel: line unconfigured; subscription idle")
                await self._backoff_sleep(backoff)
                backoff = min(backoff * 2, _RECONNECT_MAX_S)
                continue
            try:
                sock = await _ws_connect(
                    _events_url(line), {"X-Driver-Secret": line.secret})
            except Exception as exc:
                logger.warning(
                    "driver channel: connect failed (%s); retrying", exc)
                await self._backoff_sleep(backoff)
                backoff = min(backoff * 2, _RECONNECT_MAX_S)
                continue
            try:
                await self._on_connection(line, sock)
                backoff = _RECONNECT_MIN_S
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.warning("driver channel: connection ended (%s)", exc)
            finally:
                self._set_connected(False)
                try:
                    await sock.close()
                except Exception:
                    # WHY: the connection just ended (logged above) — a close
                    # failure on the dead socket needs no second report.
                    pass
                self._socket = None
            await self._backoff_sleep(backoff)
            backoff = min(backoff * 2, _RECONNECT_MAX_S)

    async def _on_connection(self, line: DriverLine, sock) -> None:
        """One socket's lifetime: subscribe everything, resync the gaps,
        then read — the resync INVARIANT's ordering lives here."""
        self._socket = sock
        buffered = await self._subscribe_phase(line, sock)
        await self._resync_all(line)
        for raw in buffered:
            await self._route(raw)
        self._set_connected(True)
        logger.info(
            "driver channel: connected, %d session(s) subscribed", len(self._subs))

        recv_task = asyncio.ensure_future(sock.recv())
        wake_task = asyncio.ensure_future(self._wake.wait())
        try:
            # WHY: _closing ends the read loop too — a cancel swallowed below
            # this frame must not park the worker forever and hang aclose().
            while not self._closing:
                await asyncio.wait(
                    {recv_task, wake_task}, return_when=asyncio.FIRST_COMPLETED)
                fired_wake = wake_task.done()
                if fired_wake:
                    self._wake.clear()
                    wake_task = asyncio.ensure_future(self._wake.wait())
                if recv_task.done():
                    # Exceptions propagate: the socket died (reconnect).
                    raw = recv_task.result()
                    recv_task = asyncio.ensure_future(sock.recv())
                    await self._route(raw)
                if fired_wake:
                    await self._send_new_subscribes(sock)
        finally:
            recv_task.cancel()
            wake_task.cancel()

    async def _subscribe_phase(self, line: DriverLine, sock) -> list[str]:
        """(Re)subscribe every standing session on THIS socket, awaiting each
        ack inline. Frames that arrive while acks are pending are BUFFERED —
        the replay must apply first (the resync INVARIANT)."""
        del line  # the socket is already authorized; the line is resync's
        pending: set[str] = set()
        for sub in list(self._subs.values()):
            try:
                await self._send(sock, {
                    "type": "subscribe", "session_id": sub.lore_session_id,
                })
            except Exception as exc:
                raise ConnectionError(f"subscribe send failed: {exc}") from exc
            pending.add(sub.lore_session_id)
        buffered: list[str] = []
        deadline = asyncio.get_event_loop().time() + _SUBSCRIBE_ACK_TIMEOUT_S
        while pending:
            remaining = deadline - asyncio.get_event_loop().time()
            if remaining <= 0:
                raise ConnectionError(
                    f"subscribe ack timeout: {sorted(pending)}")
            try:
                raw = await asyncio.wait_for(sock.recv(), remaining)
            except asyncio.TimeoutError as exc:
                raise ConnectionError(
                    f"subscribe ack timeout: {sorted(pending)}") from exc
            msg = _loads(raw)
            if (isinstance(msg, dict) and msg.get("type") == "subscribed"
                    and msg.get("session_id") in pending):
                self._handle_subscribed(msg)
                pending.discard(str(msg.get("session_id")))
            else:
                buffered.append(raw)
        return buffered

    async def _resync_all(self, line: DriverLine) -> None:
        """Replay every session's gap through the SAME dispatch the live
        frames take — since each sub's last delivered seq (the projection's
        since_seq). A failed replay is logged and skipped: the
        frames live in the driver's log and the next reconnect retries; the
        connection itself must not die over one session's read.

        # WHY: a driver CRASH (SIGKILL mid-turn) is closed by THIS path, not
        # by the 300s no-progress grace: the plugin's log read balances a
        # non-live session with dsh's interrupted-turn closers, so the
        # replayed turn/end + halt mint close the turn and persist the halt
        # as soon as the channel reconnects (measured on gray:
        # 6–11s after the kill). The `[lore-skills] restore failed …
        # not found` line the driver logs on a session's FIRST turn is the
        # skill-activation restore, not a lost session.

        The transport terminal rides the same replay: the plugin appends a
        seq-anchored turn_closed per closed turn of a NON-live session, so a
        turn that ended live before the gap (its best-effort push lost) and
        a turn/end lost mid-gap both reach the browser through _dispatch_
        frame's terminal arm — no post-replay re-mint exists.
        """
        for sub in list(self._subs.values()):
            if not sub.anchored:
                continue
            # WHY: last_seq None means nothing of this log was delivered (an
            # empty log at the anchor), so the gap IS the whole log —
            # since_seq omitted replays it all.
            try:
                payload = await fetch_session_entries(
                    sub.lore_session_id, line=line, since_seq=sub.last_seq)
            except Exception:
                logger.warning(
                    "driver channel: resync replay failed session=%s "
                    "(retrying on next reconnect)", sub.lore_session_id,
                    exc_info=True,
                )
                continue
            for turn in payload.get("turns") or []:
                for frame in turn.get("frames") or []:
                    if isinstance(frame, dict):
                        await sub.dispatch_frame(frame)

    async def _send_new_subscribes(self, sock) -> None:
        """Subscriptions registered while connected: send their subscribe
        (the ack arrives through the normal routing)."""
        for sub in list(self._subs.values()):
            if sub.subscribed:
                continue
            try:
                await self._send(sock, {
                    "type": "subscribe", "session_id": sub.lore_session_id,
                })
            except Exception:
                logger.warning(
                    "driver channel: late subscribe send failed session=%s",
                    sub.lore_session_id, exc_info=True,
                )
                return  # the socket is dying; the reconnect path re-subscribes

    # ── routing ─────────────────────────────────────────────────────────────

    def _handle_subscribed(self, msg: dict) -> None:
        session_id = str(msg.get("session_id") or "")
        sub = self._subs.get(session_id)
        if sub is None:
            return  # unsubscribed while the ack was in flight
        self._rekey(sub, msg.get("dsh_session_id"))
        sub.subscribed = True
        sub.ack.set()

    def _rekey(self, sub: _Subscription, dsh_id: object) -> None:
        if sub.dsh_session_id and sub.dsh_session_id in self._dsh_index:
            self._dsh_index.pop(sub.dsh_session_id, None)
        sub.dsh_session_id = str(dsh_id) if dsh_id else None
        if sub.dsh_session_id:
            self._dsh_index[sub.dsh_session_id] = sub

    async def _route(self, raw: str) -> None:
        msg = _loads(raw)
        if not isinstance(msg, dict):
            logger.warning("driver channel: non-dict frame dropped: %r", raw)
            return
        mtype = msg.get("type")
        if mtype == "subscribed":
            self._handle_subscribed(msg)
            return
        if mtype == "unsubscribed":
            return  # our own unsubscribe's ack — state already dropped
        if mtype == "error":
            # Socket-level protocol error (malformed client frame and the
            # like) — never a turn error: turn errors ride session_frame.
            logger.warning(
                "driver channel: protocol error frame: %s", msg.get("message"))
            return
        if mtype == "session_frame":
            sub = self._dsh_index.get(str(msg.get("session_id") or ""))
            if sub is None:
                logger.debug(
                    "driver channel: frame for unrouted session %s dropped",
                    msg.get("session_id"),
                )
                return
            frame = msg.get("frame")
            if isinstance(frame, dict):
                await sub.dispatch_frame(frame)
            return
        logger.warning("driver channel: unknown control frame dropped: %r", msg)

    # ── the deadline watchdog ───────────────────────────────────────────────

    async def _watchdog(self) -> None:
        while not self._closing:
            await asyncio.sleep(_WATCHDOG_TICK_S)
            for sub in list(self._subs.values()):
                turn = sub.turn
                if turn is None or turn.deadline.remaining() > 0:
                    continue
                await sub.breach(turn)

    # ── small pieces ────────────────────────────────────────────────────────

    def _set_connected(self, flag: bool) -> None:
        """Connected-state transitions re-evaluate every open turn's deadline
        pause — a disconnect is an UNOBSERVABLE channel, not a dead turn (the
        grant cap still bounds the total pause)."""
        self._connected = flag
        for sub in self._subs.values():
            sub.set_connected(flag)

    async def _send(self, sock, msg: dict) -> None:
        async with self._send_lock:
            await sock.send(json.dumps(msg))

    async def _backoff_sleep(self, seconds: float) -> None:
        """Backoff that a new subscription can interrupt (subscribe while the
        driver is down must not wait out the whole backoff)."""
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=seconds)
            self._wake.clear()
        except asyncio.TimeoutError:
            # WHY: the timeout IS the sleep completing uninterrupted — the
            # normal path, not an error (a wake event pre-empts it).
            pass


def _loads(raw: str) -> object:
    try:
        return json.loads(raw)
    except ValueError:
        return None


_channel: DriverChannel | None = None


def get_driver_channel() -> DriverChannel:
    """The process-wide channel (lazily built — a deployment with no harness
    sessions opens no socket)."""
    global _channel
    if _channel is None:
        _channel = DriverChannel()
    return _channel
