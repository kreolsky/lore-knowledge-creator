"""Project-memory agent tool CONSTANTS: the consolidation loop surface
(consolidate_memory / next_reference / apply_memory_verdicts) and the capture
from chats (list_memory_candidates / save_chat_facts / set_fact_anchor). Pure data —
imports only `config` (leaf).
"""
from copy import deepcopy

from config import MEMORY_VERDICTS_MAX_PER_BATCH

# ARCH: CONSOLIDATE_MEMORY_TOOL is agent-only — appended in
# agent_toolset(), never added to AGENT_TOOLS (which build_tool_list turns into the
# public MCP surface). Same posture as SANDBOX_* / GENERATE_IMAGE / REPROCESS.
# Why, and it is NOT the usual reason: this tool has no external dependency and does
# not mutate a document. It MINTS A CREDENTIAL — a fresh agent key sandboxed to the
# project's Memory folder, which is the run's identity and the wall its writes run
# behind. Advertising a credential-minting call to arbitrary external MCP clients is
# a different risk class from advertising a read, and the MCP surface is force-auto
# with no confirmation tier to catch it. Personas are an agent-side concept, so "callable
# under any persona" is fully satisfied here; MCP is not what that
# clause was about.
CONSOLIDATE_MEMORY_TOOL: dict = {
    "type": "function",
    # Non-mutating: this BUILDS the task payload for a consolidation run. No document
    # changes — the writes are per-fact verdicts applied through a separate surface,
    # so this must not enter the proposal/confirmation flow.
    "mutating": False,
    "function": {
        "name": "consolidate_memory",
        "description": (
            "Start (or continue) a project-memory consolidation run over a target "
            "document. Returns the FIRST portion: `reference` (the ONE attached "
            "reference text to read now — the material — and you cannot fetch "
            "anything else), `memory_index` (every fact already in the project's "
            "memory, as an index: fact_id + title — check these BEFORE creating a new "
            "fact; fetch the bodies of the ones you are about to adjudicate via "
            "get_memory_facts), `merge_candidates` (the memory facts semantically "
            "NEAREST to this reference's material, scored, each WITH its body — the "
            "ones most likely to restate the fact you are about to extract, so merge "
            "into them instead of forking a near-duplicate twin), `progress` "
            "(`done`/`total`/`remaining` over the host's references — say where in "
            "the run you are), and `run_id` (for your log only — never pass it to any "
            "tool). Callable under any persona. The run is incremental: every portion "
            "after the first comes from next_reference, which stamps the completed "
            "reference and serves the next — and a run that was interrupted simply "
            "resumes from the first unstamped reference on the next call. If "
            "`reference` is null and `complete` is false, the run is WAITING on the "
            "next reference's transcription (`waiting_status`) — stop the loop and "
            "tell the user; resume later."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "target_doc_id": {
                    "type": "string",
                    "description": (
                        "The document whose attached references to consolidate. A "
                        "REFERENCE id is also accepted and re-resolves to its host "
                        "document — the run then covers that host's whole stack "
                        "(the named reference and all its siblings), because a "
                        "reference has no children of its own. The resolved target "
                        "comes back in the result."
                    ),
                },
            },
            "required": ["target_doc_id"],
        },
    },
}

# Agent-only for the same reason as CONSOLIDATE_MEMORY_TOOL (it belongs to the same
# credential-bearing loop). Non-mutating by design: the stamp it writes is a
# server-side CURSOR on the reference (mem_consolidated_at), not content the user
# could confirm — and first-writer-wins makes it idempotent, so it needs no
# `apply` injection either.
NEXT_REFERENCE_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "next_reference",
        "description": (
            "Continue a consolidation run. Stamps the window you just finished "
            "(`completed_reference_id` + `completed_window_index`) as consumed and "
            "returns the NEXT portion in the same shape as consolidate_memory (one "
            "`reference` + `memory_index` + `progress`), or `complete: true` with the "
            "run's totals when nothing is left. Call this after applying the verdicts "
            "for the window you just read — stamping happens here, so it never precedes "
            "the apply that justifies it. The loop: read the one window, extract, "
            "adjudicate, apply, call next_reference, repeat until `complete`. A "
            "reference longer than one window is served across several portions, so the "
            "next portion often carries the SAME reference at the next `window.index` — "
            "that is continuation, not a new reference. If the result has `reference` "
            "null and `complete` false, the run is WAITING on the next reference's "
            "transcription (`waiting_status`) — stop the loop and tell the user; "
            "resume later. The active run is resolved from the session automatically "
            "— do NOT pass run_id."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "completed_reference_id": {
                    "type": "string",
                    "description": (
                        "The reference whose window you just finished consolidating "
                        "— its verdicts are applied. Everything else the next portion "
                        "needs (the host, the project) is derived from this id."
                    ),
                },
                "completed_window_index": {
                    "type": "integer",
                    "description": (
                        "The `index` of the window you just finished, read from the "
                        "portion's `reference.window.index`. Pass it on every call so a "
                        "retried call after a lost response cannot skip a window — the "
                        "stamp advances only when the cursor still matches this index."
                    ),
                },
            },
            "required": ["completed_reference_id"],
        },
    },
}

# Agent-only for the same reason as CONSOLIDATE_MEMORY_TOOL (it belongs to the same
# credential-bearing loop), and additionally because it is a DIRECT write path that
# deliberately bypasses the proposal tier — the MCP surface is force-auto, so it has
# no gate of its own to substitute.
APPLY_MEMORY_VERDICTS_TOOL: dict = {
    "type": "function",
    # Mutating: it writes fact documents. This puts it in MUTATING_TOOLS, which is
    # what gives it the injected `apply` and no proxy timeout in the dsh driver.
    # Two concurrent applies over one fact are a read-compute-write race the
    # in-process lock only covers within a replica.
    "mutating": True,
    "function": {
        "name": "apply_memory_verdicts",
            "description": (
                "Apply per-fact verdicts from a consolidation run. Each verdict is one "
                "of: `new` (a fact not yet in memory — give title + text to create the "
                "fact document), `merge` (the same knowledge as an existing fact — give "
                "fact_id; add absorb_id to fold a second stored fact into it), "
                "`supersede` (this CORRECTS an existing fact in place — give fact_id + "
                "reason + text; the old wording is kept as history, never deleted; ask "
                "the user before superseding anything), or `skip` (give reason). "
            "Name a supersede/merge target ONLY in fact_id — an id written in fact "
            "text is never read as a target. Pass reference_id = the portion you are "
            "consolidating; the server stamps it as each fact's provenance. Applied as "
            "one batch; the result reports what was written and what was skipped. The "
            "active run is resolved from the session automatically — do NOT pass "
            "run_id."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "reference_id": {
                    "type": "string",
                    "description": (
                        "The `reference.reference_id` of the portion you are consolidating "
                        "right now. The server records it as the provenance of every "
                        "fact in this batch — provenance is never written by hand."
                    ),
                },
                "verdicts": {
                    "type": "array",
                    "description": (
                        "One entry per fact. Apply in batches that FIT the model's "
                        "output limit: split a batch only if it would be too large to "
                        "emit in one call (a batch that does not fit truncates mid-JSON "
                        "and never succeeds, however many times it is retried). The unit "
                        "of work is the reference — extract everything it carries, in "
                        "as many batches as fit. Invalid verdicts are NOT fatal to the "
                        "batch: valid ones apply, invalid ones come back in `rejected` "
                        "with the correction to make — fix ONLY those and re-emit just "
                        "them."
                    ),
                    "maxItems": MEMORY_VERDICTS_MAX_PER_BATCH,
                    "items": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "enum": [
                                    "new", "merge", "supersede", "skip",
                                ],
                            },
                            "fact_id": {
                                "type": ["string", "null"],
                                "description": (
                                    "The fact-doc id a `merge` or `supersede` "
                                    "targets (from `memory_index` or the apply "
                                    "result). A `new` verdict names no target."
                                ),
                            },
                            "absorb_id": {
                                "type": ["string", "null"],
                                "description": (
                                    "`merge` only: a SECOND fact-doc to fold into "
                                    "the target — must differ from fact_id (a fact "
                                    "cannot fold into itself; to reword one fact "
                                    "use `supersede`). The server picks the "
                                    "survivor (the more-established id); the "
                                    "absorbed fact retires pointing at it. Omit to "
                                    "absorb THIS portion's material into a single "
                                    "stored fact."
                                ),
                            },
                            "title": {
                                "type": ["string", "null"],
                                "description": (
                                    "The fact's subject-led title, "
                                    "`Субъект: краткая суть` (e.g. `Аспирин: "
                                    "антиагрегант при риске нарушения функции "
                                    "плаценты`). REQUIRED on `new`; on `supersede` "
                                    "it is optional and inherits the current title "
                                    "when omitted."
                                ),
                            },
                            "text": {
                                "type": ["string", "null"],
                                "description": (
                                    "The fact body, as PLAIN PROSE — the fact "
                                    "itself (one assertion). The body IS the fact: "
                                    "it is stored verbatim, never re-rendered."
                                ),
                            },
                            "reason": {"type": ["string", "null"]},
                        },
                        "required": ["action"],
                        # WHY: the per-action field
                        # requirements live IN THE SCHEMA, not only in description
                        # prose — the schema is the one surface the model can
                        # inspect, and a schema-valid object earning a 400 makes the
                        # model guess, and guessing retries the same bytes (session
                        # mem-acc-20260802b: four byte-identical re-emissions). The
                        # branches state the SAME rules as `memory/apply.py`'s
                        # validator (its INVARIANT); test_memory_verdict_schema
                        # derives the action list from this oneOf and binds both
                        # surfaces so they cannot drift apart.
                        "oneOf": [
                            {
                                "properties": {"action": {"const": "new"}},
                                "required": ["action", "text", "title"],
                            },
                            {
                                "properties": {"action": {"const": "merge"}},
                                "required": ["action", "fact_id"],
                            },
                            {
                                "properties": {"action": {"const": "supersede"}},
                                "required": [
                                    "action", "fact_id", "reason", "text",
                                ],
                            },
                            {
                                "properties": {"action": {"const": "skip"}},
                                "required": ["action", "reason"],
                            },
                        ],
                    },
                },
            },
            "required": ["reference_id", "verdicts"],
        },
    },
}


# Agent-only for the same reason as CONSOLIDATE_MEMORY_TOOL (same credential-bearing loop).
# Mutating: it moves the run cursor — clearing the consumed-stamps so a target's material
# can be walked again. This puts it in MUTATING_TOOLS (`apply` injection) AND behind
# the apply gate (confirm ⇒ the call is held for the user's approval; repeats are bounded
# per target). Reach for it ONLY when the user asks to redo a target with a new accent or a
# different model — never as a step of the normal loop (a re-walk sees the existing facts
# as merge/supersede candidates, so it merges instead of forking twins).
REOPEN_CONSOLIDATION_TOOL: dict = {
    "type": "function",
    "mutating": True,
    "function": {
        "name": "reopen_consolidation",
        "description": (
            "Clear a target's consolidation stamps so its material can be walked again. "
            "Use ONLY when the user asks to re-consolidate a target they have already "
            "finished — to steer a second pass with a new focus (carried in the chat, "
            "not as a parameter) or under a different model. Never as a step of the "
            "normal loop. A reference id is accepted and re-resolves to its host (the "
            "clear covers the host's whole stack, like consolidate_memory). It writes "
            "NONE to both stamp fields and stops — no fact is touched, and nothing is "
            "recorded about why. The next consolidate_memory then re-serves every "
            "reference under that host, oldest-first; the existing facts appear as "
            "merge_candidates WITH their bodies, so overlapping material merges or "
            "supersedes instead of forking a duplicate twin."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "target_doc_id": {
                    "type": "string",
                    "description": (
                        "The document whose reference stack to re-open. A REFERENCE id "
                        "is also accepted and re-resolves to its host document — the "
                        "clear then covers that host's whole stack. Same resolution as "
                        "consolidate_memory."
                    ),
                },
            },
            "required": ["target_doc_id"],
        },
    },
}

# The verdict shape is DERIVED from the consolidation tool's parameter (the
# one source of the verdict schema) — only the description and `candidate_ids`
# are capture-specific. WHY deepcopy: the added field must not reach the
# consolidation tool, whose model forbids it.
_CHAT_VERDICTS_PARAM = dict(
    deepcopy(APPLY_MEMORY_VERDICTS_TOOL["function"]["parameters"]["properties"]["verdicts"]),
    description=(
        "One verdict per fact you are saving or declining. Invalid "
        "verdicts are NOT fatal to the batch: valid ones apply, invalid ones "
        "come back in `rejected` with the correction to make — fix ONLY those "
        "and re-emit just them."
    ),
)

_CHAT_VERDICTS_PARAM["items"]["properties"]["candidate_ids"] = {
    "type": ["array", "null"],
    "items": {"type": "string"},
    "minItems": 1,
    "maxItems": 20,
    "description": (
        "The rows of `list_memory_candidates` this verdict decides on: their "
        "`candidate_id`s, only of rows whose text the user was shown. Several ids = "
        "ONE fact that came up several times. The server records the chats they came "
        "from as the fact's sources and stops listing them: `skip` = declined, any "
        "other action = accepted. One id goes into one verdict. Omit for a fact of "
        "THIS conversation."
    ),
}

# WHY agent-only and never MCP: it reads the person's own chats, as the chat-recall pack does.
LIST_MEMORY_CANDIDATES_TOOL: dict = {
    "type": "function",
    "mutating": False,
    "function": {
        "name": "list_memory_candidates",
        "description": (
            "List the facts the user's OTHER chats of this project established and "
            "shared memory may not hold yet, for the user to go through and decide "
            "on («разбери, что стоит запомнить из чатов»). Only chats of personas "
            "with conversation memory on; nothing is saved by this call. Up to 20 "
            "rows, those that came up in the most chats first, then the newest. A "
            "row: `text` (the fact, worded by a background model), `date`, "
            "`chat_id` + `chat_title`, `message_id`, and `user_message` — the "
            "user's message that opened the exchange the fact was noted in, "
            "without quoted lines, cut at 500 characters. The fact may come from "
            "the ASSISTANT's answer to that message, so when `user_message` does "
            "not state the fact (a bare «да», an empty or a cut one) open the "
            "exchange before presenting it: load the `chat-recall` skill, then "
            "`search_my_chats` with this `message_id`. `chats` — in how many "
            "conversations the fact or a close one came up, not how many times "
            "the user said it. `similar` — other candidates close in meaning, at "
            "most the 19 closest: the same fact again, a newer value that "
            "replaces it, or a different fact; the server does not know which. "
            "`near_fact` — the nearest fact already in memory (`fact_id`, "
            "`title`, `score`), often unrelated: read it with `get_memory_facts` "
            "when the titles suggest the same subject, ignore it otherwise. "
            "`total` counts all candidates; `not_compared` of them are older and "
            "were left out of the comparison. `similarity: \"unavailable\"` means "
            "repeats could not be looked for — say so, it does not mean there are "
            "none. `total: 0` means no such chat has undecided facts: they are "
            "noted in the background a few minutes after a chat pauses. For facts "
            "of THIS conversation use `save_chat_facts` directly. Decide on rows with "
            "`save_chat_facts`, passing their `candidate_ids`: a decided row is not "
            "listed again, and the next ones come up."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

# ARCH: the two WRITE tools of the `memory` skill's pack for facts of chats
# (mutating, both holdable through the `apply` field — one approval card per
# call). Listed under `tools:` in backend/configs/skill_memory.md: the driver
# prunes pack tools from the core surface until the skill loads. The server-side
# gate is the `memory` off-switch (routes/tool_api/_common.py
# _refuse_memory_disabled), the same one every consolidation write passes —
# disabling `chat-recall` does not stop saving from THIS chat; it does stop a save
# by `candidate_ids`, which reads the user's other chats.
SAVE_CHAT_FACTS_TOOL: dict = {
    "type": "function",
    "mutating": True,
    "function": {
        "name": "save_chat_facts",
        "description": (
            "Save facts to project memory: distilled from THIS conversation — "
            "the moderated capture the user asks for with «запомни это» / "
            "\"remember this\" — or approved by the user from "
            "`list_memory_candidates` (`candidate_ids` on the verdict). One verdict per fact, exactly as "
            "`apply_memory_verdicts` takes them: `new` (title + text) creates "
            "a fact, `merge` folds into a stored fact (`fact_id`, optional "
            "`absorb_id`), `supersede` corrects one in place, `skip` declines "
            "with a `reason`. There is no `reference_id` and no run loop — "
            "capture is one shot, and the server stamps the source (never a "
            "field you send): the chats its `candidate_ids` came from, THIS "
            "chat without them. An id that is unknown, already decided or "
            "whose chat changed refuses the whole call — list again. In confirm mode one "
            "batch produces ONE approval card: a rejection with text is "
            "per-fact moderation — drop or fix the named verdicts and re-emit "
            "the corrected batch ONLY. The result names every fact written "
            "(`created` / `touched`) — take ids from there for "
            "`set_fact_anchor`. Saved facts are found project-wide by "
            "`search_materials`, and under a document narrow they follow their "
            "source chat's parent document until anchored otherwise. "
            "`decisions_error` = the facts ARE saved, only the decisions on "
            "the candidates were not recorded."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "verdicts": _CHAT_VERDICTS_PARAM,
                "apply": {
                    "type": "string",
                    "enum": ["confirm", "auto"],
                    "description": "confirm (default) shows one approval card "
                                   "for the whole batch; auto writes directly.",
                },
            },
            "required": ["verdicts"],
        },
    },
}

SET_FACT_ANCHOR_TOOL: dict = {
    "type": "function",
    "mutating": True,
    "function": {
        "name": "set_fact_anchor",
        "description": (
            "Place one stored memory fact on specific documents — after this, "
            "a `search_materials` narrow over an anchor document finds the "
            "fact there, even though the fact came from a chat or a reference "
            "elsewhere (and moving that chat no longer moves the fact). "
            "`document_ids: []` CLEARS the anchors: the fact returns to "
            "following its source. Anchors are placement, not origin — the "
            "fact keeps its provenance and its place in the Memory folder. "
            "`fact_id` comes from `search_materials` or a `save_chat_facts` "
            "result. Each target must be a live document of this project — "
            "not a reference, not another fact. In confirm mode the call "
            "shows one approval card. The result returns the fact's anchors "
            "after the write; `get_memory_facts` serves them per fact."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "fact_id": {
                    "type": "string",
                    "description": "The stored fact to anchor (a documents id "
                                   "with `is_memory`).",
                },
                "document_ids": {
                    "type": "array",
                    "description": "The anchor documents. Non-empty replaces "
                                   "the current anchors; [] clears them.",
                    "items": {"type": "string"},
                },
                "apply": {
                    "type": "string",
                    "enum": ["confirm", "auto"],
                    "description": "confirm (default) shows one approval card; "
                                   "auto writes directly.",
                },
            },
            "required": ["fact_id", "document_ids"],
        },
    },
}
