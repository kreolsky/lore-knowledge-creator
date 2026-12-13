"""The task convention's two writes: the claim and the status
transition — their decisions on the live header, and the archive move a
close makes (see SYSTEM: task-convention)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from doc_edit_lock import edit_lock
from documents.move import _resolve_move_destination, move_document_command
from documents.service import sibling_rows
from fastapi import HTTPException
from page_lock import locked_doc_ids

from db import fetch_one, get_ancestor_ids, get_descendant_ids
from scope import require_doc_in_scope
from task_convention.common import _REPORT_CAP, _parse_iso, _refuse
from task_convention.header import _read_live_task, _splice_header, _splice_or_refuse

#: The claim lease. A bare constant, not a setting: nobody can meaningfully
#: choose it (the same stance as DOC_EDIT_LOCK_TTL_S).
TASK_CLAIM_LEASE = timedelta(hours=4)


def _lease_verdict(props: dict, agent_name: str, now: datetime) -> str:
    """A claimed header's lease against `agent_name`: "own" (theirs) or
    "lapsed" (anyone may act), else 409 already_claimed naming the holder.
    An unparseable `claimed_until` is live (_parse_iso's conservative
    reading)."""
    assignee = props.get("assignee")
    until_raw = props.get("claimed_until")
    until = _parse_iso(until_raw)
    if assignee == agent_name:
        return "own"
    if until is not None and until <= now:
        return "lapsed"
    _refuse(
        "already_claimed",
        "This task is claimed by another agent; call next_task again "
        "for a different one.",
        assignee=assignee if isinstance(assignee, str) else None,
        claimed_until=until_raw if isinstance(until_raw, str) else None,
    )


def _decide_claim_outcome(
    props: dict, schema: dict, agent_name: str, now: datetime,
) -> str:
    """The claim verdict for a parsed task header: claimed / renewed /
    taken_over, or the 409 refusals (already_claimed with the holder named,
    reserved with the assignee, not_ready with the status). Pure — the
    caller owns the lock and the read."""
    status = props.get("status")
    if status == schema["claimed"]:
        verdict = _lease_verdict(props, agent_name, now)
        return {"own": "renewed", "lapsed": "taken_over"}[verdict]
    if status == schema["ready"]:
        assignee = props.get("assignee")
        if isinstance(assignee, str) and assignee and assignee != agent_name:
            _refuse(
                "reserved",
                "This task is assigned to someone else; call next_task again "
                "for a different one.",
                assignee=assignee,
            )
        return "claimed"
    _refuse(
        "not_ready",
        "This task's status is not the schema's ready or claimed status.",
        status=status if isinstance(status, str) else None,
    )


async def execute_claim(
    *, document_id: str, agent_name: str, project_id: str, schema: dict,
) -> dict:
    """The read-decide-write of claim_task, under the cross-replica
    edit_lock.

    The decision is made on the LIVE text (resolve_live_doc_state — the
    editor buffer or the persisted Y.Doc, never the `props` projection), the
    write is ONE splice over the header block through route_document_edits
    (the ONE surgical convergence path; it emits content_flushed, so the
    claim reaches `props` through the same projection subscriber), and the
    pre-edit checkpoint lands BEFORE the splice — the claim is reversible in
    History like every agent content write.
    """
    async with edit_lock(document_id):
        live_text, tables_json, match, props = await _read_live_task(document_id)
        now = datetime.now(timezone.utc)
        outcome = _decide_claim_outcome(props, schema, agent_name, now)
        claimed_until = (now + TASK_CLAIM_LEASE).isoformat()
        new_block = _splice_or_refuse(match.group(1), {
            "status": schema["claimed"],
            "assignee": json.dumps(agent_name, ensure_ascii=False),
            "claimed_until": json.dumps(claimed_until),
        }, (), {
            **props, "status": schema["claimed"], "assignee": agent_name,
            "claimed_until": claimed_until,
        })
        await _splice_header(
            document_id=document_id, project_id=project_id,
            live_text=live_text, tables_json=tables_json, match=match,
            new_block=new_block,
            preview=f"claim by {agent_name}: {match.group(0)[:60]}",
        )
    return {
        "outcome": outcome, "document_id": document_id,
        "assignee": agent_name, "claimed_until": claimed_until,
    }


def check_target_status(status: str, schema: dict) -> None:
    """409 unless `status` is a schema status other than the claimed one —
    the claim owns the lease and its mutual exclusion."""
    if status not in schema["statuses"]:
        _refuse("unknown_status", f"{status!r} is not in the schema's statuses",
                statuses=schema["statuses"])
    if status == schema["claimed"]:
        _refuse("use_claim_task",
                "The claimed status is set by claim_task, which owns the lease.")


def _is_task_row(row: dict | None) -> bool:
    props = (row or {}).get("props")
    return isinstance(props, dict) and props.get("type") == "task"


async def _archive_destination(
    document_id: str, schema: dict, by_id: dict,
) -> str | None:
    """The archive id a closing task moves under, or None: no `archive:`,
    already under it, or a subtask (a visible ancestor is a task).

    # WHY: only a top-level task is archived; a subtask closes in place —
    # its subtree goes to the archive with its parent — moving it out
    # alone destroys the hierarchy the parent's open-subtask check reads.
    """
    archive_id = schema["archive_id"]
    if archive_id is None:
        return None
    ancestors = (await get_ancestor_ids(document_id))[1:]
    if archive_id in ancestors or any(_is_task_row(by_id.get(a)) for a in ancestors):
        return None
    return archive_id


async def _refuse_open_subtasks(
    document_id: str, project_id: str, by_id: dict, closed: list,
) -> None:
    """409 open_subtasks when a visible descendant task is not closed.

    # WHY: reads `props`, which lags the live text by the flush plus the
    # projection; a subtask closed a second ago may still block. Accepted —
    # a spurious 409 is safe, a missed one is not; do not "fix" it by
    # reading every descendant's live text.
    """
    open_tasks = [
        {"document_id": did, "title": by_id[did].get("title"),
         "status": by_id[did]["props"].get("status")}
        for did in await get_descendant_ids(document_id, project_id)
        if _is_task_row(by_id.get(did))
        and by_id[did]["props"].get("status") not in closed
    ]
    if open_tasks:
        _refuse("open_subtasks", "Close the open subtasks first.",
                subtasks=open_tasks[:_REPORT_CAP])


async def _validate_archive(
    document_id: str, archive_id: str, project_id: str, user: dict,
    scope_root: str | None,
) -> None:
    """The archive is visible to the key and a valid destination for the
    task (cycle, parent validity, scope, memory boundary) — checked BEFORE
    the header splice, so a refusal writes nothing."""
    row = await fetch_one("documents", archive_id)
    visible = bool(
        row and not row.get("deleted_at") and row.get("project_id") == project_id
        and archive_id not in await locked_doc_ids(user["user_id"])
    )
    if visible and scope_root:
        try:
            await require_doc_in_scope(scope_root, archive_id)
        except HTTPException:
            visible = False
    if not visible:
        _refuse("archive_not_visible",
                "The schema's `archive` document is not visible to this key.",
                archive_id=archive_id)
    await _resolve_move_destination(
        await fetch_one("documents", document_id), document_id, archive_id,
        None, project_id, scope_root, None,
    )


async def _move_to_archive(
    document_id: str, archive_id: str, project_id: str, scope_root: str | None,
) -> None:
    """Move the closed task under the archive, LAST in its sibling group
    (after_id=None would land it at the top)."""
    siblings = [s for s in await sibling_rows(project_id, archive_id)
                if s["id"] != document_id]
    await move_document_command(
        document_id=document_id, parent_id=archive_id,
        after_id=siblings[-1]["id"] if siblings else None,
        project_id=project_id, scope_root=scope_root,
    )


def _frees_task(previous, status: str, schema: dict) -> bool:
    """Whether the transition returns the task to the pool (`status` a resting
    status, `previous` a working one); the rule is pinned on the line below."""
    resting = {s for s in (schema["ready"], schema["initial"], schema["ask"]) if s}
    # INVARIANT: a return from a working status to the ready, initial or ask status frees
    # the task — `assignee` goes in the same splice; a move among the three and a close keep it.
    # Why: operator ruling — the three are where a task rests and an assignment there is the
    # person's; a close records who did the work.
    return status in resting and previous in schema["statuses"] and previous not in resting


async def _decide_transition(
    *, document_id: str, status: str, agent_name: str, props: dict,
    schema: dict, by_id: dict, project_id: str, user: dict,
    scope_root: str | None, with_note: bool = False,
) -> tuple[bool, str | None]:
    """(header_change, archive_id) for a live task header, or the 409s:
    already_claimed, no_change, open_subtasks, archive_not_visible and the
    move destination's own refusals — all before anything is written."""
    previous = props.get("status")
    closing = status in schema["closed"]
    if previous == schema["claimed"]:
        _lease_verdict(props, agent_name, datetime.now(timezone.utc))
    archive_id = (
        await _archive_destination(document_id, schema, by_id) if closing else None
    )
    header_change = previous != status or "claimed_until" in props
    # WHY: the same status WITH a note rings the bell alone — the repeat of a
    # bell that failed — so no_change yields to it; every other refusal here
    # still applies.
    if not header_change and archive_id is None and not with_note:
        _refuse("no_change", f"The task is already {status!r}.")
    if closing:
        await _refuse_open_subtasks(document_id, project_id, by_id, schema["closed"])
    if archive_id is not None:
        await _validate_archive(document_id, archive_id, project_id, user, scope_root)
    return header_change, archive_id


async def execute_set_status(
    *, document_id: str, status: str, agent_name: str, project_id: str,
    schema: dict, rows: list[dict], user: dict, scope_root: str | None,
    with_note: bool = False,
) -> dict:
    """The read-decide-write of set_task_status, under the edit_lock.

    Decided on the LIVE header: a live foreign lease refuses
    (already_claimed); the write replaces `status:` and drops
    `claimed_until:`. A return from a working status to the ready, initial or
    ask status drops `assignee` in the same splice — the task is free the
    moment it is handed back; every other transition keeps it as the record
    of who worked it. Closing refuses open visible subtasks and moves a
    top-level task under the schema's `archive`, validated before the splice.
    Same status with nothing left to do → 409 no_change, unless a note rides
    along (the bell alone); same closed status with a pending archive move →
    only the move, so a move that failed after the splice is completed by
    calling again.
    """
    by_id = {r.get("id"): r for r in rows}
    async with edit_lock(document_id):
        live_text, tables_json, match, props = await _read_live_task(document_id)
        previous = props.get("status")
        header_change, archive_id = await _decide_transition(
            document_id=document_id, status=status, agent_name=agent_name,
            props=props, schema=schema, by_id=by_id, project_id=project_id,
            user=user, scope_root=scope_root, with_note=with_note,
        )
        if header_change:
            drop = ("claimed_until", "assignee") if _frees_task(
                previous, status, schema,
            ) else ("claimed_until",)
            expected = {k: v for k, v in props.items() if k not in drop}
            new_block = _splice_or_refuse(
                match.group(1), {"status": status}, drop,
                {**expected, "status": status},
            )
            await _splice_header(
                document_id=document_id, project_id=project_id,
                live_text=live_text, tables_json=tables_json, match=match,
                new_block=new_block,
                preview=f"status {previous} → {status} by {agent_name}",
            )
    if archive_id is not None:
        await _move_to_archive(document_id, archive_id, project_id, scope_root)
    return {
        "outcome": "set", "document_id": document_id, "status": status,
        "previous_status": previous, "archived_to": archive_id,
    }
