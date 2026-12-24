"""Document-property agent tool CONSTANTS: the `tasks` skill's pack — the
query half (find_documents) and the task-loop half (next_task, claim_task,
set_task_status).
Pure data — imports nothing (leaf), mirroring specs/pipelines.py.

# ARCH: unlike the pipelines pack these tools ARE public — surfaces agent +
# tool_api + mcp. Why MCP is the point: the feature's goal is an EXTERNAL
# coding agent on an MCP key working the project's backlog, and the claim is
# coordination, not access control (every write is checkpointed and
# reversible). The shipped `tasks` skill (backend/configs/skill_tasks.md)
# packs them out of the in-app core; the skill-disabled gate is per-handler
# (_refuse_tasks_disabled), not a surface difference — MCP and the Tool-API
# serve the tools regardless of the pack (INVARIANT(security) in
# routes/tool_api/_common.py). claim_task and set_task_status carry `apply`
# (the in-app driver can hold the write for its approval card; MCP
# force-applies as always).
"""
FIND_DOCUMENTS_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "find_documents",
        "description": (
            "List this project's documents by the properties in their YAML "
            "header — the `---` frontmatter block at the very top of the "
            "content (documents without one never match). `where` is "
            "{key: value | [values]}: exact equality on top-level header keys "
            "only; a list value means any-of. Equality is exact on the JSON "
            "value: `priority: 1` matches 1, not \"1\"; `done: true` matches "
            "true, not \"true\". Dates and datetimes in headers are stored as "
            "ISO 8601 UTC strings (`2026-11-22`, `2026-11-22T10:00:00+00:00` "
            "— a naive datetime is UTC), so match them as strings. Returns "
            "{results: [{document_id, title, parent_id, props}], header_errors: "
            "[{document_id, title, error}]} — every visible document whose header "
            "failed to parse is listed in header_errors (capped at 20), so a "
            "typo'd document is reported, never silently absent. In a YAML "
            "flow sequence a Lore link must be quoted (`depends: "
            "[\"[Схема](doc:id)\"]`), or the header itself fails to parse."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "where": {
                    "type": "object",
                    "description": (
                        "Top-level header keys to match by exact equality; a "
                        "list value matches any of its entries. Omit to list "
                        "every visible header-bearing document."
                    ),
                    "additionalProperties": True,
                },
                "under": {
                    "type": "string",
                    "description": (
                        "Only documents inside this document's subtree "
                        "(itself + descendants). Omit: the whole project."
                    ),
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 200,
                    "description": "Maximum results (default 50).",
                },
            },
            "required": [],
        },
    },
}

LIST_TASKS_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "list_tasks",
        "description": (
            "List the project's task lists with their open tasks — use it to "
            "answer «какие задачи?» and to find the list a new task goes "
            "into. A list is the subtree governed by a task schema document "
            "(`type: schema`, `schema_for: task`); its header may name the "
            "list with `project: <name>` and `aliases: [<synonym>, ...]` — "
            "match the person's words to these yourself; a list with "
            "`project: null` is named by its container document's title "
            "(`container_id`, null = the top level). Returns {lists: "
            "[{schema_id, container_id, project, aliases, counts: "
            "{<status>: n}, tasks: [{document_id, title, status, priority, "
            "assignee}]}], current_chat}. `tasks` holds the tasks whose "
            "status is not a closed one (at most 50; `counts` is complete). "
            "A list whose schema is broken comes as {schema_id, "
            "container_id, error} — report it, the other lists stay valid. "
            "`current_chat` is this chat's id (null off a chat): write it "
            "into a new task's header as `source_chat: <id>`; "
            "from another chat, read_my_chat(chat_id=<id>) opens it again "
            "for its author while it is visible to chat search."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "under": {
                    "type": "string",
                    "description": (
                        "Only the list governing this document (the schema "
                        "nearest up the tree from it). Omit: every list."
                    ),
                },
            },
            "required": [],
        },
    },
}

NEXT_TASK_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "next_task",
        "description": (
            "Pick the next available task from ONE task list — the project's "
            "root list, or a sub-project's own list when `under` names its "
            "document. Tasks are documents whose YAML header has `type: "
            "task`. A list is governed by the schema document nearest up "
            "the tree from where you look: a visible document whose header "
            "has `type: schema`, `schema_for: task`, `statuses: [...]`, "
            "`ready:` and `claimed:` statuses and `closed: [...]` "
            "(optional: `initial:`, "
            "`ask:` — the status a task parks on with a question for the "
            "person, `priority: [...]` — most urgent value FIRST, served first, "
            "`archive:` — a document link closed top-level tasks move under), "
            "with the list's task rules in its body. A project may hold "
            "several lists, each with its own statuses; the tasks of a list "
            "nested inside the one you look at are never offered here — "
            "pass its document as `under`. A task whose "
            "`priority` is not in that list is reported in `invalid`, not "
            "offered. Pass `agent_name`: a ready task whose `assignee` is "
            "someone else (any assignee, without `agent_name`) is not offered "
            "and is listed in `reserved`; actively claimed tasks are listed in "
            "`in_progress` — resume your own from there. A task on the `ask` "
            "status waits for the person and is offered to nobody. "
            "Returns {task, schema_id, initial, ask, counts: {available, "
            "blocked, invalid, reserved, in_progress, stale}, invalid: [...], "
            "blocked: [...], reserved: [{document_id, title, assignee}], in_progress: "
            "[{document_id, title, assignee, claimed_until}]}. `task` is null "
            "when nothing is available. Available = ready, or claimed with an "
            "expired lease (`stale: true`), and every `depends` entry (a "
            "quoted Lore link like \"[t](doc:id)\" or a bare document id) "
            "resolved to a visible document whose status is in the schema's "
            "`closed` list. `initial` is the status of a new task nobody "
            "sent to work yet — a reminder, or work you found by yourself; a "
            "task the person sends to work gets the schema's `ready` status. "
            "`ask` is null when the schema has none. A task offered by "
            "next_task may already be re-claimed by "
            "the time you call claim_task — the 409 already_claimed answer "
            "tells you to call next_task again. Before the first task, read "
            "the `tasks` skill (MCP without skills: `get_skill`) and the "
            "schema document (`schema_id`)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "under": {
                    "type": "string",
                    "description": (
                        "Only tasks inside this document's subtree "
                        "(itself + descendants) — which picks that "
                        "subtree's own task list: the schema nearest up "
                        "the tree from it governs. Omit: the whole "
                        "project under its root list (the tasks of a "
                        "nested sub-project's list are not offered)."
                    ),
                },
                "agent_name": {
                    "type": "string",
                    "description": (
                        "Your name, as you pass it to claim_task — tasks "
                        "assigned to it are offered to you."
                    ),
                },
            },
            "required": [],
        },
    },
}

CLAIM_TASK_TOOL: dict = {
    "type": "function",
    "mutating": True,
    "function": {
        "name": "claim_task",
        "description": (
            "Claim (or renew) a task document: sets `status:` to the "
            "schema's `claimed` status and upserts `assignee` and "
            "`claimed_until` in its YAML header — one header-only splice, "
            "checkpointed and reversible in the Lore History panel. Requires "
            "the schema document governing the task — the one nearest up "
            "the tree from the task's parent, the rule next_task resolves "
            "by. The lease is 4 hours; "
            "renew by calling again with the same `agent_name`. Outcomes: "
            "`claimed`, `renewed` (same agent), `taken_over` (an expired "
            "lease); 409 `already_claimed` (call next_task again for another "
            "task), 409 `reserved` (assigned to someone else), 409 "
            "`not_ready` / `not_a_task`. The claim is coordination, not "
            "access control: finish by writing the work log under the "
            "heading the schema body names and calling set_task_status with "
            "a review status — close only when the person asks. Before the first "
            "task, read the `tasks` skill (MCP without skills: `get_skill`) "
            "and the schema document."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "document_id": {
                    "type": "string",
                    "description": "The task document to claim.",
                },
                "agent_name": {
                    "type": "string",
                    "description": (
                        "Who is claiming, written into the header's "
                        "`assignee`: letters and digits of any script, "
                        "spaces and ._@-, starting with a letter or digit, "
                        "up to 64 characters (no newline, no colon)."
                    ),
                },
                "apply": {
                    "type": "string",
                    "enum": ["confirm", "auto"],
                    "description": (
                        "confirm (default) asks the user via the approval "
                        "card; auto applies when allowed."
                    ),
                },
            },
            "required": ["document_id", "agent_name"],
        },
    },
}

SET_TASK_STATUS_TOOL: dict = {
    "type": "function",
    "mutating": True,
    "function": {
        "name": "set_task_status",
        "description": (
            "Set a task document's status — hand it back (a review status), "
            "park it on a question (the schema's `ask` status, with `note`), "
            "or close it (a `closed` status, ONLY when the person asks). "
            "Replaces `status:` and removes `claimed_until` in its YAML "
            "header. A return from a working status to the schema's "
            "`initial`, `ready` or `ask` status also removes `assignee` — the "
            "task is free for any agent; every other transition keeps it as "
            "the record of who worked it. `note` is your question for the "
            "person, up to 1500 characters: the server writes it as a system "
            "note on the task with a link to the task, and marks it unread "
            "for the key's owner. The person answers in a chat, never in the "
            "note. The answer carries `note: created` or `note: failed` — on "
            "failed, repeat the same call once. The same status given again "
            "WITH a note rings the bell alone; without one it is `no_change`. "
            "One header-only splice, checkpointed and reversible in the Lore "
            "History panel. Closing a top-level task moves it LAST under the "
            "schema's `archive` document (a subtask closes in place and goes "
            "with its parent). Returns {outcome: set, document_id, status, "
            "previous_status, archived_to, note?}. 409 `use_claim_task` (the "
            "claimed status belongs to claim_task), `already_claimed` "
            "(another agent's live lease), `no_change`, `open_subtasks` "
            "(close them first), `archive_not_visible`, `unknown_status`. A "
            "failure after a close is completed by calling again with the "
            "same status and note. Never close a task by editing its header."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "document_id": {
                    "type": "string",
                    "description": "The task document.",
                },
                "status": {
                    "type": "string",
                    "description": (
                        "A status from the schema's `statuses`, not the "
                        "`claimed` one."
                    ),
                },
                "agent_name": {
                    "type": "string",
                    "description": (
                        "Who is acting, as passed to claim_task (same "
                        "grammar); recorded in the History checkpoint."
                    ),
                },
                "note": {
                    "type": "string",
                    "maxLength": 1500,
                    "description": (
                        "The question for the person — the bell. The server "
                        "writes it as a system note on the task (the question "
                        "first, a link to the task last) and marks it unread "
                        "for the key's owner. Answered in a chat, never in "
                        "the note."
                    ),
                },
                "apply": {
                    "type": "string",
                    "enum": ["confirm", "auto"],
                    "description": (
                        "confirm (default) asks the user via the approval "
                        "card; auto applies when allowed."
                    ),
                },
            },
            "required": ["document_id", "status", "agent_name"],
        },
    },
}
