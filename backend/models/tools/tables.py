"""Tool-argument models: the table write tools."""
from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

from config import (
    AGENT_TABLE_MAX_CELL_CHARS,
    AGENT_TABLE_MAX_ROWS,
)
from models.tools.common import ToolApply


class ToolTableCellEdit(BaseModel):
    """One pointwise cell edit in an edit_table_cell batch.

    # ARCH: edit_table_cell advertises ``edits[]`` (a list of
    # these) on BOTH surfaces; a single cell is a list of one. ``column`` (header NAME)
    # is the advertised addressing form (required); ``col`` (numeric index) is a tolerated
    # dispatch-only fallback, NOT advertised. The legacy flat {table_id,row,col,...} stay
    # accepted at the executor boundary as a back-compat shim (coalesced to a one-element
    # edits list), not advertised.
    """

    table_id: str
    row: int = Field(ge=0)
    column: str
    # Numeric col is a dispatch-only fallback (un-advertised); kept for callers that
    # address positionally. When set it is ignored in favor of `column` (table_writes
    # resolves `column` first).
    col: int | None = Field(default=None, ge=0)
    old_value: str
    new_value: str


class ToolEditTableCell(BaseModel):
    """edit_table_cell body — batch pointwise cell edits in ONE atomic call.

    Exactly one form is accepted:
      - ``edits`` (list of {table_id,row,column,old_value,new_value}) — the advertised
        shape; OR
      - legacy flat {table_id, row, column/col, old_value, new_value} (back-compat shim,
        coalesced to a one-element edits list by the executor — same principle as
        edit_document's tolerated legacy singular form).
    """

    document_id: str
    # Cap the batch size so a runaway call can't build an unbounded CRDT model.
    edits: list[ToolTableCellEdit] | None = Field(default=None, max_length=AGENT_TABLE_MAX_ROWS)
    # Legacy singular form (back-compat shim — NOT advertised on either surface).
    table_id: str | None = None
    row: int | None = Field(default=None, ge=0)
    col: int | None = Field(default=None, ge=0)
    column: str | None = None
    old_value: str | None = None
    new_value: str | None = None
    apply: ToolApply = ToolApply.confirm

    @model_validator(mode="after")
    def _require_one_form(self) -> "ToolEditTableCell":
        has_edits = self.edits is not None
        has_legacy = self.table_id is not None
        if has_edits and has_legacy:
            raise ValueError(
                "Pass either `edits` (list) OR the legacy table_id/row/column fields, not both"
            )
        if not has_edits and not has_legacy:
            raise ValueError("edit_table_cell requires `edits` (or the legacy singular fields)")
        return self


class ToolAddTableRows(BaseModel):
    """add_table_rows body — append N rows at the bottom of an existing table.

    ``rows`` is a positional matrix of cell values (``rows[i]`` = the cells of row ``i``);
    shorter rows pad with empty cells, an over-length row is rejected (400). Always call
    read_table first to get the live width.
    """

    document_id: str
    table_id: str
    rows: list[list[str]] = Field(max_length=AGENT_TABLE_MAX_ROWS)
    apply: ToolApply = ToolApply.confirm


class ToolCreateTable(BaseModel):
    """create_table body — append a NEW editable table block (header + initial rows) and
    its ``![label](table:id)`` anchor at the document tail (or end of ``section``).

    ``rows[0]`` is the header row (matches frontend createTable + read_table). ``label``
    is the anchor text (default i18n "Table"). Returns the new ``table_id`` on apply.
    """

    document_id: str
    label: str | None = Field(default=None, max_length=200)
    rows: list[list[str]] = Field(max_length=AGENT_TABLE_MAX_ROWS)
    section: str | None = Field(default=None, max_length=200)
    apply: ToolApply = ToolApply.confirm


class ToolAddTableColumn(BaseModel):
    """add_table_column body — insert ONE column into an existing table.

    ``header`` is the new column's row-0 cell; ``values`` are the data-row cells (padded
    empty); ``at_index`` defaults to the end (``len(columns)``). Every existing row gets a
    new cell at ``at_index`` in ONE transaction.
    """

    document_id: str
    table_id: str
    header: str | None = Field(default=None, max_length=AGENT_TABLE_MAX_CELL_CHARS)
    values: list[str] | None = Field(default=None, max_length=AGENT_TABLE_MAX_ROWS)
    at_index: int | None = Field(default=None, ge=0)
    apply: ToolApply = ToolApply.confirm
