"""Tool-argument models: the task loop (list_tasks, next_task, claim_task, set_task_status)."""
from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from models.tools.common import ToolApply


class ToolListTasks(BaseModel):
    """`list_tasks` body — every task list's open tasks, or only the list
    governing `under` (SYSTEM: task-convention)."""
    under: str | None = None


class ToolNextTask(BaseModel):
    """`next_task` body — the offer read of the task loop (SYSTEM:
    task-convention). Same `under` narrow contract as ToolFindDocuments.
    `agent_name` unlocks the ready tasks assigned to that name (others stay
    in `reserved`)."""
    under: str | None = None
    agent_name: str | None = None


class ToolClaimTask(BaseModel):
    """`claim_task` body — the loop's one write: the header-only claim
    splice. `agent_name` is validated against task_convention.AGENT_NAME_RE
    at the handler (422 — it is written into the header, so a newline or
    `:` would inject header keys)."""
    document_id: str
    agent_name: str
    apply: ToolApply = ToolApply.confirm


class ToolSetTaskStatus(BaseModel):
    """`set_task_status` body — the status transition (hand back, close, park
    on a question). `agent_name` is validated like ToolClaimTask's. `note` is
    the bell: the question for the person, written as a system note on the
    task once the status is applied. Its cap is the client's cap of one log
    entry, so the whole question fits; the MCP spec carries the same number
    (`maxLength`), or an over-long note would be a 500 there. Blank = absent."""
    document_id: str
    status: str
    agent_name: str
    apply: ToolApply = ToolApply.confirm
    note: str | None = Field(default=None, max_length=1500)

    @field_validator("note", mode="before")
    @classmethod
    def _blank_note_is_absent(cls, v):
        return v.strip() or None if isinstance(v, str) else v
