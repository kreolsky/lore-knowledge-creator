"""chat-recall agent tool CONSTANTS: the chat-recall skill's pack (reads, plus the one-topic close).
Pure data — no imports, no cycle.
"""

# ARCH: agent-only (agent + tool_api, never MCP). Why: the corpus is ONE PERSON's own
# chats, and an MCP key has no person whose chats these are — the caller's identity is
# the key's owning user, which is meaningful only for the in-app agent. Runtime half:
# the handlers refuse any key that is not internal=True — user-minted agent keys
# (external automation) get a 403; only the in-app assistant's standing keys and its
# internal run keys may touch the corpus (routes/tool_api/_common.py _require_in_app_agent).
SEARCH_MY_CHATS_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "search_my_chats",
        "description": (
            "Recall what was said in the user's OTHER chats of this project — their own "
            "AI chats only, never another person's, never notes, never this "
            "conversation (its branches and continuations included). Two modes, one "
            "per call. `query`: semantic search; each hit carries `chat_title`, "
            "`created_at`, `role`, a `snippet`, `chat_id`, `thread_id`, `document_id` "
            "(the chat's document, null for a project-level chat), `message_id`, "
            "`sibling`, and for an assistant hit the `question` that prompted it. "
            "`scope` picks where to look: `project` (default) searches every chat, "
            "ranked by relevance alone, chats on this chat's document and its "
            "subtree marked `sibling: true`; `siblings` searches only chats on this chat's document and its "
            "subtree (refused when this chat has no document); `subtree` searches "
            "only chats on `under_document_id` and its subtree. `message_id` (from a "
            "hit): read the turns around it — the hit's turn plus one turn above and "
            "below; `earlier` / `later` are message ids to call again with to move "
            "through the chat, and `next_offset` (present only while the hit message "
            "continues) pages a long message: call again with the same `message_id` "
            "and `offset` = `next_offset`. A window-read message that carries "
            "attached images is marked `images: N` — see one with `view_chat_image`. "
            "A result carrying `indexed: \"N of M\"` "
            "covers only N of the M messages in the searched scope — the rest are not "
            "searchable yet, so a miss is not proof it was never said. A chat hit is "
            "what was SAID then, not an established project fact — for established "
            "knowledge use `search_materials`."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "What to recall, in the words it was likely said.",
                },
                "message_id": {
                    "type": "string",
                    "description": "A hit's `message_id` (or an `earlier` / `later` "
                                   "id) to read the turns around it.",
                },
                "scope": {
                    "type": "string",
                    "enum": ["project", "siblings", "subtree"],
                    "description": "With `query`: `project` (default), `siblings` "
                                   "or `subtree` (needs `under_document_id`).",
                },
                "under_document_id": {
                    "type": "string",
                    "description": "With scope=`subtree`: the document whose subtree "
                                   "to search.",
                },
                "offset": {
                    "type": "integer",
                    "description": "With `message_id`: the `next_offset` of the "
                                   "previous read of that message.",
                },
            },
        },
    },
}

LIST_MY_CHATS_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "list_my_chats",
        "description": (
            "List the user's other chats of this project — their own AI chats only, "
            "never another person's, never notes, never this conversation (its "
            "branches and continuations included), never a hidden (`unindexed`) chat. "
            "One row per chat, newest activity first; a branch is its own row (its "
            "own transcript) sharing its root's `thread_id`. Each row carries "
            "`chat_id`, `thread_id`, `title`, `document_id` (null for a project-level "
            "chat), `document_title`, `created_at`, `last_message_at`, "
            "`message_count` (live messages; a chat with none stays listed at 0). "
            "`with_topics: true` adds each chat's table of contents: `topics` "
            "(`[{title, synopsis, kind, outcome, marks, facts, turn, message_id}]` in chat "
            "order, or null while the chat has none; `kind`, `outcome`, `marks` and "
            "`facts` are left out where not noted; a mark's `quote` is the user's own words "
            "behind that `attitude` to `about`, or the mood of the talk when `about` "
            "is empty; a fact (`{text, turn, message_id}`) is the labeller's note of "
            "what was established in the topic, at the exchange it came from — a "
            "paraphrase, so open its `message_id` before relying on it), and — while "
            "its later turns are not covered yet — "
            "`unlabelled_from_turn` and `unlabelled_turns`. Use it for an overview "
            "of what the chats were about. "
            "`title_contains` narrows by a case-insensitive title substring; "
            "`under_document_id` narrows to that document's subtree. A page holds "
            "up to `limit` rows and at most ~30000 characters, so long tables of "
            "contents can make it shorter. `total` is the match count; "
            "`next_offset` is present while more rows remain — call again with it "
            "as `offset`. Pick a chat here, then read it with `read_my_chat`: "
            "a topic's `turn` is the `from_turn` that jumps to it."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title_contains": {
                    "type": "string",
                    "description": "Keep only chats whose title contains this "
                                   "(case-insensitive).",
                },
                "under_document_id": {
                    "type": "string",
                    "description": "Keep only chats on this document's subtree.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Rows per page, 1-100. Omit it unless the "
                                   "user asked for a number of chats: the "
                                   "server picks the page size (with "
                                   "`with_topics` it is the admin's setting).",
                },
                "with_topics": {
                    "type": "boolean",
                    "description": "Attach each chat's table of contents "
                                   "(default false).",
                },
                "offset": {
                    "type": "integer",
                    "description": "Paging position: the previous response's "
                                   "`next_offset`.",
                },
            },
        },
    },
}

READ_MY_CHAT_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "read_my_chat",
        "description": (
            "Read one of the user's other chats of this project whole, from its first "
            "turn — their own chat only, never another person's, never notes, never "
            "this conversation. Omit `chat_id` to read THIS conversation instead "
            "(the current session) — the fallback for images whose "
            "`[attached images: …]` marker you no longer see: chats started before "
            "the marker, compacted history. `chat_id` comes from `list_my_chats` or "
            "a `search_my_chats` hit. Serves `turns` (each a list of `{message_id, "
            "role, created_at, content}` in order) from `from_turn` while they fit a "
            "page of ~30000 characters — whole turns, the first turn always served. "
            "A message with attached images carries `images: N` — see one with "
            "`view_chat_image` (that message's `message_id`, the image's 0-based "
            "`index`), and save one as a reference with `import_file` (the same "
            "`message_id`, `index` as `attachment_index`). "
            "`next_turn` (present while turns remain) is the next call's `from_turn`; "
            "following it to the end loses and repeats nothing. A `from_turn` past "
            "the end returns an empty page. A message cut by the page budget is "
            "marked `truncated` with `next_offset` (the number of its characters "
            "served); a message longer than the page is never served whole. "
            "Finish a cut message with `search_my_chats` (same `message_id`, "
            "`offset` = `next_offset`) and never count characters yourself. "
            "`total_turns` counts turns after deleted messages are dropped. "
            "The first page (`from_turn` 0) also carries the chat's table of "
            "contents: `topics` (`[{title, synopsis, kind, outcome, marks, facts, turn, "
            "message_id}]` in chat order, or null while the chat has none; `kind`, "
            "`outcome`, `marks` and `facts` are left out where not noted; a mark's `quote` is "
            "the user's own words behind that `attitude` to `about`, or the mood of "
            "the talk when `about` is empty; a fact (`{text, turn, message_id}`) is "
            "the labeller's note of what was established in the topic, at the "
            "exchange it came from) and — while later turns are "
            "not covered yet — `unlabelled_from_turn` and `unlabelled_turns`. "
            "`topics_only: true` serves just that and `total_turns`, no turns: "
            "read the map first, then jump with `from_turn` = a topic's `turn`, "
            "and read the uncovered tail from `unlabelled_from_turn`. A topic is "
            "a summary, not the text — quote only from served turns and from a mark's "
            "`quote`, as said then; a fact is the labeller's paraphrase — open its "
            "`message_id` before relying on it."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "chat_id": {
                    "type": "string",
                    "description": "The chat to read, from `list_my_chats` or a "
                                   "hit. Omit to read THIS conversation (the "
                                   "current session).",
                },
                "from_turn": {
                    "type": "integer",
                    "description": "First turn to serve (default 0, the chat's "
                                   "start); the previous response's `next_turn`, "
                                   "a topic's `turn` or `unlabelled_from_turn`.",
                },
                "topics_only": {
                    "type": "boolean",
                    "description": "Serve only the table of contents and "
                                   "`total_turns`, no turns (default false).",
                },
            },
        },
    },
}

VIEW_CHAT_IMAGE_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "view_chat_image",
        "description": (
            "See one image the user attached to a message of their other chats — "
            "their own chat only, never another person's, never this conversation. "
            "A message served by `read_my_chat` or a window read of "
            "`search_my_chats` carries `images: N` when it has N attached images; "
            "call this with that message's `message_id` and the image's 0-based "
            "`index`. Call it whenever the user asks what an image shows, to "
            "show it, or to save it — even when the chat's text already "
            "describes it. The image is delivered to you AND shown to the user "
            "in this call's plate: this is how to show the user an image from "
            "another chat — your reply then names the image in words, with no "
            "image markup. "
            "Save the image you viewed as a reference with `import_file` — the "
            "same `message_id`, `index` as `attachment_index`. The image STAYS "
            "in this conversation — it is never re-sent elsewhere or quoted as "
            "text. Serves the "
            "attachment formats chats accept (PNG/JPEG/WebP/GIF); a linked (HTTPS) "
            "image answers `unavailable` — it is not stored in Lore and is never "
            "fetched. An image the caller cannot see is a uniform 404."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "message_id": {
                    "type": "string",
                    "description": "The message carrying the `images: N` marker.",
                },
                "index": {
                    "type": "integer",
                    "description": "The image's 0-based position among the "
                                   "message's N images.",
                },
            },
            "required": ["message_id", "index"],
        },
    },
}

# WHY: in the chat-recall pack beside read_my_chat — the same target set, served
# whole into a file instead of in pages into the context window.
EXPORT_CHAT_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "export_chat",
        "description": (
            "Save one of the user's own chats of this project, whole, as a JSON file "
            "in the sandbox workspace — to process it there with code (sandbox_bash). "
            "Their own chat only, never another person's, never notes. Omit "
            "`chat_id` to export THIS conversation; otherwise take it from "
            "`list_my_chats` or a `search_my_chats` hit. Returns `path` (the file, "
            "overwritten on a repeat export), `total_turns` and `bytes`. The file "
            "is `{chat_id, chat_title, document_id, exported_at, turns}`, each turn "
            "a list of `{message_id, role, created_at, content}` in order, nothing "
            "truncated; a message with attached images carries `images: N` (the "
            "images themselves are not in the file — see one with `view_chat_image`)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "chat_id": {
                    "type": "string",
                    "description": "The chat to export; omit to export THIS chat.",
                },
            },
        },
    },
}

# WHY mutating without `apply`: open and close change stored state by the user's own
# words, which ARE the confirmation — so they are never held by the mid-turn gate
# (holdable_names: no `apply` field) and raise no confirmation_required.
CLOSE_TOPIC_TOOL: dict = {
    "type": "function",
    "mutating": True,
    "function": {
        "name": "close_topic",
        "description": (
            "Close one open topic of the user's chats — from `# Left open` or from "
            "`list_open_topics` — when the user says plainly that it is settled (`done`) "
            "or no longer relevant (`rejected`). Address it by `chat_id` and `message_id` "
            "(the topic's first message, as the line or row shows it); add `title` only "
            "when a refusal says several topics start at that message. Only on the user's "
            "explicit words in this conversation: when you merely suspect a topic is "
            "settled, ask them. Returns `{closed: true, title}`; a topic already closed is "
            "answered the same way without a change. A chat that is not one of the user's "
            "visible chats is refused — read the refusal's detail. This conversation's "
            "`# Left open` block is built once: the closed topic stays listed there and "
            "is gone from the next conversation's."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "chat_id": {"type": "string", "description": "The topic's chat."},
                "message_id": {"type": "string", "description": "The topic's first message."},
                "title": {"type": "string",
                          "description": "The topic's title — only to tell apart topics "
                                         "that start at the same message."},
                "outcome": {
                    "type": "string",
                    "enum": ["done", "rejected"],
                    "description": "`done`: the user said the topic is settled; "
                                   "`rejected`: the user said it is no longer relevant.",
                },
            },
            "required": ["chat_id", "message_id", "outcome"],
        },
    },
}

OPEN_TOPIC_TOOL: dict = {
    "type": "function",
    "mutating": True,
    "function": {
        "name": "open_topic",
        "description": (
            "Mark a topic of THIS conversation as left open, when the user says in their "
            "own words that they will come back to it (`open`) or puts it off (`postponed`): "
            "«вернёмся к этому», «потом доделаем», «давай позже», «оставь открытым». "
            "`message_id` is the user's message that said so (from this conversation), "
            "`quote` their words copied exactly from that message (up to 10 words), `title` "
            "a short name of the topic. A conversation that merely ended without a result "
            "is not open — do not call this on your own guess. From the next conversation "
            "on the topic appears in `# Left open` until the user closes it. Returns "
            "`{opened: true, title, chat_id, message_id}`; a quote that does not stand in "
            "that message is refused."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "message_id": {"type": "string",
                               "description": "The user's message in this conversation "
                                              "that left the topic open."},
                "title": {"type": "string", "description": "A short name of the topic."},
                "quote": {"type": "string",
                          "description": "The user's words from that message, copied exactly."},
                "outcome": {"type": "string", "enum": ["open", "postponed"],
                            "description": "`open` (default): to come back to; "
                                           "`postponed`: put off."},
            },
            "required": ["message_id", "title", "quote"],
        },
    },
}

LIST_OPEN_TOPICS_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "list_open_topics",
        "description": (
            "List the user's open topics — what they left open in earlier chats with you. "
            "By default exactly the `# Left open` list this conversation received (what "
            "the user sees in the chat's memory row), as each topic stands now: a topic "
            "closed since is left out. `all: true` lists every open topic of the user's "
            "chats with you, with no limit and no age window — use it only when the user "
            "asks for all of them. Rows `{chat_id, message_id, title, date, outcome, "
            "quote}`: `quote` is the user's words that left it open; close one with "
            "`close_topic` (same `chat_id`, `message_id`)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "all": {"type": "boolean",
                        "description": "Every open topic, no limit and no window "
                                       "(default false: the `# Left open` list)."},
            },
        },
    },
}
