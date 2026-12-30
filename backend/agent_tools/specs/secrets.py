"""Personal-secrets agent tool CONSTANTS: list_secrets, http_request,
connect_page_data.
Pure data — imports nothing (leaf), mirroring specs/skills.py.

# ARCH: the pack is agent-only (surfaces agent + tool_api, never mcp) and
# console-key-gated at the handler (`_require_console_key`, the same predicate
# as sandbox_bash): an external MCP client or a subtree-scoped key must never
# spend the user's personal keys. The value and the hidden base path never
# reach the model — the handler injects the header and the path and scrubs
# both (their encoded forms) from everything it returns (SYSTEM: user-secrets).
"""

LIST_SECRETS_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "list_secrets",
        "description": (
            "List the user's personal keys you may spend with http_request: "
            "{name, description, hosts, hidden_base_path} per row. Only "
            "`enabled` rows are listed. The VALUE and the base path are never "
            "shown to you — they are injected server-side into the request; "
            "never ask the user to paste a key into the chat. Rows are "
            "managed in the cabinet (Lore's settings), not by any tool."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
}

HTTP_REQUEST_TOOL: dict = {
    "type": "function",
    "mutating": True,
    "function": {
        "name": "http_request",
        "description": (
            "Call an external API with one of the user's personal keys "
            "(`secret`, by name from list_secrets). The key's VALUE never "
            "reaches you: the server injects it into the header the row "
            "names (usually `Authorization: Bearer …`) and scrubs it from "
            "everything you see. Some rows carry a hidden base path "
            "(`hidden_base_path: true`): write the URL as host plus the "
            "service's own path, `https://host/export/daily` — the server "
            "inserts the hidden part. Where a result shows `[secret]` in an "
            "address, call it with that part left out. The URL's host must "
            "be one of the secret's bound hosts — a key saved for "
            "`api.example.com` cannot be sent anywhere else; a bound host "
            "`*.example.com` covers its subdomains. Some rows carry the key "
            "in a URL query parameter instead — the server adds it; never "
            "put a key in the URL yourself. Use https://; plain http:// "
            "works only for services on the operator's own network (a bound "
            "`host:port` there) and is refused everywhere else. "
            "Redirects are never followed (a 3xx is returned as "
            "the result). GET and HEAD run silently; every other method "
            "asks the user on an approval card unless they waived it — auto "
            "mode, «allow in this chat» for this key, or the key's own "
            "«don't ask» setting; a write they reject comes back as rejected "
            "with their words. To upload a file from your sandbox workspace (e.g. a "
            "built EPUB) send `file` instead of `body`: it goes as a "
            "multipart/form-data part, up to 50 MB. Fields the service "
            "expects next to the file, such as a transcription `model`, go "
            "in `file.form`, not in the URL. "
            "The text body returns inline (truncated when long); "
            "`save: true` writes the response to your sandbox workspace "
            "instead and returns the path. Response download is capped at "
            "20 MB."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "secret": {
                    "type": "string",
                    "description": (
                        "The personal key's name, exactly as list_secrets "
                        "shows it."
                    ),
                },
                "url": {
                    "type": "string",
                    "description": (
                        "Full `https://` URL (`http://host:port` only for a "
                        "service on the operator's network). Its host (and "
                        "port, when not 443) must match one of this secret's "
                        "bound hosts "
                        "(a `*.domain` entry matches its subdomains). With "
                        "`hidden_base_path: true`, host plus the service's "
                        "own path — the server inserts the hidden part."
                    ),
                },
                "method": {
                    "type": "string",
                    "enum": ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"],
                    "default": "GET",
                    "description": (
                        "GET and HEAD run without an ask; every other method "
                        "may ask the user first (see the tool description)."
                    ),
                },
                "headers": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": (
                        "Extra request headers. `Host`, `Authorization`, "
                        "the secret's own header, `Accept-Encoding` and "
                        "method overrides are stripped — the server controls "
                        "those."
                    ),
                },
                "body": {
                    "type": ["string", "null"],
                    "description": (
                        "Request body as text (JSON, form, XML — up to 1 "
                        "MB). Not accepted on GET and HEAD, nor together "
                        "with `file`."
                    ),
                },
                "file": {
                    "type": ["object", "null"],
                    "description": (
                        "Upload a file from your sandbox workspace as a "
                        "multipart/form-data request (up to 50 MB). Not "
                        "accepted on GET and HEAD, nor together with `body`."
                    ),
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": (
                                "Path relative to your workspace, e.g. "
                                "`out/book.epub`."
                            ),
                        },
                        "field": {
                            "type": "string",
                            "default": "file",
                            "description": "The form field name the service expects.",
                        },
                        "filename": {
                            "type": "string",
                            "description": "Filename sent to the service; defaults to the path's last part.",
                        },
                        "form": {
                            "type": ["object", "null"],
                            "additionalProperties": {"type": "string"},
                            "description": (
                                "Text form fields sent next to the file, "
                                "e.g. `{\"model\": \"…\"}`."
                            ),
                        },
                    },
                    "required": ["path"],
                },
                "save": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "Write the response body to your sandbox workspace "
                        "(inbox/http/…) and return its path instead of the "
                        "inline text — for bodies over the inline limit or "
                        "not readable as text."
                    ),
                },
                "apply": {
                    "type": "string",
                    "enum": ["confirm", "auto"],
                    "default": "confirm",
                    "description": (
                        "The mid-turn approval axis — set by Lore from the "
                        "user's auto mode, whatever you pass."
                    ),
                },
            },
            "required": ["secret", "url"],
        },
    },
}

CONNECT_PAGE_DATA_TOOL: dict = {
    "type": "function",
    "mutating": True,
    "function": {
        "name": "connect_page_data",
        "description": (
            "Let an html page load live data from an external API with the "
            "user's personal keys. Call it once, after the page is written, "
            "with every address the page's declared queries use. The user "
            "approves one card that names the page, the addresses and the "
            "keys; from then on everyone who can open the page sees the data, "
            "by public link too, and the key itself never reaches the page. "
            "An address is the fixed start of a query url: same host, the same "
            "path or a longer one, and every query parameter written in the "
            "address stays fixed; all other parameters are free, so new charts "
            "over the same address need no new approval. The answer is "
            "`already_connected`, with no card, when the page can already load "
            "all the addresses. The page's queries only read (GET)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "document_id": {
                    "type": "string",
                    "description": "The html page's document id.",
                },
                "sources": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 10,
                    "items": {
                        "type": "object",
                        "properties": {
                            "secret": {
                                "type": "string",
                                "description": (
                                    "The personal key's name, exactly as "
                                    "list_secrets shows it."
                                ),
                            },
                            "address": {
                                "type": "string",
                                "description": (
                                    "The fixed start of the query url, without "
                                    "variables, on one of the key's bound "
                                    "hosts. Keep in it the parameter that names "
                                    "WHOSE data it is, e.g. "
                                    "`https://api.example.com/stat/v1/data?ids=123`."
                                ),
                            },
                        },
                        "required": ["secret", "address"],
                    },
                },
                "apply": {
                    "type": "string",
                    "enum": ["confirm", "auto"],
                    "default": "confirm",
                    "description": (
                        "Set by Lore; this tool always asks the user, "
                        "whatever you pass."
                    ),
                },
            },
            "required": ["document_id", "sources"],
        },
    },
}
