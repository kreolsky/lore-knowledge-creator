"""Driver frame relay — the live per-kind frame arms (frame DICTS — the WS vocabulary).

Subsystem overview and ARCH notes live in client.py.
See SYSTEM: driver-client (entry: driver/client.py).

# ARCH: the relay is not a
# VOCABULARY. The plugin emits every dsh event verbatim (`dsh_event` frames)
# plus the lore mints anchored in dsh events, and the BROWSER assembles the
# conversation from them. What remains here is the backend's own share:
# ACCUMULATION — the facts the dsh log cannot answer (content, model,
# context_usage, the finished-call count, the driver_seq stamp) are read off
# the verbatim frames as they pass, keyed on what they persist; and the
# lore mints whose facts are backend products (`lore/compaction-mint` — the
# continuation-chat outcome — and `lore/halt` for a turn that ended WITHOUT a
# dsh terminal event: deadline breach, unreachable line, stream failure).
# An unknown frame relays byte-identical; a KNOWN dsh kind whose shape the
# accumulation arm cannot read DEGRADES and is logged — it never raises (a
# turn/start without an int turn logs a warning and keeps the previous
# coordinate, an unreadable chunk accumulates nothing). Why: one mis-shaped
# event must not kill a live turn, so the accumulated row may be incomplete
# while the verbatim relay still reaches the browser.
"""
import logging
import re

# The persistence writes are read through the OWNING module's attribute at
# call time (never a top-level `from driver.persistence import …` — a frozen
# binding makes a patch on `driver.persistence._persist_session_title`
# succeed while inert), so tests string-patch the owner and both consumers
# (this module and the subscription) see the fake. Same for the compaction
# mint — the reload/mint tests patch `driver.compaction.mint_compaction_chats`.
from driver import compaction, persistence
from driver.lore_events import _lore_event
from driver.projection import _TurnProjection

logger = logging.getLogger(__name__)


async def _relay_frame(turn: _TurnProjection, ev: dict) -> list[dict]:
    """Advance the projection over ONE driver frame and return its frames
    (dicts — the WS frame vocabulary).

    The default is the RELAY: a frame passes to the browser byte-identical.
    The arms below exist only for the backend's OWN share (the module ARCH
    note): accumulation off the verbatim frames, the two backend-product lore
    mints, and the title write."""
    etype = ev.get("type")
    if etype == "dsh_event":
        return await _dsh_event_arm(turn, ev)
    if etype in ("model_update", "context_usage"):
        return _accumulate_frame(turn, ev)
    if etype == "error":
        return await _driver_error_frame(turn, ev)
    # THE RELAY: any other type passes to the browser byte-identical. Nothing
    # is dropped for being unrendered — the lore frames from the plugin ride
    # here, and so would a typed frame from a future driver.
    return [ev]


def _message_text(data: dict) -> str:
    """The text a settled `assistant/message` dsh event carries, or '' — the
    shape the content accumulator keys on: the v4 log holds only settled
    events (deltas never enter the log; the live tail rides `dsh_stream`
    frames the relay passes untouched). Only `text` blocks join: reasoning
    and tool-call
    blocks are not the row's product. The row's `content` column is OURS; the
    dsh log holds the trace itself."""
    message = data.get("message")
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str):
                parts.append(text)
    return "".join(parts)


def _result_call_id(data: dict) -> str:
    """The call id a settled `tool/result` names — its typed `source.callId`."""
    # WHY: dsh session format v4 only — the pin never rolls back, so no reader for an older shape exists; a shape change is fixed forward here.
    message = data.get("message")
    if not isinstance(message, dict):
        return ""
    source = message.get("source")
    if isinstance(source, dict) and isinstance(source.get("callId"), str):
        return source["callId"]
    return ""


async def _dsh_event_arm(turn: _TurnProjection, ev: dict) -> list[dict]:
    """Accumulate the backend's own facts off ONE verbatim dsh frame, mint the
    backend-product lore events, and relay the frame (unless an arm replaces
    it — the title write). The frame relays EVEN WHEN an arm minted: the
    browser assembles from the raw events; the mints ride beside them."""
    kind = ev.get("kind")
    data = ev.get("data")
    if not isinstance(data, dict):
        data = {}
    seq = ev.get("seq")
    if isinstance(seq, int) and not isinstance(seq, bool):
        turn.last_seq = max(seq, turn.last_seq if turn.last_seq is not None else seq)

    if kind == "turn/start":
        turn_no = data.get("turn")
        if not isinstance(turn_no, int) or isinstance(turn_no, bool):
            # The turn coordinate feeds every lore payload; a missing one
            # mints turn-less facts. Say so instead of storing None silently.
            logger.warning("dsh turn/start without a turn number seq=%s", seq)
        else:
            turn.turn_no = turn_no
        # A settlement notice's dsh turn reopens a graceful turn still waiting
        # for turn_closed (see INVARIANT in subscription.py _dispatch_in_turn).
        turn.finished = False
        return [ev]
    if kind == "assistant/message":
        # The v4 log holds only settled events: one settled message per step
        # (the whole text, not deltas); the
        # join across the turn's steps is the row's content. Only the
        # `append` surface op joins — the same filter dsh's own assistant
        # node applies (`surfaceOp === 'append'`): a replace-op re-statement
        # of an earlier message would otherwise land in the row twice.
        text = _message_text(data) if ev.get("surfaceOp") == "append" else ""
        if text:
            turn.content_acc.append(text)
        return [ev]
    if kind == "tool/result":
        # The settled call: the ONLY thing the backend keeps of the tool
        # timeline is HOW MANY finished (the abnormal halt card's honest
        # position). The frame itself relays verbatim.
        turn.steps_count += 1
        return [ev]
    if kind == "turn/end":
        return await _turn_end_arm(turn, ev, data)
    if kind == "compaction/end":
        return await _compaction_mint_arm(turn, ev, data)
    if kind == "session/title":
        return await _session_title_arm(turn.session_id, data)
    return [ev]


async def _turn_end_arm(turn: _TurnProjection, ev: dict, data: dict) -> list[dict]:
    """The turn's terminal event: stamp the row's driver_seq and set the
    finalize flags by the reason's PERSISTENCE meaning. The browser derives
    the visible outcome from the same frame (dsh's own turn-error /
    turn-max-tokens nodes, the lore halt the plugin mints for reasons dsh
    renders nothing for) — this arm persists, it does not narrate."""
    seq = ev.get("seq")
    if isinstance(seq, int) and not isinstance(seq, bool):
        turn.driver_seq = seq
    reason = data.get("reason")
    rkind = reason.get("kind") if isinstance(reason, dict) else None
    turn.finished = True
    if rkind == "completed" or rkind == "max-tokens":
        # Graceful ends: the terminal close finalizes (content + the context
        # stamp). A max-tokens halt IS graceful — the halt card
        # renders from dsh's own turn-max-tokens node.
        # The `done` frame is the row-content producer for the live client:
        # the SAME join finalize() persists, so the chat-list preview, a copy
        # action and the frameless fallback read the text WITHOUT a reload.
        # Emitted unconditionally on this branch (a tool-only turn carries
        # ""): the store's done handler ignores an empty payload, and
        # suppressing it here would be a second rule to keep in sync with
        # the persist.
        return [ev, {"type": "done", "content": turn.content()}]
    if rkind == "error":
        # No silent degradation — surface the failure explicitly. The product
        # accumulated before the error frame is persisted (abnormal_finalize):
        # an errored turn still owns the text/steps it produced, and with no
        # product the driver's own message becomes the stored note.
        turn.finalize_pending = False
        turn.errored = True
        err = reason.get("error") if isinstance(reason, dict) else None
        message = (
            err.get("message") or err.get("code") or "The agent turn failed."
            if isinstance(err, dict) else "The agent turn failed."
        )
        await turn.abnormal_finalize("error", message)
        return [ev]
    # aborted / blocked / interrupted / unknown: a turn that stopped without
    # its product finalizing. The plugin mints the visible halt card (the same
    # mapEvent the replay runs); here only the honest persistence happens.
    turn.finalize_pending = False
    turn.errored = True
    message = (
        reason.get("error", {}).get("message")
        if isinstance(reason, dict) and isinstance(reason.get("error"), dict)
        else None
    ) or f"The turn ended without completing ({rkind or 'unknown reason'})."
    await turn.abnormal_finalize(str(rkind or "unknown"), message)
    return [ev]


async def _compaction_mint_outcome(
    session_id: str, compaction_id: str,
) -> tuple[bool, str | None]:
    """Run the window-keyed continuation mint and read its outcome — the
    shared core of BOTH mint sites (the live relay arm and the reload attach:
    the same window key is what makes a replayed/reloaded compaction mint
    nothing new). Returns (mint_failed, mint_reason). Never raises: the mint
    must not break a turn (or a read)."""
    try:
        # The mint contract requires the identity pair: the lore session plus
        # a driver-side fork id. dsh compacts IN-PLACE (no file fork), so the
        # "fork" is the compaction's own id — the SAME value as the window key
        # (which is what makes a replayed frame mint nothing new).
        minted = await compaction.mint_compaction_chats({
            "session_id": session_id,
            "fork_id": f"{session_id}~c{compaction_id}",
        })
        if not minted.get("continuation_chat_id"):
            return True, str(minted.get("reason") or "unknown")
        return False, None
    except Exception as exc:
        logger.warning(
            "compaction chat mint failed session=%s", session_id, exc_info=True,
        )
        return True, repr(exc)


async def _compaction_mint_arm(turn: _TurnProjection, ev: dict, data: dict) -> list[dict]:
    """The compaction lifecycle's own closer IS the mint trigger: dsh's
    compactionId is the window key — stable per compaction, so a replayed
    frame keys the same window and the backend mints nothing new. A FAILED
    compaction (error) mints nothing and relays neutrally.

    The mint OUTCOME is a Lore product the dsh log cannot state, so it is
    minted as `lore/compaction-mint` at the compaction/end seq (+0.8) and
    rides to the browser beside the verbatim frame — the SAME anchor the
    reload attach mints (anchor-parity). Best-effort: the mint must never
    break the turn — the frame relays regardless.
    # WHY: a mint failure is REPORTED, never swallowed. The mint must not
    # break the turn (compaction already mutated the transcript — failing
    # here would lose the turn on top of it), but a silent failure leaves
    # the user a "context summarized" notice with no archived chat behind
    # it. The lore payload carries mint_failed so the frontend warns, and
    # the telemetry row is what makes a chronic failure visible."""
    compaction_id = data.get("compactionId")
    if not isinstance(compaction_id, str) or not compaction_id or data.get("error"):
        return [ev]
    mint_failed, mint_reason = await _compaction_mint_outcome(
        turn.session_id, compaction_id,
    )
    if mint_failed:
        await persistence._record_compaction_mint_failed(turn.assistant_msg_id, mint_reason or "unknown")
    anchor = ev.get("seq")
    out = [ev]
    if isinstance(anchor, int) and not isinstance(anchor, bool):
        out.append(_lore_event("lore/compaction-mint", anchor, {
            "turn": turn.turn_no,
            "compactionEntryId": compaction_id,
            "mintFailed": mint_failed,
            **({"mintReason": mint_reason} if mint_reason else {}),
        }))
    return out


async def _session_title_arm(session_id: str, data: dict) -> list[dict]:
    """The harness titler's revision: write it onto the chat row, then relay it.

    `chat_sessions.title` is where a RELOAD reads the title, and the open
    client is the other reader — it holds the sessions list in a store the
    write cannot reach, so a turn that renames the chat would leave the list
    showing the fallback until the next full fetch. The relayed frame is what
    closes that: the store applies it to the row live. The VERBATIM dsh_event
    does not ride (a naming decision shows no chip; the assembler builds no
    node for the kind) — the typed frame below is the title's transport only.

    The leak guard lives HERE now (it moved with the translation's death): a
    tokenizer-leak title must never reach the user — the chat list would
    surface `<unused49><unused49>…` where a real title should be. Detected →
    no write, no frame → the chat row keeps the deterministic fallback title.

    INVARIANT: the frame is relayed only when the write LANDED. Why: a row
    pinned by a user rename (title_user_set) keeps its name, and relaying a
    refused revision would put on screen a title the DB does not hold — the
    next reload would silently change it back.

    Best-effort on the write: a persist failure must not break the turn (the
    row keeps the deterministic fallback title the service populated before
    any model call), and nothing is relayed for one.
    """
    title = data.get("title")
    if not isinstance(title, str):
        return []
    trimmed = title.strip()
    if not trimmed or any(p.search(trimmed) for p in _TITLE_LEAK_PATTERNS):
        return []
    try:
        written = await persistence._persist_session_title(session_id, trimmed)
    except Exception:
        logger.warning(
            "session title persist failed session=%s", session_id,
            exc_info=True,
        )
        return []
    if not written:
        logger.info(
            "session title not written (pinned or empty) session=%s",
            session_id,
        )
        return []
    return [{"type": "session_title", "title": trimmed}]


# Tokenizer leakage a model-written title must never carry: Gemma SentencePiece
# unused vocab slots and raw byte tokens (Qwen / Llama-style).
_TITLE_LEAK_PATTERNS = [
    re.compile(r"<unused\d+>"),
    re.compile(r"<0x[0-9a-fA-F]+>"),
]


def _accumulate_frame(turn: _TurnProjection, ev: dict) -> list[dict]:
    """Frames whose only backend work is projection accumulation — relayed
    verbatim while the accumulator advances. The DRIVER's own frames
    (`model_update`, `context_usage`) — not dsh events."""
    etype = ev.get("type")
    if etype == "model_update":
        # The active model for the turn (persisted to `messages.model`).
        turn.model = ev.get("model") or turn.model
        return [ev]
    # context_usage: per-turn occupation signal (before done/error) — capture
    # for persistence, relay verbatim. Non-terminal.
    used = int(ev.get("used") or 0)
    cap = int(ev.get("cap") or 0)
    turn.context_usage = {"used": used, "cap": cap}
    return [ev]


async def _driver_error_frame(turn: _TurnProjection, ev: dict) -> list[dict]:
    """The backend-minted `error` frame — the driver-level failure the dsh log
    never records (deadline breach, unreachable line, stream failure, the
    harness's own catch). Persists the abnormal product and mints the lore
    halt card at the window tail (the halt anchor: "the terminal frame's seq
    or the window tail when none exists" — here none exists). The
    error frame itself still relays: it is the live-only end-state signal
    (toast, endReason), while the lore card is the timeline's record."""
    turn.finished = True
    turn.finalize_pending = False
    turn.errored = True
    message = ev.get("message") or "The agent turn failed."
    await turn.abnormal_finalize(str(ev.get("halt_reason") or "error"), message)
    out = [ev]
    if turn.last_seq is not None:
        out.append(_lore_event("lore/halt", turn.last_seq, {
            "turn": turn.turn_no,
            "reason": str(ev.get("halt_reason") or "error"),
            "message": message,
            **({"steps": turn.steps_count} if turn.steps_count else {}),
        }))
    return out
