"""The reload attach — the backend-product lore mints a reload re-derives from the rows (`attach_reload_lore_mints`).

Subsystem overview and ARCH notes live in client.py.
See SYSTEM: driver-client (entry: driver/client.py).

# ARCH: the plugin's replay
# relays the dsh log verbatim, but three lore facts are BACKEND products the
# log cannot state — the same three the live path minted beside the stream:
# `lore/compaction-mint` (the continuation-chat outcome), `lore/halt` for a
# turn that ended without a dsh terminal event (the row's `halt` column is
# that turn's only Lore-side record), and `lore/image-gen` (the detached
# generation the driver's log never saw, persisted in the row's `gen_steps`).
# The timeline attach mints them FROM THE ROWS and rides them on the row's
# `frames`, so the browser's ONE replaceWindow input carries the mints at the
# same anchors the live stream used (anchor-parity: reload==live is the
# producer minting the same anchor on both paths).
"""
import logging

from driver.frames import _compaction_mint_outcome
from driver.image_gen import (
    _insert_image_gen_mints,
    _live_image_ref_ids,
    _page_image_ref_ids,
)
from driver.lore_events import _int_or_none, _lore_event

logger = logging.getLogger(__name__)


async def _reload_compaction_frame(
    session_id: str, frame: dict,
) -> dict | None:
    """Re-mint ONE compaction/end's outcome on reload. The frame relays
    verbatim from the replay; the OUTCOME is a backend product — re-running
    the window-keyed mint is the honest current state (an already-minted
    window returns the existing row; a live-mint failure that healed since
    mints now)."""
    data = frame.get("data") or {}
    compaction_id = data.get("compactionId")
    if not isinstance(compaction_id, str) or not compaction_id or data.get("error"):
        return None
    seq = frame.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool):
        return None
    mint_failed, mint_reason = await _compaction_mint_outcome(session_id, compaction_id)
    turn_no = data.get("turn")
    return _lore_event("lore/compaction-mint", seq, {
        "turn": turn_no if isinstance(turn_no, int) and not isinstance(turn_no, bool) else None,
        "compactionEntryId": compaction_id,
        "mintFailed": mint_failed,
        **({"mintReason": mint_reason} if mint_reason else {}),
    })


def _row_identity(row: dict) -> str:
    """The message id of a raw or serialized row (the slim projection carries
    `mid`, the serialized page carries `message_id`)."""
    mid = row.get("message_id") or row.get("mid")
    return str(mid or "")


def _halt_mint_data(halt: dict, turn_no: int | None) -> dict:
    """The reload halt card's payload: reason + steps, at the turn coordinate
    the row stored (None for a row halted before it was stored)."""
    data: dict = {"turn": turn_no, "reason": str(halt.get("reason") or "unknown")}
    steps = halt.get("steps")
    if isinstance(steps, int) and not isinstance(steps, bool) and steps:
        data["steps"] = steps
    return data


def _insert_by_seq(frames: list, frame: dict) -> list:
    """`frames` with `frame` placed before the first frame of a higher seq."""
    at = next((i for i, f in enumerate(frames)
               if isinstance(f, dict) and isinstance(f.get("seq"), (int, float))
               and f["seq"] > frame["seq"]), len(frames))
    return [*frames[:at], frame, *frames[at:]]


def _attach_halt_mints(
    assistants: list[dict], *, tail_seq: int | None,
) -> None:
    """Mint `lore/halt` onto the qualifying rows — see the placement INVARIANT
    in attach_reload_lore_mints."""
    # The qualifier: halt column present, and no turn resolved BY STAMP (a
    # stamped turn's frames carry dsh's own turn-error node). An unstamped row
    # paired by its anchor keeps its dead turn's frames and takes its card
    # among them.
    halt_rows = [
        row for row in assistants
        if isinstance(row.get("halt"), dict)
        and (row.get("frames") is None or row.get("driver_seq") is None)
    ]
    halt_rows.sort(key=lambda r: r.get("created_at") or "")
    taken: dict[int, str] = {}
    legacy: list[dict] = []
    for row in halt_rows:
        anchor = _int_or_none(row["halt"].get("anchor_seq"))
        if anchor is None:
            legacy.append(row)
            continue
        # INVARIANT(corruption): no two `lore/halt` mints may share a seq.
        # Why: the assembler throws on a duplicate Match, which would break
        # the whole window (the lore-events identity INVARIANT) — a dropped
        # card costs one row's record, a duplicate costs the timeline.
        if anchor in taken:
            logger.warning(
                "halt row %s anchors at seq %s, already taken by %s — no reload "
                "card for it (two lore/halt mints at one seq break the window)",
                _row_identity(row), anchor, taken[anchor],
            )
            continue
        taken[anchor] = _row_identity(row)
        row["frames"] = _insert_by_seq(row.get("frames") or [], _lore_event(
            "lore/halt", anchor, _halt_mint_data(row["halt"], _int_or_none(row["halt"].get("turn")))))
    tail = _int_or_none(tail_seq)
    if not legacy or tail is None:
        return
    newest = legacy[-1]
    if tail in taken:
        logger.warning(
            "halt row %s has no stored anchor and the log tail %s is taken by "
            "%s — no reload card for it (its halt column remains its record)",
            _row_identity(newest), tail, taken[tail],
        )
        return
    newest["frames"] = [_lore_event("lore/halt", tail, _halt_mint_data(newest["halt"], None))]


async def attach_reload_lore_mints(
    assistants: list[dict], *,
    tail_seq: int | None, session_id: str,
) -> None:
    """Mint the backend-product lore events onto the attached rows, in place.

    `assistants` are the SERIALIZED assistant rows of the page (carrying
    `halt`, `gen_steps` and — for turns the replay resolved — `frames`).
    Mutates the rows' `frames`.

    The halt placement: a row whose halt stored the live mint's anchor mints
    THERE, inside its own turn — so every such halted turn keeps its card. A
    row halted before the anchor was stored has no position but the log tail
    (the "window tail when none exists" rule), so at most ONE of THEM
    mints, the newest: once a later turn re-seeds the log, an older turn-less
    halt's position does not exist anywhere — the row's `halt` column
    remains its record. A card carries reason + steps, never the live
    sentence (that is the row's `content`). See the seq-collision INVARIANT
    in _attach_halt_mints.
    """
    _attach_halt_mints(assistants, tail_seq=tail_seq)

    # The page's deleted-image filter: references are the truth, gen_steps is
    # not rewritten — ONE live-ref query per page (None while the page holds
    # no image run, or when the query fails: the ids then stay verbatim).
    live_refs: set[str] | None = None
    page_ref_ids = _page_image_ref_ids(assistants)
    if page_ref_ids:
        try:
            live_refs = await _live_image_ref_ids(page_ref_ids)
        except Exception:
            logger.warning(
                "image-gen reload mint: live-ref query failed for %d ids — "
                "gen_steps ids kept verbatim", len(page_ref_ids), exc_info=True,
            )
            live_refs = None

    for row in assistants:
        frames = row.get("frames")
        if not isinstance(frames, list) or not frames:
            continue
        out = list(frames)
        _insert_image_gen_mints(out, row.get("gen_steps"), live_refs)
        # The compaction windows this turn closed: one outcome card each.
        for frame in [f for f in out if isinstance(f, dict) and f.get("kind") == "compaction/end"]:
            mint = await _reload_compaction_frame(session_id, frame)
            if mint is not None:
                out.insert(out.index(frame) + 1, mint)
        row["frames"] = out
