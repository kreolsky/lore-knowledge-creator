"""Gateway-only tool specs (pure data) — the MCP-only tools that have no
Tool-API route and no agent-surface presence (init, get_skill, get_file, get_artifact_source,
upload_artifact, attach_file, reprocess_file, preview_extractor). Same uniform
spec shape as the other modules; the handlers live in
mcp_gateway.gateway_tools. These describe a PART of a node: the word
"reference" never appears (is_reference is a POSITION, not a type).
"""

INIT_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "init",
        "description": (
            "Call ONCE on connect. Returns the full operating package: protocol, "
            "rules, the names of the skills to load with get_skill, and "
            "capabilities. To attach a file: call "
            "attach_file(attach_to, filename) → POST the bytes to the returned url → "
            "poll read_document on the POST response's document_id until "
            "processing_status is terminal (ready | error | null)."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

GET_SKILL_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "get_skill",
        "description": (
            "Read one skill — the working method for a kind of task in this project "
            "(`init` lists their names and descriptions). Read the matching one before "
            "the work. Not needed when your client loads skills from MCP servers "
            "itself: this returns the same text. `files` names the skill's other "
            "files; pass one as `file` to read it."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The skill's name, from `init`."},
                "file": {
                    "type": "string",
                    "description": "A path from `files`. Omit for the skill itself (SKILL.md).",
                },
            },
            "required": ["name"],
        },
    },
}

# Dev/benchmark tool — advertised/routable only under MCP_RUN_EXTRACTOR (the
# gate is applied by mcp_gateway.schemas, the MCP presentation layer).
PREVIEW_EXTRACTOR_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "preview_extractor",
        "description": (
            "Dry-run the extractor for one reference. Resolves params EXACTLY like the "
            "editor (reference → parent source → agent_configs), runs the pipeline, and "
            "returns extracted_data + rendered markdown WITHOUT creating a document. "
            "Dev/benchmark tool (~50s/call, local LLM). Pass config_doc_id to pick one of "
            "several configs; model to override for an experiment. A real run that creates "
            "a document uses POST /api/agent-config/run, NOT this tool (dry_run=false is "
            "rejected — point clients at the REST endpoint instead)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "reference_id": {
                    "type": "string",
                    "description": "The reference document id to extract from.",
                },
                "dry_run": {
                    "type": "boolean",
                    "default": True,
                    "description": "Dry-run only (default true). false is rejected — "
                                   "use POST /api/agent-config/run for a real run.",
                },
                "config_doc_id": {
                    "type": "string",
                    "description": "Optional: pick this config when several agent_configs "
                                  "rows exist for the reference's source.",
                },
                "model": {
                    "type": "string",
                    "description": "Optional model override for an experiment.",
                },
            },
            "required": ["reference_id"],
        },
    },
}

GET_FILE_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "get_file",
        "description": (
            "Get a short-lived URL to download a node's stored original file. Returns a "
            "URL, never bytes. Nodes with no file (`has_file: false` in read_document) "
            "have nothing to download."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "document_id": {
                    "type": "string",
                    "description": "The node whose stored file to download.",
                },
                "filename": {
                    "type": "string",
                    "description": (
                        "Optional save-as name for the client. Defaults to the stored "
                        "sanitized name (the true original is not reliably persisted)."
                    ),
                },
            },
            "required": ["document_id"],
        },
    },
}

# Served only when page hosting is configured (the gate is applied by
# mcp_gateway.schemas._served_mcp_names, like preview_extractor's).
GET_ARTIFACT_SOURCE_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "get_artifact_source",
        "description": (
            "Get a short-lived URL to the WHOLE source of one html page, to rework "
            "the page as a file in your own environment. Returns `url`, `sha256` "
            "and `filename`: GET the url and save the body as-is — it is exactly "
            "the source `sha256` hashes. A 409 from the url means the page changed "
            "after this call: call get_artifact_source again. A markdown document "
            "is read with read_document, not this tool."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "document_id": {
                    "type": "string",
                    "description": "The html page whose source to download.",
                },
            },
            "required": ["document_id"],
        },
    },
}

# Mutating BY EFFECT: minting the URL IS the write (the redeem has no key).
# Served only when page hosting is configured (schemas._served_mcp_names).
UPLOAD_ARTIFACT_TOOL: dict = {
    "type": "function",
    "mutating": True,
    "function": {
        "name": "upload_artifact",
        "description": (
            "Put an html page in as a FILE — returns a short-lived URL you POST "
            "the file to (`example`); the bytes never ride as an argument. Up to "
            "the page limit (`max_size_mb`). Two forms: REPLACE an existing page "
            "in place — `document_id` + `base_sha256` (the `sha256` "
            "get_artifact_source answered when you pulled it); same document, "
            "links and tree place, the old body stays in History. Loop: "
            "get_artifact_source → edit the file locally → upload_artifact → POST. "
            "CREATE a new page — `parent_id` + `title`. The POST answers "
            "`document_id`; re-POSTing the same URL writes nothing "
            "(`deduplicated: true`). 409 stale_base (here or on the POST): the "
            "page changed since you pulled it — pull again, carry your changes "
            "over, upload again; never overwrite."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "document_id": {
                    "type": "string",
                    "description": "REPLACE: the html page to overwrite in place.",
                },
                "base_sha256": {
                    "type": "string",
                    "description": "REPLACE: get_artifact_source's `sha256` for this page.",
                },
                "parent_id": {
                    "type": "string",
                    "description": "CREATE: the document the new page goes under.",
                },
                "title": {
                    "type": "string",
                    "description": "CREATE: the new page's title.",
                },
            },
            "required": [],
        },
    },
}

# Mutating BY EFFECT: minting the upload URL IS the write (the redeem route has
# no key), so the MCP mutating rate-limit tier applies — see the entry's
# `mutating` flag.
ATTACH_FILE_TOOL: dict = {
    "type": "function",
    "mutating": True,
    "function": {
        "name": "attach_file",
        "description": (
            "Attach a file to a document (`attach_to` = the host node's id). Accepted "
            "types and the size cap for each are in this tool's schema, rendered from "
            "what the server takes. Returns a short-lived upload URL; you POST the bytes "
            "to it yourself — no tool on this surface accepts file content as an "
            "argument, at any size. The POST response contains the NEW node's "
            "`document_id` (the node is created by the POST, not by this call). Text is "
            "derived from the file asynchronously (audio → transcript, .docx → "
            "markdown); poll `read_document` for `processing_status`. If the URL has "
            "expired, call this tool again for a fresh one — nothing was created. For a "
            "leaf whose text you write yourself, use `create_document` with "
            "`node_type=\"reference\"` and `parent_id` = the host instead; this tool is "
            "only for content that comes from a file."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "attach_to": {
                    "type": "string",
                    "description": "Host document id the new file node attaches to.",
                },
                "filename": {
                    "type": "string",
                    "description": (
                        "Source filename. Its extension picks the media branch and is "
                        "confirmed against the uploaded bytes — a mismatch is rejected."
                    ),
                },
                "title": {
                    "type": "string",
                    "description": "Title; defaults to the filename.",
                },
            },
            "required": ["attach_to", "filename"],
        },
    },
}

# Mutating by effect (a content wipe + queue), same as attach_file.
REPROCESS_FILE_TOOL: dict = {
    "type": "function",
    "mutating": True,
    "function": {
        "name": "reprocess_file",
        "description": (
            "Re-run the conversion of a node whose `processing_status` is `error` or "
            "`processing` and whose text is empty (`processing` covers a run whose worker "
            "died). Refused otherwise, because it wipes existing text."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "document_id": {
                    "type": "string",
                    "description": "The node whose conversion to re-run.",
                },
            },
            "required": ["document_id"],
        },
    },
}
