"""Backend-minted lore-event envelopes — one frame per kind, at an exact seq.

Subsystem overview and ARCH notes live in client.py.
See SYSTEM: driver-client (entry: driver/client.py).
"""
import time


def _lore_event_at(kind: str, seq, data: dict) -> dict:
    """One backend-minted lore event at an EXACT seq (the settled events and
    the phase ladder alike). The offsets live in the caller; the envelope is
    the assembler's input (see _lore_event for the parity contract)."""
    return {
        "type": kind,
        "seq": seq,
        "time": int(time.time() * 1000),
        "data": data,
        "ignorable": True,
    }


def _lore_event(kind: str, anchor: int, data: dict) -> dict:
    """One backend-minted lore event as a turn-stream frame. The seq is the anchor
    dsh seq plus the kind's fractional offset — the SAME values the browser's
    assembler expects (LORE_SEQ_OFFSETS in lore-events.ts); the backend mints
    with matching literals because the plugin package's import graph cannot
    reach the backend. test_driver_frames.py pins the parity."""
    offsets = {
        "lore/verdict-ask": 0.5,
        "lore/image-gen": 0.6,
        "lore/halt": 0.7,
        "lore/compaction-mint": 0.8,
    }
    return _lore_event_at(kind, anchor + offsets[kind], data)


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _compaction_mint_event(frame: dict, turn_no: int | None) -> dict | None:
    """The "context summarized" card beside ONE `compaction/end` frame; None for
    a failed or malformed one. Shared by the live relay and the reload attach.

    # WHY: no chat row is minted — dsh compacts inside its own session, so the
    # conversation goes on in the same chat. `mintFailed` stays because the
    # sealed browser bundle's payload shape names it."""
    data = frame.get("data")
    if not isinstance(data, dict) or data.get("error"):
        return None
    compaction_id = data.get("compactionId")
    seq = _int_or_none(frame.get("seq"))
    if not isinstance(compaction_id, str) or not compaction_id or seq is None:
        return None
    return _lore_event("lore/compaction-mint", seq, {
        "turn": turn_no, "compactionEntryId": compaction_id, "mintFailed": False,
    })
