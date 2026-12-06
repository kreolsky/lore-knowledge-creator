"""# SYSTEM: task-convention — the tasks feature's convention half: schema
resolve, list_tasks over every list, next_task selection, claim_task,
set_task_status.

Tasks are documents with properties plus a convention on top: the properties half (the header grammar, the
projection, find_documents, the visibility decision) is doc_properties.py;
THIS module owns what the convention adds — which document is the schema,
which task is next, and the two writes the loop makes (the claim and the
status transition, which archives a closed top-level task).

# ARCH (the schema is a document, validated at READ time): a visible doc whose
# header has `type: schema, schema_for: task` names the statuses, the
# ready/claimed/closed anchors, the optional initial status, the optional
# `ask` status (where a task parks on a question for the person, free for any
# agent), the optional priority order (most urgent FIRST — index 0 is served
# first) and the optional `archive:` document closed top-level tasks move
# under; its BODY
# is the project's own task rules (log heading, definition of done), read
# by the agent, never parsed here. Editing the
# schema therefore needs no re-projection of every task — next_task /
# claim_task re-validate it on every call. A schema GOVERNS the subtree of
# the document it sits in (at the project root: the whole project) and the
# one nearest up the tree from the task's container is THE schema — one
# project can hold several isolated lists, a sub-project with its own
# statuses. None on that chain → 409 {code: no_schema} naming the expected
# header; two at one level → 409 listing their ids (no silent pick); an
# anchor outside `statuses` → 409 naming the field.

# ARCH (claim is coordination, not access control): any read-write key can
# still edit the header with edit_document — the claim only records WHO works
# the task and until when. The mutual exclusion is the cross-replica
# doc_edit_lock around the read-decide-write (the same Redis lock every agent
# edit apply path takes), plus the header text itself as the verdict: the
# claim decision is made on the LIVE text (resolve_live_doc_state — never
# `props`, which lags the ~1 s flush plus the projection subscriber), so a
# task claimed a moment ago answers 409 already_claimed even though
# next_task (a `props` reader) may still have offered it.

# ARCH (lease is lazy): TASK_CLAIM_LEASE hours, renewed by calling claim_task
# again with the same agent_name. Expiry is decided per read — next_task
# offers a stale claim, claim_task takes it over — so there is no cron and
# the server never edits content without an actor. The human escape hatch is
# editing `status` by hand: the claim is void the moment status != claimed,
# with no cleanup state anywhere.
"""

# The package's five files, one per concern, in dependency order (common ←
# schema ← selection, common ← header ← writes; no file imports this root —
# the re-exports below serve importers only):
#   common.py    — what two or more of the other files share: the one refusal
#                  shape, the small header readers, the report cap
#   schema.py    — which document is the schema, and how its header is validated
#   selection.py — which task is next, and every list's view
#   header.py    — what may be written into a task header, the live read, and
#                  the one splice that writes it
#   writes.py    — the claim and the status transition, their decisions and
#                  the archive move

from task_convention.common import doc_ref_id, refusal_text, row_parent_id
from task_convention.header import (
    AGENT_NAME_RE,
    HeaderLineError,
    build_claimed_block,
    splice_header_keys,
)
from task_convention.schema import governing_task_schema, resolve_task_schema
from task_convention.selection import (
    dependency_closed_lists,
    drop_nested_lists,
    nested_list_containers,
    select_next_task,
    task_lists,
)
from task_convention.writes import (
    TASK_CLAIM_LEASE,
    check_target_status,
    execute_claim,
    execute_set_status,
)

__all__ = [
    "AGENT_NAME_RE",
    "HeaderLineError",
    "TASK_CLAIM_LEASE",
    "build_claimed_block",
    "check_target_status",
    "dependency_closed_lists",
    "doc_ref_id",
    "drop_nested_lists",
    "execute_claim",
    "execute_set_status",
    "governing_task_schema",
    "nested_list_containers",
    "refusal_text",
    "resolve_task_schema",
    "row_parent_id",
    "select_next_task",
    "splice_header_keys",
    "task_lists",
]
