"""Pydantic models: memory domain (split out of the former models.py)."""
from __future__ import annotations

from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
)

from config import (
    MEMORY_VERDICTS_MAX_PER_BATCH,
)
from models.tools import ToolApply


class ToolConsolidateMemory(BaseModel):
    """`consolidate_memory` body — start (or continue) a run over a target document's
    references; the first portion is one reference."""

    target_doc_id: str


class ToolReopenConsolidation(BaseModel):
    """`reopen_consolidation` body — clear a target's consolidation stamps so its material
    can be walked again under a new accent or model.

    # ARCH: the unit is the TARGET, same as `consolidate_memory`. A reference id is
    # accepted and re-resolves to its host (the clear covers the host's whole stack) —
    # reuse `resolve_consolidation_host`. The `apply` field gates the confirm/auto path
    # (mutating — it moves the run cursor, so confirmation is the default). Agent-only:
    # never served over external MCP (never added to AGENT_TOOLS), so this model is never
    # projected into the MCP schema.
    """

    target_doc_id: str
    apply: ToolApply = ToolApply.confirm


class ToolNextReference(BaseModel):
    """`next_reference` body — stamp the completed window, serve the next portion.

    # ARCH: the completed reference IS
    # the anchor — its `parent_id` is the host, so no run state or cursor table is
    # needed. Two fields, no mutually-exclusive overload.

    `run_id` is OPTIONAL on the agent surface: the loop tools resolve the session's active
    # run when it is omitted (a hand-copied 36-char run_id cost a whole batch on one
    # transcription slip). A sessionless caller must still pass it; the route 400s loudly.

    `completed_window_index` is the window the agent just finished (read from the served
    portion's `reference.window.index`). It makes a retried call after a lost response
    idempotent — the stamp advances only when the cursor still matches, so a lost
    response can never skip a window. Optional: a caller that does not track windows
    (MCP / legacy) gets unconditional advance (the accepted window-level crash-window).
    """

    run_id: str | None = None
    completed_reference_id: str
    completed_window_index: int | None = None


class ToolGetMemoryFacts(BaseModel):
    """`get_memory_facts` body — the fact bodies for the ids being adjudicated.

    # ARCH: the run payload's `memory_index` names every fact and carries no body;
    # this is the on-demand fetch. A read tool — the adjudication step uses it
    # exactly as it uses `read_document` for a document.
    """

    fact_ids: list[str] = Field(min_length=1, max_length=100)


class ToolGetFactHistory(BaseModel):
    """`get_fact_history` body — the version history of one fact, on explicit request.

    The served payload carries only a revision marker (a count); this returns the
    retired wording + each predecessor's supersede reason + provenance. The agent
    calls it for a fact whose marker said it was revised. `fact_id` is the live fact
    the agent currently sees (a retired id is a 404 — it is a separate document).
    """

    fact_id: str


class MemoryVerdict(BaseModel):
    """One per-fact verdict.

    # WHY: `fact_id` is the ONLY way a supersede or merge names its target.
    # There is deliberately no field, and must never be a code path, that derives a
    # target from fact TEXT.  Why: naming a target by text would be ambiguous (two facts can share wording) and fragile to edits; the stable fact_id is the only identity, so merge/supersede never derive a target from text.
    # Why: a pattern matches the shape of a sentence, not its meaning, and what it
    # would decide here is which knowledge gets retired.

    # INVARIANT: `extra="forbid"` — an undeclared field is an ERROR, never dropped.
    # Why: the fact body and its marker are shipped into the agent's context, so an
    # unread field is a permanent per-fetch token cost. Forbidding it is what keeps
    # the verdict's field set equal to the set something reads.
    """

    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "new", "merge", "supersede", "skip",
    ]
    # The fact-doc a merge or supersede targets (its `documents` id). A `new`
    # verdict names no target — it creates one from `title` + `text`.
    fact_id: str | None = None
    # `merge` only: a second fact-doc folded into the target. The server picks the
    # survivor (`select_survivor`); the absorbed fact retires pointing at it.
    absorb_id: str | None = None
    # The fact's subject-led title (`Субъект: краткая суть`, D3). Required on `new`
    # and on a supersede's successor.
    title: str | None = None
    # The fact body, as PLAIN PROSE. The body IS the fact — authored, never rendered.
    text: str | None = None
    reason: str | None = None


class ToolApplyMemoryVerdicts(BaseModel):
    """`apply_memory_verdicts` body — a batch applied under the project memory lock.

    `run_id` is OPTIONAL on the agent surface: the loop tools resolve the session's active
    # run when it is omitted (a hand-copied 36-char run_id cost a whole batch on one
    # transcription slip). A sessionless caller must still pass it; the route 400s loudly.

    Deliberately NO `apply` field: this is the consolidation loop's DIRECT write path
    (see routes/tool_api/memory.py ARCH), so it never holds on a confirm card.
    """

    run_id: str | None = None
    # The reference this batch consolidated — the `reference.id` of the portion just
    # served. The server validates it and stamps it as every fact's provenance; a
    # verdict cannot write `sources` itself (see the INVARIANT in memory/apply.py).
    reference_id: str
    # WHY the tight ceiling: the emitting model runs at
    # maxTokens=8192, and a batch it cannot emit inside the output cap can never
    # succeed, however many times it is retried. The schema's stated maximum and
    # this bound derive from the SAME constant — never hand-copied.
    verdicts: list[MemoryVerdict] = Field(
        min_length=1, max_length=MEMORY_VERDICTS_MAX_PER_BATCH,
    )


class ToolListMemoryCandidates(BaseModel):
    """`list_memory_candidates` body — no parameters: deciding on rows brings the next ones up."""


class ChatMemoryVerdict(MemoryVerdict):
    """A verdict of `save_chat_facts`: it may also name the memory candidates it decides on.

    WHY a subclass: `apply_memory_verdicts` consolidates a reference and knows no candidates,
    so its `extra="forbid"` keeps refusing the field.
    """

    # Ids from `list_memory_candidates`; several = one fact that came up several times.
    candidate_ids: list[str] | None = Field(default=None, min_length=1, max_length=20)


class ToolSaveChatFacts(BaseModel):
    """`save_chat_facts` body — save facts distilled from THIS chat, or approved from the
    user's other chats by candidate id.

    # ARCH: the memory pack's moderated capture. `apply` makes the call
    # holdable: in confirm mode one batch produces ONE approval card (rejecting
    # with text is per-fact moderation — the agent re-emits the corrected
    # batch); in auto mode facts are written directly. The source is stamped
    # SERVER-side (`mem.provenance.sources` gets `{kind: "chat", id}`): the chats
    the verdict's `candidate_ids` resolve to, the calling session without them.
    A verdict never names a chat itself. No `reference_id` / run loop here:
    capture is explicit and one-shot.
    """

    verdicts: list[ChatMemoryVerdict] = Field(
        min_length=1, max_length=MEMORY_VERDICTS_MAX_PER_BATCH,
    )
    apply: ToolApply = ToolApply.confirm


class ToolSetFactAnchor(BaseModel):
    """`set_fact_anchor` body — place one fact on documents by id, or clear it.

    # ARCH: `mem.anchors` (document ids) is separate from provenance: it is
    PLACEMENT, not origin. Non-empty anchors REPLACE the provenance join for
    that fact in a subtree narrow (retrieval._allowed_fact_ids); an empty list
    clears them and the fact returns to following its source. `fact_id` comes
    from `search_materials` or a `save_chat_facts` result.
    """

    fact_id: str
    # `[]` clears the anchors. Each target must be a live non-reference
    # non-memory document of the key's project.
    document_ids: list[str] = Field(max_length=20)
    apply: ToolApply = ToolApply.confirm
