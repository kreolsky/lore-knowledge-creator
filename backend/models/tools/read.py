"""Tool-argument models: the read tools (documents, versions, links, properties, search, structure)."""
from __future__ import annotations

from typing import Literal

from edge_kinds import ALL_EDGE_KINDS
from pydantic import BaseModel, Field

from models.tools.common import ToolApply


class ToolReadDocument(BaseModel):
    document_id: str
    # read_table folded into read_document.
    tables: Literal["index", "inline", "none"] = "index"
    table_id: str | None = None
    # Read-path spill bound: the content slice
    # window, in Unicode code points (the unit the edit resolver uses). Validated
    # here so dsh's own loop can self-correct from a 422; the MCP path is validated
    # by the SDK against the same advertised schema BEFORE dispatch (a clean
    # self-correctable MCP error), and the executor's clamp normalizes what no
    # schema can (offset past end, limit over the hard max).
    offset: int = Field(default=0, ge=0)
    limit: int | None = Field(default=None, ge=1)
    # A checkpoint id of this document → read that historical version (GFM, read-only).
    version: str | None = None


class ToolListDocumentVersions(BaseModel):
    document_id: str
    limit: int = Field(default=20, ge=1, le=50)
    before_checkpoint_id: str | None = None


class ToolDiffDocumentVersions(BaseModel):
    document_id: str
    from_checkpoint_id: str
    # "current" = the live document; otherwise a checkpoint id of this document.
    to: str = "current"


class ToolRestoreDocumentVersion(BaseModel):
    document_id: str
    checkpoint_id: str
    apply: ToolApply = ToolApply.confirm


class ToolGetLinks(BaseModel):
    """`get_links` body — the typed-edges read, same service as /edges.

    `kinds` is a Literal-bounded list so a misspelled kind is a 422 the loop
    self-corrects from (same policy as ToolSearch.mode); absent = the ONE
    default the /edges route also uses (mention,transclusion,attachment).
    The Literal is DERIVED from edge_kinds.ALL_EDGE_KINDS — the same tuple the
    route validates against, so the tool can never reject a kind the route
    accepts or vice versa.
    """
    document_id: str
    direction: Literal["in", "out", "both"] = "both"
    kinds: list[Literal[ALL_EDGE_KINDS]] | None = None


class ToolFindDocuments(BaseModel):
    """`find_documents` body — the header-properties query (SYSTEM:
    doc-properties).

    `where` is a free dict (keys are validated against PROP_KEY_RE at the
    handler, which 422s a bad key/value shape): equality on top-level header
    keys, a list value meaning OR. Absent = every visible document with a
    parseable header.
    """
    where: dict[str, object] | None = None
    # Same narrow contract as ToolSearch.under_document_id: absent/empty =
    # whole (visible) project; unknown/cross-project root 404s, out-of-scope 403s.
    under: str | None = None
    limit: int = Field(default=50, ge=1, le=200)



class ToolSearch(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    # mode routes the layers: `semantic` (default) = union predicate + embeddings +
    # RRF; `exact` = literal-substring scan alone. It is a Literal so a misspelled value
    # is a 422 dsh's own loop can self-correct from — NOT a silent fallback to `semantic`
    # (the failure genre this field existed under: pydantic's extra=ignore dropped it
    # whole). An absent mode keeps today's semantic default. The MCP dispatch path
    # deliberately COERCES instead (see mcp_gateway.dispatch._canonical_args): a third-party model
    # that hallucinates an enum spelling cannot act on a hard error.
    mode: Literal["semantic", "exact"] = "semantic"
    # The model-facing subtree narrow. Optional str: absent/empty = whole project.
    # The executor 404s an unknown/cross-project root and 403s (naming the remedy)
    # one outside the key's subtree — errors, never empty hits. Under a narrow,
    # memory is filtered by PROVENANCE (a fact is kept iff it came from a
    # reference hosted in the subtree — see search_exec ARCH(under_document_id));
    # the advertised description states the legacy shortfall (fewer memory hits
    # under a narrow). Wrong type = 422 here (dsh's loop self-corrects); the MCP
    # path coerces missing/empty to whole project instead (see
    # mcp_gateway.dispatch._canonical_args), same split as `mode`.
    under_document_id: str | None = None
    # ARCH(corpus): one switch matching the entity model — references (raw
    # stock), documents (compiled artifact), memory (distilled knowledge).
    # Replaces the include_docs/include_refs booleans, whose all-off residue
    # was "memory only": prescribed by the old description and forbidden by it
    # in the same breath (the sources-read rule). A Literal so a misspelled
    # value is a 422 dsh's own loop can self-correct from — same policy as
    # `mode`; the MCP path REJECTS unknown values and the old names instead of
    # coercing (dispatch._search_corpus_arg). Why no coercion: a silently
    # unapplied corpus hands raw material to a caller who asked for distilled
    # facts, and looks plausible.
    corpus: Literal["all", "memory", "documents", "references"] = "all"
    k: int = Field(default=5, ge=1, le=20)



class ToolGetProjectStructure(BaseModel):
    """get_project_structure body — the project tree map.

    One rule: a ROOT call (no start_id) is orientation — depth defaults to 2,
    references are hidden, and the system + Memory subtrees appear only as door
    rows carrying counters. An explicit start_id is enumeration — whole
    subtree, references and system contents listed. Outlines are
    ENUMERATION-only: include_outline is accepted with start_id and refused on
    a root call — a root map can emit up to STRUCTURE_ROW_CAP rows and
    outlines on all of them would destroy the layering.
    """

    start_id: str | None = None
    depth: int | None = Field(default=None, ge=1, le=10)
    include_references: bool = False
    include_outline: bool = False
