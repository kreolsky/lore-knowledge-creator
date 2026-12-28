"""Driver timeline fetchers — the session-entries projection + the turn RPCs.

Subsystem overview and ARCH notes live in client.py.
See SYSTEM: driver-client (entry: driver/client.py).
"""
import logging
import math

import http_clients
import httpx
from json_off_loop import read_json

from driver.client import (
    DRIVER_LINE_NAME,
    DriverLine,
    DriverLineUnreachable,
    DriverSecretMismatch,
    resolve_driver_line,
)

logger = logging.getLogger(__name__)

# The driver-RPC budgets. Every driver site shares ONE pool client
# ("driver", SYSTEM: http-clients), so every request passes its own timeout=
# PER CALL — the pool's build-time default is whichever site warmed it first
# and must never become another site's budget.
_SESSION_ENTRIES_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_STOP_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
_FOLLOWUP_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
# WHY short: the chat list waits on it, and its failure only drops a mark.
_RUNNING_TIMEOUT = httpx.Timeout(3.0, connect=2.0)


class DriverTimelineUnavailable(RuntimeError):
    """The driver could not serve a session's timeline.

    # INVARIANT: a thread whose timeline cannot be read renders as an EXPLICIT
    # error, never as an empty chat. Why: the transcript now lives in the
    # driver's log, so a driver outage is a READ failure — and no silent
    # degradation means the reader must never be shown "no messages" for
    # "could not load messages".
    """


async def _post_entries(ln: DriverLine, path: str, payload: dict) -> httpx.Response:
    """POST one replay read to the driver, on the shared pool with its own budget."""
    client = http_clients.get_http_client("driver", timeout=_SESSION_ENTRIES_TIMEOUT)
    return await client.post(
        f"{ln.url}{path}", json=payload, timeout=_SESSION_ENTRIES_TIMEOUT,
        headers={"Content-Type": "application/json", "X-Driver-Secret": ln.secret})


async def _read_replay(resp: httpx.Response, *, light: bool = False) -> dict:
    """The ReplayedSession in a driver reply; a non-2xx status raises."""
    resp.raise_for_status()
    reply = await read_json(resp) or {}
    return {
        "turns": list(reply.get("turns") or []),
        "tail_seq": reply.get("tail_seq"),
        **({"tool_lists": reply.get("tool_lists") or {}} if light else {}),
    }


async def fetch_session_entries(
    session_id: str, line: DriverLine | None = None,
    *, since_seq: float | None = None,
    end_seqs: list[int] | None = None, anchor_seqs: list[int] | None = None,
    light: bool = False,
) -> dict:
    """The driver's projection of one session's dsh log — the ReplayedSession.

    This is the reload half of the relay: the timeline the live stream showed
    is rebuilt from the canonical session log by the plugin (which owns the
    projection, pinned with the harness sha), never from a Lore-side copy.

    `since_seq` is the RESYNC boundary — the last frame seq a consumer already delivered: the reply
    keeps only frames with seq > since_seq, and a never-ended turn yields an
    OPEN ReplayedTurn (no `end_seq`) instead of dropping, so a consumer
    reconnecting mid-turn recovers the gap through the SAME projection the
    reload reads. Omitted (None): the whole session (the reload shape).

    `end_seqs` / `anchor_seqs` narrow the reply to the turns ending at, or holding
    a frame at, one of these seqs; the open turn always comes. Both omitted: every
    turn. Two empty lists: only the open turn and `tail_seq`.

    `light` drops the repeated weight (plugin entries.ts lightenReplay): a
    `request/header` frame names its tool list by a key of the reply's `tool_lists`
    — an extra key only this read returns — and a message with its own `usage` has no `stream`.

    Returns the plugin's whole reply — `{turns: [...], tail_seq: int|None}`
    (the ReplayedSession shape; each turn is `{frames, end_seqs, end_seq?}`: one turn
    may join several dsh turns, `end_seqs` names the end of each closed one). `tail_seq`
    is the log's last event seq regardless of `since_seq`: the anchor a
    turn-less lore mint uses when no terminal frame exists (the reload
    `lore/halt` for an abnormally ended turn). An older plugin
    replies without `tail_seq` — read as None, which mints no turn-less halt.
    """
    ln = line if line is not None else await resolve_driver_line()
    if ln is None or not ln.secret:
        raise DriverTimelineUnavailable("agent driver line not configured")
    if since_seq is not None and not math.isfinite(since_seq):
        raise DriverTimelineUnavailable(f"since_seq must be finite, got {since_seq!r}")
    optional = {"since_seq": since_seq, "end_seqs": end_seqs, "anchor_seqs": anchor_seqs}
    payload = {"session_id": session_id,
               **{k: v for k, v in optional.items() if v is not None},
               **({"light": True} if light else {})}
    try:
        resp = await _post_entries(ln, "/session-entries", payload)
        return await _read_replay(resp, light=light)
    except DriverTimelineUnavailable:
        raise
    except Exception as exc:
        raise DriverTimelineUnavailable(str(exc)) from exc


class DriverChildRefused(RuntimeError):
    """The driver refused to replay a child session — the line ANSWERED
    (never a transport failure). `status` is the driver's own: 404 = no
    `subagent/catalog` fact in THIS parent's log names the child (a guessed
    id, another user's run, an external child with no local log); 410 =
    cataloged, but the child's log is gone (dsh retention). The caller
    passes each through as its own status: the two mean different things to
    the reader — a run that is not theirs to open vs a run that was deleted.
    """

    def __init__(self, status: int, detail: str) -> None:
        self.status = status
        self.detail = detail
        super().__init__(f"child-entries refused HTTP {status}: {detail}")


async def fetch_child_entries(
    session_id: str, child_id: str, line: DriverLine | None = None,
) -> dict:
    """POST /child-entries — the driver's replay of one subagent child's OWN
    log (the ReplayedSession `{turns, tail_seq}`, the fetch_session_entries
    shape), read for the parent chat's reader.

    The driver owns the ownership proof: a reply exists only when the child
    id is named by a `subagent/catalog` fact in THAT parent's full log
    (plugin sessions.ts childEntries) — a guessed child id from another
    user's run fails THERE, after the caller already proved it may read the
    parent. A 404 or 410 raises DriverChildRefused carrying the driver's
    status; every other failure — the line unconfigured or down, a secret
    mismatch, a 5xx, a malformed reply — raises DriverTimelineUnavailable
    (the fetch_session_entries wrap: an unreadable transcript is an explicit
    error, never an empty one).
    """
    ln = line if line is not None else await resolve_driver_line()
    if ln is None or not ln.secret:
        raise DriverTimelineUnavailable("agent driver line not configured")
    try:
        resp = await _post_entries(
            ln, "/child-entries", {"session_id": session_id, "child_id": child_id})
        # The two honest refusals — named, never folded into "unreachable".
        if resp.status_code in (404, 410):
            raise DriverChildRefused(resp.status_code, _reply_detail(resp))
        return await _read_replay(resp)
    except (DriverTimelineUnavailable, DriverChildRefused):
        raise
    except Exception as exc:
        raise DriverTimelineUnavailable(str(exc)) from exc


async def post_stop(
    lore_session_id: str, line: DriverLine | None = None, *, return_queue: bool = False,
) -> dict:
    """POST /stop — cancel the session's driver-owned turn (the plugin's
    ONE `agent.cancel` arm). Idempotent
    driver-side: a session with no turn in flight answers {stopped: false}.
    `return_queue` (the person's Stop only) also empties the session's inbox
    and answers its messages as `returned` ({text, images, files} in send order);
    without it the queue stays parked.

    The channel's deadline breach, unsubscribe, and the browser's Stop call
    this: a turn the backend has declared dead (or stopped listening to)
    must be cancelled DRIVER-side too, not merely abandoned. A down driver
    raises DriverLineUnreachable — the channel's callers log and swallow it
    (best-effort), the browser's Stop surfaces it as a 502.
    """
    ln = line if line is not None else await resolve_driver_line()
    if ln is None or not ln.secret:
        raise DriverLineUnreachable(
            DRIVER_LINE_NAME, "driver line not configured; refusing to call driver service")
    url = f"{ln.url}/stop"
    headers = {"Content-Type": "application/json", "X-Driver-Secret": ln.secret}
    try:
        client = http_clients.get_http_client("driver", timeout=_STOP_TIMEOUT)
        resp = await client.post(
            url, json={"session_id": lore_session_id, "return_queue": return_queue},
            headers=headers, timeout=_STOP_TIMEOUT)
        # 401 is the secret mismatch — named, never "unreachable".
        if resp.status_code == 401:
            raise DriverSecretMismatch(ln.name)
        resp.raise_for_status()
        reply = resp.json()
        if not isinstance(reply, dict):
            raise ValueError(f"malformed stop reply: {reply!r}")
        return reply
    except DriverSecretMismatch:
        raise
    except Exception as exc:
        raise DriverLineUnreachable(ln.name, str(exc)) from exc


class DriverForkUnresolvable(RuntimeError):
    """The driver refused to seed a branch log — the named (session, seq)
    does not resolve to a `turn/end` boundary in the source log (a stale
    stamp, a pruned log, a pre-harness chain).

    Distinct from DriverLineUnreachable: the line ANSWERED — the branch point
    is the problem. The caller answers the 422 wording family ("branch point
    not resolvable"), never a 5xx.
    """


async def post_session_fork(
    source_dsh_id: str, seq: int, new_lore_id: str,
    line: DriverLine | None = None,
) -> dict:
    """POST /session-fork — seed a branch's own dsh log under its Lore id.

    The lazy-seed half of the branch model: a session carved out of
    a legacy tree (the migration) or forked via /branches carries
    seed_source_session + seed_source_seq, and its FIRST completion calls
    this BEFORE the turn — the plugin seeds a fresh dsh session under
    new_lore_id from the source log's events up to seq (buildForkSeed; the
    prefix keeps its seqs, so the copied rows' stamps resolve in the
    branch's own log on reload). Idempotent driver-side: a log that already
    exists answers 200 without re-seeding (the crash-window contract).
    Reply `{ok: true[, existed: true]}`; a 422 raises
    DriverForkUnresolvable, 401 DriverSecretMismatch, anything else
    DriverLineUnreachable (the post_stop wrap).
    """
    ln = line if line is not None else await resolve_driver_line()
    if ln is None or not ln.secret:
        raise DriverLineUnreachable(
            DRIVER_LINE_NAME, "driver line not configured; refusing to call driver service")
    url = f"{ln.url}/session-fork"
    headers = {"Content-Type": "application/json", "X-Driver-Secret": ln.secret}
    try:
        client = http_clients.get_http_client("driver", timeout=_SESSION_ENTRIES_TIMEOUT)
        resp = await client.post(
            url,
            json={"source_dsh_id": source_dsh_id, "seq": seq,
                  "new_lore_id": new_lore_id},
            headers=headers, timeout=_SESSION_ENTRIES_TIMEOUT,
        )
        # 401 is the secret mismatch — named, never "unreachable".
        if resp.status_code == 401:
            raise DriverSecretMismatch(ln.name)
        # 422 is the plugin's honest refusal (the boundary guard), never a
        # transport failure.
        if resp.status_code == 422:
            raise DriverForkUnresolvable(f"session-fork refused: {resp.text}")
        resp.raise_for_status()
        reply = resp.json()
        if not isinstance(reply, dict):
            raise ValueError(f"malformed session-fork reply: {reply!r}")
        return reply
    except DriverSecretMismatch:
        raise
    except DriverForkUnresolvable:
        raise
    except Exception as exc:
        raise DriverLineUnreachable(ln.name, str(exc)) from exc


class DriverTurnRefused(RuntimeError):
    """The driver refused to queue a send — the turn's config is unusable (no
    model, no gateway). Nothing was queued; the message is the reason the
    person reads (the caller answers 422 with it)."""


async def post_followup(payload: dict, line: DriverLine | None = None) -> dict:
    """POST /followup — queue one send into the session's dsh inbox.

    The reply is `{accepted, dsh_session_id, message_id, lore_session_id}`;
    the turn runs when dsh claims the message, and its frames flow on
    /ws/events (the standing channel), not on this response. A busy session
    queues — the driver never answers 409. A 422 is the config refusal
    (DriverTurnRefused), 401 DriverSecretMismatch, any other failure
    DriverLineUnreachable (the post_stop wrap).
    """
    ln = line if line is not None else await resolve_driver_line()
    if ln is None or not ln.secret:
        raise DriverLineUnreachable(
            DRIVER_LINE_NAME, "driver line not configured; refusing to call driver service")
    url = f"{ln.url}/followup"
    headers = {"Content-Type": "application/json", "X-Driver-Secret": ln.secret}
    try:
        client = http_clients.get_http_client("driver", timeout=_FOLLOWUP_TIMEOUT)
        resp = await client.post(
            url, json=payload, headers=headers, timeout=_FOLLOWUP_TIMEOUT)
    except Exception as exc:
        raise DriverLineUnreachable(ln.name, str(exc)) from exc
    if resp.status_code == 401:
        raise DriverSecretMismatch(ln.name)
    if resp.status_code == 422:
        raise DriverTurnRefused(_reply_detail(resp))
    if resp.status_code >= 400:
        raise DriverLineUnreachable(
            ln.name, f"followup HTTP {resp.status_code}: {resp.text[:200]}")
    try:
        reply = resp.json()
    except Exception as exc:
        raise DriverLineUnreachable(ln.name, f"malformed followup reply: {exc}") from exc
    if not isinstance(reply, dict) or not reply.get("accepted"):
        raise DriverLineUnreachable(ln.name, f"malformed followup reply: {reply!r}")
    return reply


def _reply_detail(resp: httpx.Response) -> str:
    """A refusal's reason — the JSON `detail`, else the body text."""
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:500]
    if isinstance(body, dict) and isinstance(body.get("detail"), str):
        return body["detail"]
    return resp.text[:500]


async def post_inbox_discard(
    driver_session_id: str, message_id: str, line: DriverLine | None = None,
) -> bool:
    """POST /inbox/discard — remove a queued message from the session's dsh
    inbox. False when it was claimed (or never queued) in the meantime — not
    an error: its claim and its turn are the user's feedback. 401 raises
    DriverSecretMismatch, anything else DriverLineUnreachable."""
    ln = line if line is not None else await resolve_driver_line()
    if ln is None or not ln.secret:
        raise DriverLineUnreachable(
            DRIVER_LINE_NAME, "driver line not configured; refusing to call driver service")
    url = f"{ln.url}/inbox/discard"
    headers = {"Content-Type": "application/json", "X-Driver-Secret": ln.secret}
    try:
        client = http_clients.get_http_client("driver", timeout=_STOP_TIMEOUT)
        resp = await client.post(
            url, json={"session_id": driver_session_id, "message_id": message_id},
            headers=headers, timeout=_STOP_TIMEOUT)
        if resp.status_code == 401:
            raise DriverSecretMismatch(ln.name)
        resp.raise_for_status()
        reply = resp.json()
        if not isinstance(reply, dict):
            raise ValueError(f"malformed discard reply: {reply!r}")
        return bool(reply.get("removed"))
    except DriverSecretMismatch:
        raise
    except Exception as exc:
        raise DriverLineUnreachable(ln.name, str(exc)) from exc


async def fetch_session_status(
    driver_session_id: str, line: DriverLine | None = None,
) -> dict:
    """GET /session-status — the live agent's `{status, queue, seq}`: dsh's
    idle/running status, its next-turn queue (the inbox projection's wire
    view) and the seq that snapshot includes. No live agent ⇒ idle, empty
    queue. Any failure raises DriverTimelineUnavailable — the reload reads
    status beside the timeline, and an unreadable status is the same
    explicit failure as an unreadable timeline."""
    ln = line if line is not None else await resolve_driver_line()
    if ln is None or not ln.secret:
        raise DriverTimelineUnavailable("agent driver line not configured")
    url = f"{ln.url}/session-status"
    headers = {"X-Driver-Secret": ln.secret}
    try:
        client = http_clients.get_http_client("driver", timeout=_STOP_TIMEOUT)
        resp = await client.get(
            url, params={"session_id": driver_session_id}, headers=headers,
            timeout=_STOP_TIMEOUT)
        resp.raise_for_status()
        reply = resp.json()
        if not isinstance(reply, dict):
            raise ValueError(f"malformed session-status reply: {reply!r}")
        return {
            "status": str(reply.get("status") or "idle"),
            "queue": list(reply.get("queue") or []),
            "seq": reply.get("seq"),
        }
    except Exception as exc:
        raise DriverTimelineUnavailable(str(exc)) from exc


async def fetch_running_sessions(driver_session_ids: list[str]) -> set[str]:
    """POST /running-sessions — the subset of these driver session ids whose
    dsh agent runs a turn (the chat list's 'working' mark). Any failure raises
    DriverTimelineUnavailable; the caller decides what a missing mark costs."""
    if not driver_session_ids:
        return set()
    ln = await resolve_driver_line()
    if ln is None or not ln.secret:
        raise DriverTimelineUnavailable("agent driver line not configured")
    try:
        client = http_clients.get_http_client("driver", timeout=_RUNNING_TIMEOUT)
        resp = await client.post(
            f"{ln.url}/running-sessions", json={"session_ids": driver_session_ids},
            headers={"X-Driver-Secret": ln.secret}, timeout=_RUNNING_TIMEOUT)
        resp.raise_for_status()
        running = resp.json().get("running")
        if not isinstance(running, list):
            raise ValueError(f"malformed running-sessions reply: {running!r}")
        return {str(i) for i in running}
    except Exception as exc:
        # WHY the type: a refused connect stringifies to "" — the log needs a reason.
        raise DriverTimelineUnavailable(f"{type(exc).__name__}: {exc}") from exc
