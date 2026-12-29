"""Tool-API — facts of chats for project memory: the candidates of the user's other chats, saving from THIS chat or by
candidate id, and placements (list_memory_candidates / save_chat_facts / set_fact_anchor)."""
import logging

from agent.context import get_agent_context, owned_session_row
from agent_tools.presentation import card, doc_refs, ref_block, text_block
from chat_sessions.recall import CHAT_RECALL_SKILL
from doc_edit_lock import edit_lock
from fastapi import Body, Depends, HTTPException
from surrealdb import AsyncSurreal

from access import get_document_access, require_full_project_access
from db import get_db
from models import (
    ChatMemoryVerdict,
    ToolListMemoryCandidates,
    ToolSaveChatFacts,
    ToolSetFactAnchor,
)
from routes.tool_api._common import (
    _refuse_memory_disabled,
    _refuse_skill_disabled,
    _refuse_unconfirmable,
    _require_in_app_agent,
    _resolve_apply_or_force,
)
from routes.tool_api_telemetry import track_agent_tool

logger = logging.getLogger(__name__)

# ─── save: facts from chats, and their placements ─────────────────────────


async def _admit_pack_write(ctx: dict) -> AsyncSurreal:
    """The WRITE admission every save-side tool opens with: the external-key
    wall, then the `memory` off-switch (the same gate as every consolidation
    write). The `chat-recall` switch governs reading the user's other chats, so it is
    checked by the calls that do: the candidate list and a save by candidate id."""
    _require_in_app_agent(ctx)
    db = await get_db()
    await _refuse_memory_disabled(db)
    return db


@track_agent_tool("list_memory_candidates")
async def tool_list_memory_candidates(
    body: ToolListMemoryCandidates = Body(...),
    ctx: dict = Depends(get_agent_context),
):
    """The facts the caller's other chats established, for the person to decide on
    (memory.chat_candidates). A read, behind the SAVE's caller gates: whoever cannot
    save would get a list that leads nowhere. It reads the user's other chats, so the
    `chat-recall` off-switch stops it too."""
    db = await _admit_pack_write(ctx)
    await _refuse_skill_disabled(db, CHAT_RECALL_SKILL, "chat-recall")
    session = await _admit_save_caller(ctx, "list_memory_candidates", "list memory candidates")

    from memory.chat_candidates import list_candidates

    return await list_candidates(
        db, session_id=ctx["session_id"], session=session,
        user_id=ctx["user"]["user_id"], project_id=ctx["project_id"],
    )


@track_agent_tool("save_chat_facts")
async def tool_save_chat_facts(
    body: ToolSaveChatFacts = Body(...),
    ctx: dict = Depends(get_agent_context),
):
    """Save facts to project memory: distilled from THIS conversation, or approved from the
    user's other chats by `candidate_ids` (memory.chat_candidates).

    Moderated capture: the agent proposes one verdict per fact, the user moderates on the
    approval card. In `confirm` (the default) one batch produces ONE card — a rejection with
    text is per-fact moderation and the agent re-emits the corrected batch; in `auto` there is
    no card and the facts are written directly.

    The order of gates follows the consolidation pack's reopen path
    (routes/tool_api/memory.py `_propose_or_apply_reopen`): full-access check,
    the caller's OWN live session (no session ⇒ 400), the confirm-gate refusal
    — and ONLY THEN `mint_memory_run_key`, so an asked or rejected call mints
    no key. The run key is the same Memory-scoped wall as a consolidation run;
    `record_active_run` is NOT called — the save is one shot and must not
    hijack a session's active consolidation run. The chat source is STAMPED
    server-side (memory.apply.apply_chat_verdicts): the chats the candidate ids
    resolve to, else the calling session; the model never supplies it.

    The response carries a `presentation` card — each written fact's title as
    a link, its full text as the body — when at least one fact was written
    (see SYSTEM: tool-presentation).
    """
    db = await _admit_pack_write(ctx)
    source_chats = await _admit_save(db, ctx, body.verdicts)
    if (await _resolve_apply_or_force(
        ctx, ui_preference=body.apply.value, is_system=False,
    )).mode != "auto":
        _refuse_unconfirmable("save_chat_facts")

    from memory.apply import apply_chat_verdicts
    from memory.run_key import mint_memory_run_key

    run = await mint_memory_run_key(
        user_id=ctx["user_id"], project_id=ctx["project_id"],
    )
    result = await apply_chat_verdicts(
        project_id=ctx["project_id"], run_id=run.run_id,
        verdicts=[v.model_dump(exclude={"candidate_ids"}) for v in body.verdicts],
        session_id=ctx["session_id"], source_chats=source_chats, user=ctx["user"],
    )
    decided = await _record_decisions(db, ctx, body.verdicts, result["rejected"])
    response = {"status": "applied", **result, **decided}
    presentation = await _saved_facts_card(db, ctx["project_id"], result)
    if presentation:
        response["presentation"] = presentation
    return response


async def _admit_save(db, ctx: dict, verdicts: list[ChatMemoryVerdict]) -> list[list[str]]:
    """The save's caller gates, then per verdict the chats its candidate ids came from (empty
    without ids). With any id present the `chat-recall` off-switch applies too. It runs
    BEFORE the confirm gate, so a stale id is refused without asking the user."""
    id_lists = [v.candidate_ids or [] for v in verdicts]
    if any(id_lists):
        await _refuse_skill_disabled(db, CHAT_RECALL_SKILL, "chat-recall")
    session = await _admit_save_caller(ctx, "save_chat_facts", "save chat facts")
    if not any(id_lists):
        return id_lists

    from memory.chat_candidates import resolve_candidate_chats

    return await resolve_candidate_chats(
        db, id_lists, session_id=ctx["session_id"], session=session,
        user_id=ctx["user"]["user_id"], project_id=ctx["project_id"])


async def _record_decisions(
    db, ctx: dict, verdicts: list[ChatMemoryVerdict], rejected: list[dict],
) -> dict:
    """Record the person's decision on the candidates of every verdict that was applied;
    returns `{decisions_error}` for the answer when that failed, else `{}`."""
    from memory.chat_candidates import record_decisions

    refused = {r["index"] for r in rejected}
    try:
        await record_decisions(
            db, [(v.action, v.candidate_ids or []) for i, v in enumerate(verdicts) if i not in refused],
            user_id=ctx["user"]["user_id"], project_id=ctx["project_id"])
    except Exception:  # noqa: BLE001 — the facts are stored: failing the call would make the agent save them again
        logger.exception("memory candidates: decisions not recorded session=%s", ctx["session_id"])
        return {"decisions_error": (
            "The facts are saved, but the decisions on their candidates were not recorded: "
            "list_memory_candidates will show these candidates again. Do not save them twice.")}
    return {}


async def _saved_facts_card(db, project_id: str, result: dict) -> dict | None:
    """The save chip's card: one paragraph per written fact — its title as the
    link, its full text as the body. None when nothing was written (every
    verdict skipped): the generic chip then shows the raw result."""
    ids = [f["fact_id"] for f in result["facts"]]
    refs = await doc_refs(db, project_id, ids, with_content=True)
    blocks = [
        text_block(refs[doc_id]["content"], refs[doc_id])
        for doc_id in ids if doc_id in refs
    ]
    if not blocks:
        return None
    return card("; ".join(b["ref"]["title"] for b in blocks), blocks)


async def _admit_save_caller(ctx: dict, tool: str, action: str) -> dict:
    """The save-side caller gates, in a fixed order: FULL project
    access first (saving publishes project-wide memory), then the caller's
    OWN live session (no own session ⇒ 400 — nothing to save from), which is
    returned. `tool` and `action` name the call in the refusals."""
    await require_full_project_access(ctx["project_id"], ctx["user"], action)
    session = await owned_session_row(ctx) if ctx.get("session_id") else None
    if not session:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{tool} works from the calling chat session — this "
                "key has no own live session for this project"
            ),
        )
    return session


@track_agent_tool("set_fact_anchor")
async def tool_set_fact_anchor(
    body: ToolSetFactAnchor = Body(...),
    ctx: dict = Depends(get_agent_context),
):
    """Place one stored memory fact on specific documents (`mem.anchors`), or
    clear the placement with `document_ids: []`.

    Anchors are PLACEMENT, not origin: non-empty anchors REPLACE the
    provenance join for that fact in a subtree narrow
    (retrieval._allowed_fact_ids), clearing them returns the fact to following
    its chat/reference source. The fact keeps its row, its `parent_id` and its
    provenance. Targets are validated BEFORE the confirm gate (parity with
    reopen's validate-before-propose: a confirm-mode call must not propose a
    placement that could never apply) and the write runs under the project's
    memory lock — the same lock an apply holds, so an anchor write and a merge
    on the same fact cannot interleave.

    The response's `presentation` card holds the fact and one row per anchor
    document (see SYSTEM: tool-presentation).
    """
    db = await _admit_pack_write(ctx)
    user = ctx["user"]
    project_id = ctx["project_id"]
    await require_full_project_access(project_id, user, "set fact anchors")
    await _require_anchorable_fact(db, project_id, body.fact_id)
    anchors = await _validated_anchor_targets(
        db, project_id, user, body.document_ids,
    )
    if (await _resolve_apply_or_force(
        ctx, ui_preference=body.apply.value, is_system=False,
    )).mode != "auto":
        _refuse_unconfirmable("set_fact_anchor")
    await _write_fact_anchors(db, project_id, body.fact_id, anchors)
    response = {"status": "applied", "fact_id": body.fact_id, "anchors": anchors}
    presentation = await _anchors_card(db, project_id, body.fact_id, anchors)
    if presentation:
        response["presentation"] = presentation
    return response


async def _anchors_card(
    db, project_id: str, fact_id: str, anchors: list[str],
) -> dict | None:
    """The anchor chip's card: the fact, then one row per anchor document. A
    cleared placement is one anchor row with no ref (it renders as a dash).
    None when the fact no longer resolves — `_require_anchorable_fact` already
    refused that, so this is only a race with a concurrent retirement."""
    refs = await doc_refs(db, project_id, [fact_id, *anchors])
    fact = refs.get(fact_id)
    if fact is None:
        return None
    rows = [ref_block("anchor", refs.get(a)) for a in anchors]
    return card(fact["title"], [ref_block("fact", fact), *(rows or [ref_block("anchor", None)])])


async def _write_fact_anchors(
    db, project_id: str, fact_id: str, anchors: list[str],
) -> None:
    """Write `mem.anchors` under the project's memory lock — the same lock an
    apply holds, so an anchor write and a merge on the same fact cannot
    interleave."""
    async with edit_lock(f"memory:{project_id}"):
        # Re-read `mem` UNDER the lock, on the LIVE predicate only: an apply
        # holding the same lock may have rewritten `mem` between the validation
        # read and here (a merge unions anchors into the survivor — a stale
        # copy here would drop that union), and a merge may have RETIRED the
        # fact outright — a retired row answers 404, never takes the write.
        rows = await db.query(
            "SELECT mem FROM type::record('documents', $fid) "
            "WHERE project_id = $pid AND is_memory = true AND deleted_at IS NONE",
            {"fid": fact_id, "pid": project_id},
        ) if fact_id else []
        if not rows:
            raise HTTPException(status_code=404, detail="Fact document not found")
        mem = dict(rows[0].get("mem") or {})
        if anchors:
            mem["anchors"] = anchors
        else:
            mem.pop("anchors", None)
        await db.query(
            "UPDATE type::record('documents', $id) SET mem = $mem",
            {"id": fact_id, "mem": mem},
        )


async def _require_anchorable_fact(db, project_id: str, fact_id: str) -> None:
    """Uniform 404 for a fact id that is not a LIVE memory fact of this
    project — missing, soft-deleted (retired/merged), cross-project and
    non-memory all read the same (no existence oracle)."""
    rows = await db.query(
        "SELECT VALUE meta::id(id) FROM type::record('documents', $fid) "
        "WHERE project_id = $pid AND is_memory = true AND deleted_at IS NONE",
        {"fid": fact_id, "pid": project_id},
    ) if fact_id else []
    if not rows:
        raise HTTPException(status_code=404, detail="Fact document not found")


async def _validated_anchor_targets(
    db, project_id: str, user: dict, document_ids: list[str],
) -> list[str]:
    """The normalized anchor list (order-preserving dedup) after validating
    every target: a live, non-reference, non-memory document of the project
    with at least commentator access — the same rule a chat reparent applies
    (`_reparent_sets`, chat_sessions/update.py). A dead/foreign id is a
    uniform 404."""
    anchors: list[str] = []
    for did in document_ids:
        d = str(did)
        if d and d not in anchors:
            anchors.append(d)
    if not anchors:
        return []
    rows = await db.query(
        "SELECT meta::id(id) AS id, is_reference, is_memory FROM $ids.map(|$x| type::record('documents', $x)) "
        "WHERE project_id = $pid AND deleted_at IS NONE",
        {"ids": anchors, "pid": project_id},
    ) or []
    by_id = {r["id"]: r for r in rows}
    for did in anchors:
        row = by_id.get(did)
        if row is None:
            raise HTTPException(
                status_code=404,
                detail=f"anchor target {did} is not a live document of this project",
            )
        if row.get("is_reference"):
            raise HTTPException(
                status_code=400, detail="Cannot anchor a fact to a reference",
            )
        if row.get("is_memory"):
            raise HTTPException(
                status_code=400, detail="Cannot anchor a fact to another fact",
            )
    # Independent per-target access resolution — never `or`-combined (the
    # nullable-fields rule): one readable target cannot carry an unreadable one.
    for did in anchors:
        access = await get_document_access(did, user)
        if access is None or access == "readonly":
            raise HTTPException(
                status_code=403,
                detail="Commentator access required on the target document",
            )
    return anchors
