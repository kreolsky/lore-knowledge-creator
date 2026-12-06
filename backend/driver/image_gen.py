"""The `lore/image-gen` kind, live AND reload — the anchor resolve, the running ladder, the settled builder, the reload's insert and live-ref filter.

Subsystem overview and ARCH notes live in client.py.
See SYSTEM: driver-client (entry: driver/client.py).
"""
import logging

from db import extract_id, get_db, record_refs
from driver.lore_events import _int_or_none, _lore_event, _lore_event_at
from driver.timeline import DriverTimelineUnavailable, fetch_session_entries

logger = logging.getLogger(__name__)


def _image_run_anchor_index(frames: list[dict], call_id: str) -> int | None:
    """The index of the run's dispatching `tool/call` frame — the one whose
    `callId` is the call id the Tool-API received (X-Agent-Call-Id) and the
    generate_image step persisted. This is the ONE join both mint sites share:
    the reload attach and the launcher's anchor resolve both walk the same
    replayed frames."""
    for i, frame in enumerate(frames):
        if (isinstance(frame, dict) and frame.get("kind") == "tool/call"
                and (frame.get("data") or {}).get("callId") == call_id):
            return i
    return None


def _image_ref_fields(ids: list[str], live_refs: set[str] | None) -> dict:
    """The done-run's image fields per the live set (see _image_gen_frame):
    no set → the ids verbatim (the worker's brand-new images); a set → the
    live ids in order, or the all-deleted note when none survive."""
    if live_refs is None:
        return {"imageRefIds": ids}
    live = [r for r in ids if r in live_refs]
    return {"imageRefIds": live} if live else {"deletedByUser": True}


def _image_gen_frame(anchor_frame: dict, gen_steps: list, run_id: str,
                     live_refs: set[str] | None = None) -> dict | None:
    """One `lore/image-gen` frame minted at the run's dispatching call.

    The payload derives from the row's `gen_steps` step dicts — the SAME dicts
    the worker's settled frame passes (image_gen_settled_frame) and the row
    persists, so the live card and the reload card agree by construction.
    Returns None when the run has no chip in gen_steps (nothing honest to
    render).

    # ARCH: references are the truth on delete. `gen_steps` is written once
    # and never rewritten, so the RELOAD pass filters the ids through
    # `live_refs` (the page's still-live reference set, one query — see
    # attach_reload_lore_mints): a deleted reference drops out of the mint,
    # and a run whose images were ALL deleted flips to `deletedByUser` (the
    # chip keeps its plate with the note). `live_refs=None` — the worker's
    # settled pass — keeps the ids verbatim: those images are brand new."""
    gen = None
    for step in gen_steps:
        if (isinstance(step, dict) and step.get("tool") == "generate_image"
                and step.get("run_id") == run_id):
            gen = step
    if gen is None:
        return None
    failed = gen.get("outcome") == "failed"
    data: dict = {
        "turn": anchor_frame.get("data", {}).get("turn")
        if isinstance(anchor_frame.get("data"), dict) else None,
        "runId": run_id,
        "status": "failed" if failed else "done",
    }
    if failed:
        if gen.get("detail"):
            data["error"] = str(gen["detail"])
    elif isinstance(gen.get("image_ref_ids"), list) and gen["image_ref_ids"]:
        data.update(_image_ref_fields([str(r) for r in gen["image_ref_ids"]], live_refs))
    for step in gen_steps:
        if isinstance(step, dict) and step.get("tool") == "refine_prompt":
            ok = step.get("outcome") != "failed"
            refine: dict = {"ok": ok}
            detail = step.get("detail")
            if detail:
                refine["prompt" if ok else "error"] = str(detail)
            data["refine"] = refine
    if isinstance(gen.get("title"), str) and gen["title"]:
        data["title"] = gen["title"]
    anchor = anchor_frame.get("seq")
    if not isinstance(anchor, int) or isinstance(anchor, bool):
        return None
    return _lore_event("lore/image-gen", anchor, data)


def _replay_anchor_frame(replay: dict, call_id: str) -> dict | None:
    """The dispatching `tool/call` frame anywhere in the replay — every turn's
    frames, the OPEN trailing turn included (the run settles while the agent
    turn still streams; dsh writes the `tool/call` before executing the
    tool)."""
    for turn in replay.get("turns") or []:
        frames = turn.get("frames") if isinstance(turn, dict) else None
        if not isinstance(frames, list):
            continue
        idx = _image_run_anchor_index(frames, call_id)
        if idx is not None:
            return frames[idx]
    return None


# The run's coarse phases, in execution order — the RUNNING frame ladder's
# step counter (image_gen_running_frame).
_IMAGE_GEN_PHASES = ("refining", "queued", "generating", "downloading")


def image_gen_running_frame(anchor: dict, run_id: str, phase: str) -> dict | None:
    """One RUNNING `lore/image-gen` frame for the run's k-th phase, minted
    from the payload anchor (no replay read per phase). The phase ladder: k sits at anchor + 0.5 + 0.1·k/(k+1) — dsh's
    own transient formula (the live-chunk counter) — STRICTLY above a verdict
    mint at the same anchor, STRICTLY below the settled +0.6 mint (the
    reload's twin), and strictly increasing, so every phase of one run
    APPENDS into the assembler's one context (a duplicate or non-appended
    Match seq throws there). None when the anchor carries no usable seq (the
    launcher's resolve missed — nothing honest to place)."""
    seq = anchor.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool):
        return None
    try:
        k = _IMAGE_GEN_PHASES.index(phase) + 1
    except ValueError:
        k = len(_IMAGE_GEN_PHASES) + 1
    return _lore_event_at("lore/image-gen", seq + 0.5 + 0.1 * k / (k + 1), {
        "turn": _int_or_none(anchor.get("turn")),
        "runId": run_id,
        "status": "running",
        "phase": phase,
    })


async def resolve_image_gen_anchor(lineage: str, call_id: str) -> dict | None:
    """The ANCHOR half of the image-gen mint: the dispatching `tool/call`'s {seq, turn} over the driver's replay of the
    chat's LINEAGE log — the one join the reload attach shares. The launcher
    calls this ONCE (where the X-Agent-Call-Id is known and the call is
    already in the log) and freezes the result into the job payload, so the
    worker never reads the timeline. Best-effort like the mint: an
    unreadable timeline or a missing call logs a warning naming the call and
    returns None — no anchor, no card (a reload still shows it from the
    row)."""
    if not call_id:
        return None
    try:
        replay = await fetch_session_entries(lineage)
    except DriverTimelineUnavailable as exc:
        logger.warning(
            "image-gen anchor resolve: timeline unavailable lineage=%s call=%s: %s",
            lineage, call_id, exc,
        )
        return None
    anchor = _replay_anchor_frame(replay, call_id)
    if anchor is None:
        logger.warning(
            "image-gen anchor resolve: no dispatching call in the replay "
            "lineage=%s call=%s", lineage, call_id,
        )
        return None
    seq = anchor.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool):
        return None
    return {"seq": seq, "turn": _int_or_none(
        anchor.get("data", {}).get("turn") if isinstance(anchor.get("data"), dict) else None,
    )}


def image_gen_settled_frame(anchor: dict, gen_steps: list, run_id: str) -> dict | None:
    """The run's SETTLED `lore/image-gen` frame (done or failed — the step
    dicts decide), minted from the payload anchor through the SAME builder
    the reload attach uses (_image_gen_frame over the same gen_steps), so the
    pushed card is byte-identical to the one a reload re-derives: one
    producer cannot disagree with itself. None when the anchor carries no
    usable seq — the run's chips are still persisted; only the live card is
    skipped."""
    seq = anchor.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool):
        return None
    return _image_gen_frame({"seq": seq, "data": {"turn": anchor.get("turn")}},
                            gen_steps, run_id)


async def _live_image_ref_ids(ids: list[str]) -> set[str]:
    """The LIVE subset of a page's image reference ids — ONE projected query
    (`id` only, soft-deleted rows excluded). Raises on DB failure; the caller
    (attach_reload_lore_mints) degrades to the ids verbatim."""
    refs, params = record_refs("documents", ids)
    db = await get_db()
    rows = await db.query(
        f"SELECT id FROM documents WHERE id IN [{refs}] AND deleted_at IS NONE",
        params,
    )
    live = {extract_id(r.get("id")) for r in rows or []}
    live.discard(None)
    return live


def _insert_image_gen_mints(out: list[dict], gen_steps, live_refs=None) -> None:
    """Insert one `lore/image-gen` card per detached run this turn dispatched,
    each after its dispatching `tool/call` frame. Mutates `out`. `live_refs`
    (the reload pass) filters deleted references — see _image_gen_frame."""
    if not isinstance(gen_steps, list) or not gen_steps:
        return
    runs: dict[str, str] = {}
    for step in gen_steps:
        if not isinstance(step, dict) or step.get("tool") != "generate_image":
            continue
        rid = step.get("run_id")
        if isinstance(rid, str) and rid and rid not in runs:
            cid = step.get("call_id")
            runs[rid] = cid if isinstance(cid, str) else ""
    for rid, cid in runs.items():
        idx = _image_run_anchor_index(out, cid) if cid else None
        if idx is None:
            logger.warning(
                "image run %s has no dispatching call in the replayed "
                "turn (call id %r) — no reload card (the reference itself "
                "is on the document)", rid, cid,
            )
            continue
        mint = _image_gen_frame(out[idx], gen_steps, rid, live_refs)
        if mint is not None:
            out.insert(idx + 1, mint)


def _page_image_ref_ids(assistants: list[dict]) -> list[str]:
    """Every image reference id the page's gen_steps carry, de-duplicated in
    row order — the ONE id list the reload's live-ref query runs over."""
    ids: list[str] = []
    seen: set[str] = set()
    for row in assistants:
        steps = row.get("gen_steps")
        if not isinstance(steps, list):
            continue
        for step in steps:
            if (isinstance(step, dict) and step.get("tool") == "generate_image"
                    and isinstance(step.get("image_ref_ids"), list)):
                for ref in step["image_ref_ids"]:
                    rid = str(ref)
                    if rid not in seen:
                        seen.add(rid)
                        ids.append(rid)
    return ids
