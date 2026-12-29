"""The ONE declaration per agent tool.

Each `register(...)` ties a tool's FIVE aspects together — wire spec (from
agent_tools.specs), request model (models), handler (dotted path, resolved
lazily), surfaces, and the optional agent env gate — and nothing else in Python
needs to repeat them: the agent toolset (AGENT_TOOLS / agent_toolset /
MUTATING_TOOLS via agent.tools), the Tool-API POST routes
(agent_tools.routing), and the MCP surface all derive from this table.

DECLARATION ORDER IS THE SERVING ORDER: agent_toolset() filters it, never
re-sorts, and the "mcp" subset of it is AGENT_TOOLS. Order: the public base
surface (reads → mutates — the tools every surface serves), then the agent-only
tools (gated first, then always-served).

The base entries iterate the spec LISTS (READ_TOOLS + MUTATE_TOOLS) so the
declaration never drifts from the spec constants' own order.
"""
from artifacts import artifact_enabled, html_node_sentence

from agent_tools.registry import ToolEntry, register
from agent_tools.specs.chat_recall import (
    EXPORT_CHAT_TOOL,
    LIST_MY_CHATS_TOOL,
    READ_MY_CHAT_TOOL,
    SEARCH_MY_CHATS_TOOL,
    VIEW_CHAT_IMAGE_TOOL,
)
from agent_tools.specs.media import (
    GENERATE_IMAGE_TOOL,
    IMPORT_FILE_TOOL,
    REPLACE_ARTIFACT_PAGE_TOOL,
    REPROCESS_REFERENCE_TOOL,
    SANDBOX_FETCH_ARTIFACT_TOOL,
    SANDBOX_FETCH_REFERENCE_TOOL,
    SANDBOX_FETCH_SKILL_TOOL,
    SANDBOX_RUN_KILL_TOOL,
    SANDBOX_RUN_STATUS_TOOL,
    SANDBOX_TOOL,
    SANDBOX_VIEW_IMAGE_TOOL,
)
from agent_tools.specs.memory import (
    APPLY_MEMORY_VERDICTS_TOOL,
    CONSOLIDATE_MEMORY_TOOL,
    LIST_MEMORY_CANDIDATES_TOOL,
    NEXT_REFERENCE_TOOL,
    REOPEN_CONSOLIDATION_TOOL,
    SAVE_CHAT_FACTS_TOOL,
    SET_FACT_ANCHOR_TOOL,
)
from agent_tools.specs.mutate import (
    MOVE_CHAT_TOOL,
    MUTATE_TOOLS,
    SET_CHAT_PERSONA_TOOL,
)
from agent_tools.specs.pipelines import (
    BIND_PIPELINE_TOOL,
    LIST_PIPELINES_TOOL,
    PIPELINE_RUNS_TOOL,
    RUN_PIPELINE_TOOL,
    UNBIND_PIPELINE_TOOL,
)
from agent_tools.specs.properties import (
    CLAIM_TASK_TOOL,
    FIND_DOCUMENTS_TOOL,
    LIST_TASKS_TOOL,
    NEXT_TASK_TOOL,
    SET_TASK_STATUS_TOOL,
)
from agent_tools.specs.read import (
    GET_FACT_HISTORY_TOOL,
    GET_MEMORY_FACTS_TOOL,
    READ_TOOLS,
    VIEW_REFERENCE_IMAGE_TOOL,
)
from agent_tools.specs.secrets import (
    CONNECT_PAGE_DATA_TOOL,
    HTTP_REQUEST_TOOL,
    LIST_SECRETS_TOOL,
)
from agent_tools.specs.skills import SAVE_SKILL_TOOL
from models import (
    ToolAddTableColumn,
    ToolAddTableRows,
    ToolAppendDocument,
    ToolApplyMemoryVerdicts,
    ToolBindPipeline,
    ToolClaimTask,
    ToolConnectPageData,
    ToolConsolidateMemory,
    ToolCreateDocument,
    ToolCreateTable,
    ToolDiffDocumentVersions,
    ToolEditDocument,
    ToolEditTableCell,
    ToolExportChat,
    ToolExportSubtreeMd,
    ToolFindDocuments,
    ToolGenerateImage,
    ToolGetFactHistory,
    ToolGetLinks,
    ToolGetMemoryFacts,
    ToolGetProjectStructure,
    ToolHttpRequest,
    ToolImportFile,
    ToolImportSubtreeMd,
    ToolListDocumentVersions,
    ToolListMemoryCandidates,
    ToolListMyChats,
    ToolListPipelines,
    ToolListSecrets,
    ToolListTasks,
    ToolMoveChat,
    ToolMoveDocument,
    ToolNextReference,
    ToolNextTask,
    ToolPipelineRuns,
    ToolReadDocument,
    ToolReadMyChat,
    ToolRenameDocument,
    ToolReopenConsolidation,
    ToolReplaceArtifactPage,
    ToolReprocessReference,
    ToolRestoreDocumentVersion,
    ToolRunPipeline,
    ToolSandboxBash,
    ToolSandboxFetchArtifact,
    ToolSandboxFetchReference,
    ToolSandboxFetchSkill,
    ToolSandboxRunKill,
    ToolSandboxRunStatus,
    ToolSandboxViewImage,
    ToolSaveChatFacts,
    ToolSaveSkill,
    ToolSearch,
    ToolSearchMyChats,
    ToolSetChatPersona,
    ToolSetFactAnchor,
    ToolSetTaskStatus,
    ToolUnbindPipeline,
    ToolViewChatImage,
    ToolViewReferenceImage,
)

# ─── The public base surface (pi + tool_api + mcp) ────────────────────────────
# (model, handler) per base tool, in READ_TOOLS + MUTATE_TOOLS order.
_BASE: tuple[tuple[type, str], ...] = (
    # READ_TOOLS: search_materials, read_document, get_project_structure,
    # get_links, export_subtree_md, list_document_versions, diff_document_versions
    (ToolSearch, "routes.tool_api.reads:tool_search_materials"),
    (ToolReadDocument, "routes.tool_api.reads:tool_read_document"),
    (ToolGetProjectStructure, "routes.tool_api.reads:tool_get_project_structure"),
    (ToolGetLinks, "routes.tool_api.reads:tool_get_links"),
    (ToolExportSubtreeMd, "routes.tool_api.subtree:tool_export_subtree_md"),
    (ToolListDocumentVersions, "routes.tool_api.reads:tool_list_document_versions"),
    (ToolDiffDocumentVersions, "routes.tool_api.reads:tool_diff_document_versions"),
    # MUTATE_TOOLS: create_document .. import_subtree_md, restore_document_version
    (ToolCreateDocument, "routes.tool_api.creates:tool_create_document"),
    (ToolEditDocument, "routes.tool_api.edits:tool_edit_document"),
    (ToolEditTableCell, "routes.tool_api.edits:tool_edit_table_cell"),
    (ToolCreateTable, "routes.tool_api.edits:tool_create_table"),
    (ToolAddTableRows, "routes.tool_api.edits:tool_add_table_rows"),
    (ToolAddTableColumn, "routes.tool_api.edits:tool_add_table_column"),
    (ToolAppendDocument, "routes.tool_api.edits:tool_append_document"),
    (ToolMoveDocument, "routes.tool_api.structure:tool_move_document"),
    (ToolRenameDocument, "routes.tool_api.structure:tool_rename_document"),
    (ToolImportSubtreeMd, "routes.tool_api.subtree:tool_import_subtree_md"),
    (ToolRestoreDocumentVersion, "routes.tool_api.structure:tool_restore_document_version"),
)

# MCP-only descriptions for the mutating base tools (entry.mcp_description).
# The shared spec descriptions describe the in-app Tool-API proposal/confirmation
# flow (real there — resolve_apply_mode / status:"proposed" in routes.tool_api).
# That flow does NOT exist over MCP, so the MCP surface REPLACES the description
# with clean, proposal-free wording: direct-apply, reversible in History,
# read-only key → 403. schemas asserts every mcp-served mutating entry has one.
_MCP_MUTATING_DESCRIPTIONS: dict[str, str] = {
    "edit_document": (
        "Apply pointwise str_replace edits as one atomic batch. Each old_string must "
        "be a small verbatim substring from read_document. To place an existing image "
        "in the text, write `![alt|800x600](ref:<document_id>)` using an id from "
        "`references[]` or `attach_file`'s POST response — never embed file bytes or "
        "base64 in text (files live on nodes, not in the buffer). Remote image URLs "
        "are not supported inline; attach the file and reference it by id. Read-write "
        "key: applies immediately, reversible in the Lore History panel."
    ),
    "create_document": (
        "Create a new document or reference. `parent_id` places the node: a tree "
        "child document for `node_type`=\"document\" (the default; null = "
        "{{ROOT}}), or the HOST of a `node_type`=\"reference\" leaf (visible "
        "from it and its descendants, cannot itself have children). For a leaf "
        "whose content comes from a file, use `attach_file`. To place an "
        "existing image in the text, write `![alt|800x600](ref:<document_id>)` using an "
        "id from `references[]` or `attach_file`'s POST response — never embed file "
        "bytes or base64 in text (files live on nodes, not in the buffer). Remote "
        "image URLs are not supported inline; attach the file and reference it by id."
        + html_node_sentence()
        # MCP-only: the /mcp JSON cap (1 MiB) bounds an inline page; the byte
        # channel is bounded by the page cap instead.
        + (" A page over ~900 KB: upload_artifact." if artifact_enabled() else "")
        + " Read-write key: applies immediately, reversible in the Lore History panel."
    ),
    "edit_table_cell": (
        "Edit one or more table cells as one atomic batch (edits: "
        "[{table_id, row, column, old_value, new_value}]). Address each cell by "
        "(row, column-name); old_value must be verbatim from read_document. Read-write "
        "key: applies immediately, reversible in the Lore History panel."
    ),
    "create_table": (
        "Append a NEW editable table block (header + initial rows) at the document tail, "
        "or at the end of one heading section (pass the heading text as `section`). "
        "rows[0] is the header. Returns the new table_id. Read-write key: applies "
        "immediately, reversible in the Lore History panel."
    ),
    "add_table_rows": (
        "Append N rows to the bottom of an existing table. rows is a positional matrix "
        "of cell values (rows[i] = the cells of row i); shorter rows pad empty, an "
        "over-length row is rejected. Call read_document first for the live width. "
        "Read-write key: applies immediately, reversible in the Lore History panel."
    ),
    "add_table_column": (
        "Insert one column into an existing table. header = the row-0 cell of the new "
        "column; values = the data-row cells (padded empty); at_index = insert position "
        "(default = the end). Every existing row gets a new cell. Read-write key: "
        "applies immediately, reversible in the Lore History panel."
    ),
    "append_to_document": (
        "Append markdown at the end of a document, or at the end of one heading "
        "section (pass the heading text as `section`). Prefer this over edit_document "
        "when only adding content at a tail. To place an existing image in the text, "
        "write `![alt|800x600](ref:<document_id>)` using an id from `references[]` or "
        "`attach_file`'s POST response — never embed file bytes or base64 in text "
        "(files live on nodes, not in the buffer). Remote image URLs are not "
        "supported inline; attach the file and reference it by id. Read-write key: "
        "applies immediately, reversible in the Lore History panel."
    ),
    "move_document": (
        "Move any node under a different parent — a tree document or an attached "
        "file node, same call. An attached node is visible from its host document "
        "and all of that host's descendants, so hosting it on the project's index "
        "document makes it visible project-wide. parent_id = new parent (null = "
        "{{ROOT}}); after_id = a sibling to land after under the target parent "
        "(null = top). after_id orders tree documents only; attached nodes are not "
        "tree-ordered, so passing it for one is an error. Omit `node_type` to KEEP "
        "the node's kind; pass node_type=\"reference\" to convert a document into a "
        "reference of parent_id (the host) — after_id and a root parent are "
        "rejected, and a document with children is refused; pass "
        "node_type=\"document\" to convert a reference into a tree document — a "
        "file-backed reference (audio/image bytes) is refused. NOT reversible via the "
        "Lore History panel (move is structural) — undo by moving it back. "
        "Read-write key: applies immediately."
    ),
    "rename_document": (
        "Rename any node — set a new title. A tree document or an attached file "
        "node, same call. `title` is stripped and must be non-empty. Titles are "
        "not unique and ids are permanent: a rename never changes `document_id` "
        "and never breaks `ref:<id>` / `table:<id>` anchors or mention links. "
        "NOT reversible via the Lore History panel (rename is structural, not a "
        "content edit) — undo by renaming back. Read-write key: applies "
        "immediately."
    ),
    "import_subtree_md": (
        "Import an md-folder zip (Obsidian-shaped) as a subtree under "
        "`parent_id`. Directories become documents (INDEX.md/README.md = the "
        "parent's content), `X.md` becomes a leaf titled X, `_assets/` files "
        "become references on their directory's document, GFM tables become "
        "editable table blocks, wiki/relative links re-link to the imported "
        "documents. THE ZIP NEVER RIDES AS AN ARGUMENT: call once with only "
        "`parent_id` to mint a short-lived upload URL, POST the zip to it, then "
        "re-call with the POST response's `staged_id`. Read-write key: applies "
        "immediately; undo by deleting the created subtree (the deletion itself "
        "is reversible in the Lore History panel)."
    ),
    "restore_document_version": (
        "Restore a document to a saved version from list_document_versions. First "
        "call diff_document_versions(from_checkpoint_id=<it>, to=\"current\") and "
        "tell the user what will change. Replaces the whole document for every "
        "co-editor. Read-write key: applies immediately; reversible: restore the "
        "returned `backup_checkpoint_id`."
    ),
}

_PUBLIC = frozenset({"agent", "tool_api", "mcp"})
_AGENT_HTTP = frozenset({"agent", "tool_api"})

for _spec, (_model, _handler) in zip((*READ_TOOLS, *MUTATE_TOOLS), _BASE):
    register(ToolEntry(
        spec=_spec, request_model=_model, handler_path=_handler,
        surfaces=_PUBLIC,
        mcp_description=_MCP_MUTATING_DESCRIPTIONS.get(_spec["function"]["name"]),
    ))

# ─── The `tasks` skill's pack: document properties + the task loop ────────────
# PUBLIC like the base surface — an external
# coding agent on an MCP key working the backlog is the feature's point, so
# unlike the pipelines pack these surfaces include mcp. The shipped skill
# (backend/configs/skill_tasks.md) packs them out of the in-app core; the
# skill-disabled gate is per-handler (_refuse_tasks_disabled). claim_task is
# mutating with `apply` (holdable in-app, force-applied on MCP like every
# mutating tool there).
register(ToolEntry(
    spec=FIND_DOCUMENTS_TOOL, request_model=ToolFindDocuments,
    handler_path="routes.tool_api.properties:tool_find_documents",
    surfaces=_PUBLIC,
))
register(ToolEntry(
    spec=LIST_TASKS_TOOL, request_model=ToolListTasks,
    handler_path="routes.tool_api.properties:tool_list_tasks",
    surfaces=_PUBLIC,
))
register(ToolEntry(
    spec=NEXT_TASK_TOOL, request_model=ToolNextTask,
    handler_path="routes.tool_api.properties:tool_next_task",
    surfaces=_PUBLIC,
))
register(ToolEntry(
    spec=CLAIM_TASK_TOOL, request_model=ToolClaimTask,
    handler_path="routes.tool_api.properties:tool_claim_task",
    surfaces=_PUBLIC,
    mcp_description=(
        "Claim (or renew) a task document for an agent: replaces `status:` "
        "with the schema's claimed status and upserts `assignee` + "
        "`claimed_until` in its YAML header — a 4-hour lease, renewed by "
        "calling again with the same agent_name. Outcomes: claimed / renewed "
        "/ taken_over (a lease that expired); 409 already_claimed (call "
        "next_task again for another task) / reserved / not_ready / "
        "not_a_task. "
        "Read-write key: applies immediately, reversible in the Lore History "
        "panel."
    ),
))
register(ToolEntry(
    spec=SET_TASK_STATUS_TOOL, request_model=ToolSetTaskStatus,
    handler_path="routes.tool_api.properties:tool_set_task_status",
    surfaces=_PUBLIC,
    mcp_description=(
        "Set a task document's status (hand back for review, park on a "
        "question with `note`, or close when the person asks): replaces "
        "`status:` and removes `claimed_until` in its YAML header; a return "
        "to the schema's initial, ready or ask status also removes "
        "`assignee` — the task is free for any agent — and every other "
        "transition keeps it. `note` (up to 1500 characters) is your "
        "question: the server writes it as a system note on the task with a "
        "link to the task and marks it unread for the key's owner; the answer "
        "comes in a chat, never in the note. The result carries `note: "
        "created` or `note: failed` — on failed, repeat the same call once. "
        "The same status with a note rings again; without one it is "
        "no_change. Closing a top-level task moves it under the schema's "
        "`archive` document (last). 409 already_claimed (another agent's "
        "live lease), use_claim_task, no_change, open_subtasks, "
        "archive_not_visible. Read-write key: applies immediately, "
        "reversible in the Lore History panel (the archive move is undone by "
        "moving it back)."
    ),
))

# ─── Agent-only tools (tool_api route, never advertised over MCP) ────────────────
# Posture notes (why each is NOT on the public MCP surface) live at each tool's
# spec definition site in agent_tools/specs — this table only records the facts.

# Env-gated (an external MCP client cannot reach the sandbox host / ComfyUI
# internal services; unset config = not served on the agent path either —
# a valid deploy, not an error).
register(ToolEntry(
    spec=SANDBOX_TOOL, request_model=ToolSandboxBash,
    handler_path="routes.tool_api.sandbox.bash:tool_sandbox_bash",
    surfaces=_AGENT_HTTP, env_gate="sandbox",
))
register(ToolEntry(
    spec=SANDBOX_FETCH_REFERENCE_TOOL, request_model=ToolSandboxFetchReference,
    handler_path="routes.tool_api.sandbox.bash:tool_sandbox_fetch_reference",
    surfaces=_AGENT_HTTP, env_gate="sandbox",
))
# The page-rewrite pair: fetch writes the live
# page source into the workspace; replace writes a sandbox file back as the
# page's whole body. Same env_gate/posture as the fetch beside them.
register(ToolEntry(
    spec=SANDBOX_FETCH_ARTIFACT_TOOL, request_model=ToolSandboxFetchArtifact,
    handler_path="routes.tool_api.sandbox.bash:tool_sandbox_fetch_artifact",
    surfaces=_AGENT_HTTP, env_gate="sandbox",
))
register(ToolEntry(
    spec=REPLACE_ARTIFACT_PAGE_TOOL, request_model=ToolReplaceArtifactPage,
    handler_path="routes.tool_api.sandbox.bash:tool_replace_artifact_page",
    surfaces=_AGENT_HTTP, env_gate="sandbox",
))
register(ToolEntry(
    spec=SANDBOX_FETCH_SKILL_TOOL, request_model=ToolSandboxFetchSkill,
    handler_path="routes.tool_api.sandbox.bash:tool_sandbox_fetch_skill",
    surfaces=_AGENT_HTTP, env_gate="sandbox",
))
register(ToolEntry(
    spec=SANDBOX_RUN_STATUS_TOOL, request_model=ToolSandboxRunStatus,
    handler_path="routes.tool_api.sandbox.runs:tool_sandbox_run_status",
    surfaces=_AGENT_HTTP, env_gate="sandbox",
))
register(ToolEntry(
    spec=SANDBOX_RUN_KILL_TOOL, request_model=ToolSandboxRunKill,
    handler_path="routes.tool_api.sandbox.runs:tool_sandbox_run_kill",
    surfaces=_AGENT_HTTP, env_gate="sandbox",
))
register(ToolEntry(
    spec=SANDBOX_VIEW_IMAGE_TOOL, request_model=ToolSandboxViewImage,
    handler_path="routes.tool_api.sandbox.view:tool_sandbox_view_image",
    surfaces=_AGENT_HTTP, env_gate="sandbox", image_result=True,
))
register(ToolEntry(
    spec=GENERATE_IMAGE_TOOL, request_model=ToolGenerateImage,
    handler_path="routes.tool_api.image_gen.tool:tool_generate_image",
    surfaces=_AGENT_HTTP, env_gate="comfyui",
))

# Always served on the agent path.
register(ToolEntry(
    spec=REPROCESS_REFERENCE_TOOL, request_model=ToolReprocessReference,
    handler_path="routes.tool_api.imports:tool_reprocess_reference",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=IMPORT_FILE_TOOL, request_model=ToolImportFile,
    handler_path="routes.tool_api.imports:tool_import_file",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=CONSOLIDATE_MEMORY_TOOL, request_model=ToolConsolidateMemory,
    handler_path="routes.tool_api.memory:tool_consolidate_memory",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=NEXT_REFERENCE_TOOL, request_model=ToolNextReference,
    handler_path="routes.tool_api.memory:tool_next_reference",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=GET_MEMORY_FACTS_TOOL, request_model=ToolGetMemoryFacts,
    handler_path="routes.tool_api.memory:tool_get_memory_facts",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=GET_FACT_HISTORY_TOOL, request_model=ToolGetFactHistory,
    handler_path="routes.tool_api.memory:tool_get_fact_history",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=APPLY_MEMORY_VERDICTS_TOOL, request_model=ToolApplyMemoryVerdicts,
    handler_path="routes.tool_api.memory:tool_apply_memory_verdicts",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=REOPEN_CONSOLIDATION_TOOL, request_model=ToolReopenConsolidation,
    handler_path="routes.tool_api.memory:tool_reopen_consolidation",
    surfaces=_AGENT_HTTP,
))
# save_skill (plan skill-authoring-skill): agent-only + always served (no env
# gate — no external dependency), packed into the default-preloaded `main-config`
# skill so a model that skipped the skill-authoring skill still finds it by
# name (see specs/skills.py ARCH).
register(ToolEntry(
    spec=SAVE_SKILL_TOOL, request_model=ToolSaveSkill,
    handler_path="routes.tool_api.skills:tool_save_skill",
    surfaces=_AGENT_HTTP,
))
# search_my_chats + the list/read pair + the image view: agent-only, the
# chat-recall skill's pack (see specs/chat_recall.py ARCH).
register(ToolEntry(
    spec=SEARCH_MY_CHATS_TOOL, request_model=ToolSearchMyChats,
    handler_path="routes.tool_api.chat_recall:tool_search_my_chats",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=LIST_MY_CHATS_TOOL, request_model=ToolListMyChats,
    handler_path="routes.tool_api.chat_recall:tool_list_my_chats",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=READ_MY_CHAT_TOOL, request_model=ToolReadMyChat,
    handler_path="routes.tool_api.chat_recall:tool_read_my_chat",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=VIEW_CHAT_IMAGE_TOOL, request_model=ToolViewChatImage,
    handler_path="routes.tool_api.chat_recall:tool_view_chat_image",
    surfaces=_AGENT_HTTP, image_result=True,
))
# move_chat: agent-only, the `structure` skill's pack (see the ARCH on its
# spec). NOT gated on the chat-recall switch — moving the user's own chat is
# structure, not recall; only the in-app assistant may do it (the handler's
# _require_in_app_agent), because a chat is one person's own row.
register(ToolEntry(
    spec=MOVE_CHAT_TOOL, request_model=ToolMoveChat,
    handler_path="routes.tool_api.structure:tool_move_chat",
    surfaces=_AGENT_HTTP,
))
# set_chat_persona: move_chat's twin over the persona field — same pack, same
# in-app-only posture (a chat is one person's own row).
register(ToolEntry(
    spec=SET_CHAT_PERSONA_TOOL, request_model=ToolSetChatPersona,
    handler_path="routes.tool_api.structure:tool_set_chat_persona",
    surfaces=_AGENT_HTTP,
))
# export_chat: read_my_chat's target set, written whole into the sandbox.
register(ToolEntry(
    spec=EXPORT_CHAT_TOOL, request_model=ToolExportChat,
    handler_path="routes.tool_api.chat_recall:tool_export_chat",
    surfaces=_AGENT_HTTP,
))
# The candidates list: agent-only — a person's own chats are never served over MCP.
register(ToolEntry(
    spec=LIST_MEMORY_CANDIDATES_TOOL, request_model=ToolListMemoryCandidates,
    handler_path="routes.tool_api.chat_facts:tool_list_memory_candidates",
    surfaces=_AGENT_HTTP,
))
# The fact-saving pair: agent-only, the memory skill's capture from THIS
# conversation (see specs/memory.py ARCH).
register(ToolEntry(
    spec=SAVE_CHAT_FACTS_TOOL, request_model=ToolSaveChatFacts,
    handler_path="routes.tool_api.chat_facts:tool_save_chat_facts",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=SET_FACT_ANCHOR_TOOL, request_model=ToolSetFactAnchor,
    handler_path="routes.tool_api.chat_facts:tool_set_fact_anchor",
    surfaces=_AGENT_HTTP,
))
# The reference image view: agent-only + always served (references are part of
# every project read; the image envelope is a dsh-plugin shape, not MCP).
register(ToolEntry(
    spec=VIEW_REFERENCE_IMAGE_TOOL, request_model=ToolViewReferenceImage,
    handler_path="routes.tool_api.reads:tool_view_reference_image",
    surfaces=_AGENT_HTTP, image_result=True,
))
# Personal-secrets pack: agent-only + always served.
# list_secrets is read-only; http_request is mutating WITH `apply` (holdable —
# a non-GET/HEAD call passes routes/tool_api/secrets._write_approval). Per-call:
# its chat grant exists only through the 409's grant_scope (the secret name).
register(ToolEntry(
    spec=LIST_SECRETS_TOOL, request_model=ToolListSecrets,
    handler_path="routes.tool_api.secrets:tool_list_secrets",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=HTTP_REQUEST_TOOL, request_model=ToolHttpRequest,
    handler_path="routes.tool_api.secrets:tool_http_request",
    surfaces=_AGENT_HTTP, per_call_approval=True,
))
# connect_page_data is asked on EVERY call: no grant_scope in its 409, so
# neither auto mode nor a chat grant skips the card.
register(ToolEntry(
    spec=CONNECT_PAGE_DATA_TOOL, request_model=ToolConnectPageData,
    handler_path="routes.tool_api.page_data:tool_connect_page_data",
    surfaces=_AGENT_HTTP, per_call_approval=True,
))
# The `pipelines` skill's pack: agent-only + always
# served (packed — see specs/pipelines.py ARCH for why there is no CORE
# exception; the skill-disabled gate is per-handler, not an env gate).
register(ToolEntry(
    spec=LIST_PIPELINES_TOOL, request_model=ToolListPipelines,
    handler_path="routes.tool_api.pipelines:tool_list_pipelines",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=BIND_PIPELINE_TOOL, request_model=ToolBindPipeline,
    handler_path="routes.tool_api.pipelines:tool_bind_pipeline",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=UNBIND_PIPELINE_TOOL, request_model=ToolUnbindPipeline,
    handler_path="routes.tool_api.pipelines:tool_unbind_pipeline",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=RUN_PIPELINE_TOOL, request_model=ToolRunPipeline,
    handler_path="routes.tool_api.pipelines:tool_run_pipeline",
    surfaces=_AGENT_HTTP,
))
register(ToolEntry(
    spec=PIPELINE_RUNS_TOOL, request_model=ToolPipelineRuns,
    handler_path="routes.tool_api.pipelines:tool_pipeline_runs",
    surfaces=_AGENT_HTTP,
))
