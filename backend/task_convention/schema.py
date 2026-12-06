"""The task convention's schema document: which visible document is
the schema, and how its header is validated (see SYSTEM: task-convention)."""

from __future__ import annotations

from db import get_ancestor_ids
from task_convention.common import _refuse, doc_ref_id, row_parent_id

#: The no_schema refusal text — the expected header, spelled once.
_NO_SCHEMA_DETAIL = (
    "No task schema document is visible to this key. Create one: a document "
    "whose YAML header has `type: schema`, `schema_for: task`, `statuses: "
    "[<status>...]`, `ready: <status>`, `claimed: <status>`, `closed: "
    "[<status>...]` (optional: `initial: <status>`, `ask: <status>` — the "
    "status a task parks on with a question for the person, `priority: "
    "[<value>...]` with the most urgent value FIRST — it is served first, "
    "`archive: <link to a document>` that closed top-level tasks move under), "
    "with the project's task rules in the body. A schema governs the subtree "
    "of the document it sits in, and none does so for this document's parent "
    "(or the project root) — next_task's `under` picks a sub-project that "
    "has one. A key confined to a subtree sees only that subtree: a schema "
    "ABOVE the key's root does not govern it — put the schema inside the "
    "key's subtree, or use a key rooted at the schema's level."
)


def _string_list(props: dict, field: str) -> list | None:
    """`field` as a non-empty list of strings, or None when absent. Refuses
    (invalid_schema) a present-but-wrong shape — the schema is the convention
    every task is validated against, so a half-parsed one must not serve."""
    value = props.get(field)
    if value is None:
        return None
    if not isinstance(value, list) or not value or not all(
        isinstance(v, str) and v for v in value
    ):
        _refuse(
            "invalid_schema",
            f"schema field `{field}` must be a non-empty list of strings",
        )
    return value


def _schema_status_field(props: dict, field: str, statuses: list) -> str:
    """`field` as a member of `statuses` — the ready/claimed/initial anchors."""
    value = props.get(field)
    if not isinstance(value, str):
        _refuse("invalid_schema", f"schema field `{field}` is missing")
    if value not in statuses:
        _refuse(
            "invalid_schema",
            f"schema field `{field}` ({value!r}) is not in `statuses`",
        )
    return value


def _schema_ask_field(props: dict, resolved: dict) -> str | None:
    """The optional `ask:` status — where a task parks on a question and is
    free for any agent; None when absent. Present, it must be a status that is
    none of the anchors: `initial`, `ready` and `ask` all free the task, so an
    `ask` equal to either of the first two would be a second name for it, and
    a claimed or closed `ask` would park the question where nobody looks."""
    value = props.get("ask")
    if value is None:
        return None
    taken = {resolved["initial"], resolved["ready"], resolved["claimed"],
             *resolved["closed"]}
    if value not in resolved["statuses"] or value in taken:
        _refuse(
            "invalid_schema",
            f"schema field `ask` ({value!r}) must be a status other than "
            "initial, ready, claimed and closed",
        )
    return value


def _is_task_schema(row: dict) -> bool:
    props = row.get("props")
    return (
        isinstance(props, dict)
        and props.get("type") == "schema"
        and props.get("schema_for") == "task"
    )


def _schema_row(rows: list[dict], chain: list[str | None]) -> dict:
    """The task-schema document GOVERNING `chain` among the header-bearing
    `rows` (visible_header_docs output — the same visibility decision every
    property consumer uses), or the 409s no_schema / ambiguous_schema.

    `chain` is the starting container's ids nearest-first, ending with None
    (the project root): the first level that is the `parent_id` of exactly
    one schema wins; two at one level are refused; none up to the root is
    no_schema.
    """
    schemas = [r for r in rows if _is_task_schema(r)]
    for level in chain:
        here = [r for r in schemas if row_parent_id(r) == level]
        if len(here) > 1:
            ids = ", ".join(r.get("id") or "?" for r in here)
            _refuse(
                "ambiguous_schema",
                f"{len(here)} visible documents claim to be the task "
                f"schema ({ids}) — keep exactly one.",
            )
        if here:
            return here[0]
    _refuse("no_schema", _NO_SCHEMA_DETAIL)


async def governing_task_schema(rows: list[dict], container: str | None) -> dict:
    """resolve_task_schema over the chain of a starting `container`: the
    container, its parents up the tree (get_ancestor_ids — a PK walk, depth
    2–4), then None (the project root). A None container is the root itself."""
    chain = await get_ancestor_ids(container) if container else []
    return resolve_task_schema(rows, [*chain, None])


def resolve_task_schema(rows: list[dict], chain: list[str | None]) -> dict:
    """Find and validate the task-schema document GOVERNING `chain` (see
    _schema_row) among the visible header-bearing `rows`.

    409 {no_schema | ambiguous_schema | invalid_schema}; returns the fields.
    """
    row = _schema_row(rows, chain)
    props = row["props"]
    statuses = _string_list(props, "statuses")
    if statuses is None:
        _refuse("invalid_schema", "schema field `statuses` is missing")
    closed = _string_list(props, "closed")
    if closed is None:
        _refuse("invalid_schema", "schema field `closed` is missing")
    for c in closed:
        if c not in statuses:
            _refuse("invalid_schema",
                    f"schema field `closed` has {c!r} not in `statuses`")
    initial = props.get("initial")
    if initial is None:
        initial = statuses[0]
    elif initial not in statuses:
        _refuse("invalid_schema",
                f"schema field `initial` ({initial!r}) is not in `statuses`")
    resolved = {
        "schema_id": row.get("id"), "title": row.get("title"),
        "statuses": statuses,
        "ready": _schema_status_field(props, "ready", statuses),
        "claimed": _schema_status_field(props, "claimed", statuses),
        "closed": closed,
        "initial": initial if initial is not None else statuses[0],
        "priority": _string_list(props, "priority"),
        "archive_id": _schema_archive_id(props),
        **_schema_name_fields(props),
    }
    resolved["ask"] = _schema_ask_field(props, resolved)
    return resolved


def _schema_name_fields(props: dict) -> dict:
    """The optional list name: `project:` (a string) and `aliases:` (a list
    of strings), returned raw — the agent maps a person's words to a list
    itself; present but mistyped refuses (invalid_schema)."""
    project = props.get("project")
    if project is not None and not isinstance(project, str):
        _refuse("invalid_schema", "schema field `project` must be a string")
    return {"project": project, "aliases": _string_list(props, "aliases") or []}


def _schema_archive_id(props: dict) -> str | None:
    """The optional `archive:` document id (a Lore link or a bare id), None
    when absent; present but unresolvable refuses (invalid_schema)."""
    raw = props.get("archive")
    if raw is None:
        return None
    archive_id = doc_ref_id(raw)
    if archive_id is None:
        _refuse("invalid_schema",
                f"schema field `archive` ({raw!r}) is not a document link or id")
    return archive_id
