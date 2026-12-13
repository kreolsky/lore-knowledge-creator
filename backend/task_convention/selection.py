"""The task convention's selection: which task is next over the visible
rows and the schema, and every list's view for list_tasks
(see SYSTEM: task-convention)."""

from __future__ import annotations

from datetime import datetime

from fastapi import HTTPException

from db import get_descendant_ids
from task_convention.common import (
    _REPORT_CAP,
    _parse_iso,
    doc_ref_id,
    refusal_text,
    row_parent_id,
)
from task_convention.schema import (
    _is_task_schema,
    governing_task_schema,
    resolve_task_schema,
)


def _dep_block_reason(
    props: dict, by_id: dict, closed: list, closed_by_id: dict[str, list],
) -> str | None:
    """Why `depends` blocks this task, or None when every dependency is
    closed — by the `closed` list of the dependency's OWN list
    (`closed_by_id`, default `closed`). Unresolvable entries and invisible
    targets block with their own reasons — a dependency the caller cannot
    see is not satisfied. The caller has already refused a non-str/non-list
    shape (invalid, not blocked)."""
    deps = props.get("depends")
    if deps is None:
        return None
    entries = [deps] if isinstance(deps, str) else deps
    for entry in entries:
        dep_id = doc_ref_id(entry)
        if dep_id is None:
            return f"dependency unresolvable: {entry!r}"
        dep = by_id.get(dep_id)
        if dep is None:
            return f"dependency not visible: {dep_id}"
        dep_status = (dep.get("props") or {}).get("status")
        if dep_status not in closed_by_id.get(dep_id, closed):
            return f"dependency not closed: {dep_id} (status {dep_status!r})"
    return None


def _task_view(row: dict, stale: bool = False) -> dict:
    out = {
        "document_id": row.get("id"), "title": row.get("title"),
        "parent_id": row.get("parent_id"), "props": row.get("props"),
    }
    if stale:
        out["stale"] = True
    return out


def _classify_task(
    row: dict, schema: dict, now: datetime, agent_name: str | None,
) -> tuple[str, object]:
    """One visible row's offer state: ("invalid", reason | error),
    ("skip", None) — not a task / not this loop's turn —, ("in_progress",
    None) — an active claim —, ("reserved", assignee) — a ready task assigned
    to someone other than `agent_name` (any assignee when it is None) — or
    ("available", stale: bool)."""
    error = row.get("props_error")
    props = row.get("props")
    if error:
        return "invalid", error
    if not isinstance(props, dict) or props.get("type") != "task":
        return "skip", None
    status = props.get("status")
    if not isinstance(status, str):
        return "invalid", "missing status"
    if status not in schema["statuses"]:
        return "invalid", f"unknown status {status!r}"
    stale = False
    if status == schema["ready"]:
        assignee = props.get("assignee")
        if isinstance(assignee, str) and assignee and assignee != agent_name:
            return "reserved", assignee
    elif status == schema["claimed"]:
        until = _parse_iso(props.get("claimed_until"))
        if until is None or until > now:
            return "in_progress", None  # never offered, listed for resume
        stale = True
    else:
        return "skip", None  # closed / intermediate status: not this turn
    return "available", stale


def _malformed_field(props: dict, priorities: list | None) -> str | None:
    """Why a field the selection reads has a shape it cannot honor, or None.

    A malformed field is REPORTED in `invalid`, never silently dropped or
    coerced: a dropped `depends` would offer a task its author blocked, an
    unhashable `priority` would 500 the selection for every task in the
    project, and a typo'd priority sorted last would demote urgent work with
    no signal (no-silent-degradation). A schema without a `priority` list
    opts out of ordering, so a task's priority is then not checked."""
    deps = props.get("depends")
    if deps is not None and not isinstance(deps, (str, list)):
        return "depends must be a string or a list of strings"
    priority = props.get("priority")
    if isinstance(priority, (list, dict)):
        return "priority must be a single value"
    if priorities and priority is not None and priority not in priorities:
        return f"unknown priority {priority!r}"
    return None


def _scan_rows(
    rows: list[dict], schema: dict, by_id: dict, now: datetime,
    agent_name: str | None, closed_by_id: dict[str, list],
) -> tuple[dict[str, list[dict]], list[tuple[dict, bool]]]:
    """One pass over the visible rows → ({invalid, blocked, reserved,
    in_progress}, available)."""
    report: dict[str, list[dict]] = {
        "invalid": [], "blocked": [], "reserved": [], "in_progress": [],
    }
    invalid, blocked = report["invalid"], report["blocked"]
    available: list[tuple[dict, bool]] = []
    for row in rows:
        state, payload = _classify_task(row, schema, now, agent_name)
        rid, title = row.get("id"), row.get("title")
        if state == "invalid":
            invalid.append({"document_id": rid, "title": title, "reason": payload})
        elif state == "reserved":
            report["reserved"].append(
                {"document_id": rid, "title": title, "assignee": payload})
        elif state == "in_progress":
            props = row["props"]
            report["in_progress"].append({
                "document_id": rid, "title": title,
                "assignee": props.get("assignee"),
                "claimed_until": props.get("claimed_until"),
            })
        elif state == "available":
            shape_error = _malformed_field(row["props"], schema["priority"])
            if shape_error is not None:
                invalid.append({"document_id": rid, "title": title, "reason": shape_error})
                continue
            reason = _dep_block_reason(
                row["props"], by_id, schema["closed"], closed_by_id,
            )
            if reason is not None:
                blocked.append({"document_id": rid, "title": title, "reason": reason})
            else:
                available.append((row, payload))
    return report, available


def _schema_container(rows: list[dict], schema_id: str) -> str | None:
    """Where the governing schema sits in the tree: its row's parent."""
    return next(
        (row_parent_id(r) for r in rows if r.get("id") == schema_id), None,
    )


def nested_list_containers(
    rows: list[dict], schema_id: str, below: set[str] | None,
) -> list[str]:
    """Parent ids of the visible task schemas that are lists NESTED under the
    governing schema `schema_id`: strictly below its own container. `below`
    is that container's descendants — None when it is the project root, where
    every non-root container is below. The pure half of drop_nested_lists."""
    container = _schema_container(rows, schema_id)
    out: list[str] = []
    for row in rows:
        if not _is_task_schema(row) or row.get("id") == schema_id:
            continue
        parent = row_parent_id(row)
        if (
            parent is not None and parent != container
            and (below is None or parent in below)
        ):
            out.append(parent)
    return out


async def drop_nested_lists(
    candidates: list[dict], rows: list[dict], schema_id: str,
    project_id: str, below: set[str] | None = None,
) -> list[dict]:
    """The next_task candidates minus every task of a NESTED list — the
    subtree of each other visible schema strictly below the governing one's
    container (nested_list_containers).

    # WHY: one list is one subtree. An agent working the root list is never
    # offered a sub-project's task, whose statuses belong to that sub-project's
    # own schema. A schema ABOVE the governing level is no other list (it
    # only governs wider); one between the starting container and the
    # governing level cannot exist — it would have been nearest — so the
    # starting subtree itself is never dropped.
    """
    container = _schema_container(rows, schema_id)
    if below is None and container:
        # WHY optional: list_tasks has the container's subtree already.
        below = set(await get_descendant_ids(container, project_id))
    nested: set[str] = set()
    for parent in nested_list_containers(rows, schema_id, below):
        nested.update({parent, *await get_descendant_ids(parent, project_id)})
    if not nested:
        return candidates
    return [r for r in candidates if r.get("id") not in nested]


async def dependency_closed_lists(
    candidates: list[dict], rows: list[dict], schema: dict,
) -> dict[str, list]:
    """The `closed` list of each visible dependency of a candidate task, by
    the schema governing THAT dependency — the one nearest up the tree from
    its parent (governing_task_schema, cached per parent).

    # WHY: a task may depend on a task of another list, whose statuses
    # belong to that list's schema — judged by the depending task's schema a
    # dependency closed as `готово` would block a `done`-list task forever.
    # A dependency whose own chain is refused (ambiguous / no / invalid
    # schema) stays judged by the governing schema and so reports
    # `dependency not closed` with its status — blocked, never silently met.
    """
    by_id = {r.get("id"): r for r in rows}
    dep_ids: set[str] = set()
    for row in candidates:
        deps = (row.get("props") or {}).get("depends")
        entries = [deps] if isinstance(deps, str) else deps
        if not isinstance(entries, list):
            continue
        dep_ids.update(
            d for d in map(doc_ref_id, entries) if d in by_id
        )
    by_parent: dict[str | None, list | None] = {}
    out: dict[str, list] = {}
    for dep_id in dep_ids:
        parent = row_parent_id(by_id[dep_id])
        if parent not in by_parent:
            try:
                by_parent[parent] = (
                    await governing_task_schema(rows, parent)
                )["closed"]
            except HTTPException:
                by_parent[parent] = None
        closed = by_parent[parent]
        if closed is not None and closed != schema["closed"]:
            out[dep_id] = closed
    return out


def select_next_task(
    rows: list[dict], schema: dict, *, now: datetime,
    lookup: list[dict] | None = None, agent_name: str | None = None,
    closed_by_id: dict[str, list] | None = None,
) -> dict:
    """The next_task answer over the candidate `rows`: the first AVAILABLE task
    (ready, or a claim whose lease has lapsed, with every dependency closed),
    ordered by the task's `priority` value in the schema's `priority` list
    (missing = last) then `created_at` (the rows' own order — the sort is
    stable), plus the counts and the capped invalid/blocked reports.

    A broken header is REPORTED in `invalid` (it may be a typo'd task — the
    no-silent-drop posture of find_documents' header_errors), never offered.

    `lookup` is every row visible to the key (default: `rows`) — dependencies
    resolve against it, not against the candidates: a task narrowed by
    `under` may depend on a task outside that subtree, and it is satisfied
    when that task is closed. `closed_by_id` (dependency_closed_lists) names
    the closed statuses of a dependency in ANOTHER list; absent = this
    schema's.

    A ready task carrying an `assignee` other than `agent_name` is reserved:
    never offered, listed in `reserved`. An actively claimed task is listed
    in `in_progress` so its holder can resume it. A task parked on the
    schema's `ask` status is offered to nobody — it waits for the person.
    """
    by_id = {r.get("id"): r for r in (rows if lookup is None else lookup)}
    report, available = _scan_rows(
        rows, schema, by_id, now, agent_name, closed_by_id or {},
    )
    prio_order = {p: i for i, p in enumerate(schema["priority"] or [])}
    available.sort(
        key=lambda pair: prio_order.get(
            (pair[0].get("props") or {}).get("priority"), len(prio_order),
        ),
    )
    return {
        "task": _task_view(*available[0]) if available else None,
        "schema_id": schema["schema_id"],
        "initial": schema["initial"],
        "ask": schema["ask"],
        "counts": {
            "available": len(available),
            **{name: len(items) for name, items in report.items()},
            "stale": sum(1 for _row, stale in available if stale),
        },
        **{name: items[:_REPORT_CAP] for name, items in report.items()},
    }


_LIST_TASKS_CAP = 50


def _list_view(schema: dict, container: str | None, tasks: list[dict]) -> dict:
    """One list_tasks entry: the list's name, complete status counts and its
    not-closed tasks, capped."""
    counts: dict[str, int] = {}
    open_tasks: list[dict] = []
    for row in tasks:
        props = row.get("props") or {}
        status = props.get("status")
        counts[str(status)] = counts.get(str(status), 0) + 1
        if status not in schema["closed"]:
            open_tasks.append({
                "document_id": row.get("id"), "title": row.get("title"),
                "status": status, "priority": props.get("priority"),
                "assignee": props.get("assignee"),
            })
    return {
        "schema_id": schema["schema_id"], "container_id": container,
        "project": schema["project"], "aliases": schema["aliases"],
        "counts": counts, "tasks": open_tasks[:_LIST_TASKS_CAP],
    }


async def _task_list_entry(
    schema_row: dict, visible: list[dict], project_id: str,
) -> dict:
    """The list governed by `schema_row`, or {schema_id, container_id, error}
    when its schema is refused (ambiguous / invalid)."""
    container = row_parent_id(schema_row)
    try:
        schema = resolve_task_schema(visible, [container])
    except HTTPException as exc:
        return {"schema_id": schema_row.get("id"), "container_id": container,
                "error": refusal_text(exc)}
    inside = (
        set(await get_descendant_ids(container, project_id))
        if container else None
    )
    tasks = [
        r for r in visible
        if (r.get("props") or {}).get("type") == "task"
        and (inside is None or r.get("id") in inside)
    ]
    tasks = await drop_nested_lists(
        tasks, visible, schema["schema_id"], project_id, below=inside,
    )
    return _list_view(schema, container, tasks)


async def task_lists(
    visible: list[dict], project_id: str, only_schema_id: str | None = None,
) -> list[dict]:
    """The list_tasks answer's `lists`: every visible task schema's list
    (or only `only_schema_id`'s), each resolved on its own.

    # WHY: one broken schema must not hide the others — a refusal becomes
    # that entry's `error`, while next_task / claim_task keep refusing.
    # Status filtering only: availability and dependencies stay next_task's.
    """
    rows = [
        r for r in visible if _is_task_schema(r)
        and (only_schema_id is None or r.get("id") == only_schema_id)
    ]
    return [await _task_list_entry(r, visible, project_id) for r in rows]
