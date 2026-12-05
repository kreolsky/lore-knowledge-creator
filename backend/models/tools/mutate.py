"""Tool-argument models: the document write tools."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, model_validator

from models.tools.common import ToolApply


class ToolCreateDocument(BaseModel):
    title: str
    content: str = ""
    # WHY: parent_id is the ONLY placement name — the former `attach_to` twin is
    # DELETED, not aliased (one column, one word; a second name carried no data,
    # only the side signal "this also changes the type"). Presence is the signal:
    # omitted = 422 under an unscoped key (the handler reads model_fields_set —
    # a default None cannot tell omitted from null), explicit null = deliberate
    # project root, an id = that parent. Under a subtree-scoped key an omitted
    # parent still resolves to the scope root (scope.resolve_scoped_parent).
    parent_id: str | None = None
    # WHY: node_type is the ONLY kind name (the is_reference BOOLEAN argument is
    # gone — a positive enum, never a negation). is_reference stays on the row
    # and as an INTERNAL derived field (the create_reference primitive +
    # apply_tool_proposal re-routing use it); media_type stays server-derived,
    # so a node CLAIMING to be audio/image with no file is unexpressible.
    # "html": an interactive page leaf — served from the
    # artifact origin, refused at the handler unless ARTIFACT_ORIGIN is set.
    node_type: Literal["document", "reference", "html"] = "document"
    apply: ToolApply = ToolApply.confirm
    is_reference: bool = False
    media_type: Literal["markdown", "audio", "image", "html"] = "markdown"
    source_url: str | None = None
    # normalize_markdown opt-in. Default False
    # — agent-authored markdown must NOT be reflowed (it would rewrite text the
    # user is about to review in a proposal card). The .md normalize capability
    # moved here from the upload tool's removed `content` path. Applied at the
    # tool_create_document boundary so the proposal card shows normalized text =
    # what is saved (no proposed≠applied mismatch).
    normalize: bool = False


class ToolDocumentEdit(BaseModel):
    """One pointwise (str_replace) edit in an edit_document batch.

    # ARCH: edit_document advertises `edits[]`
    # (a list of these) on BOTH surfaces; a single edit is a list of one. The
    # legacy flat old_string/new_string stay accepted at the executor boundary as a
    # back-compat shim (coalesced to a one-element list), not advertised.
    """

    old_string: str
    new_string: str


class ToolEditDocument(BaseModel):
    """edit_document body — batch pointwise edits in ONE atomic call.

    Exactly one form is accepted:
      - `edits` (list of {old_string, new_string}) — the advertised shape; OR
      - legacy flat `old_string` + `new_string` (back-compat shim, coalesced to a
        one-element edits list by the executor — same principle as edit_table_cell's
        tolerated `col`).
    """

    document_id: str
    edits: list[ToolDocumentEdit] | None = None
    # Legacy singular form (back-compat shim — NOT advertised on either surface).
    old_string: str | None = None
    new_string: str | None = None
    apply: ToolApply = ToolApply.confirm

    @model_validator(mode="after")
    def _require_one_form(self) -> "ToolEditDocument":
        has_edits = self.edits is not None
        has_legacy = self.old_string is not None or self.new_string is not None
        if has_edits and has_legacy:
            raise ValueError(
                "Pass either `edits` (list) OR the legacy old_string/new_string, not both"
            )
        if not has_edits and not has_legacy:
            raise ValueError("edit_document requires `edits` (or old_string/new_string)")
        return self



class ToolAppendDocument(BaseModel):
    """append_to_document body — append markdown at the end of a document or of one
    heading section.

    # ARCH: append is NOT a new write path — it
    # synthesizes ONE str_replace edit (a unique tail anchor → anchor + appended
    # text) and runs it through the EXISTING edit CRDT executor. An empty document
    # has no anchor, so it takes the content-set path (route_document_content) —
    # same convergence core, no ydoc desync. `section` (a heading text) targets the
    # end of that heading's section; omitted = end of the whole document.
    """

    document_id: str
    content: str
    section: str | None = None
    apply: ToolApply = ToolApply.confirm



class ToolMoveDocument(BaseModel):
    """move_document body — reparent and/or reorder a node, and/or convert its kind.

    # ARCH: structural executor over the existing
    # reparent + fractional sort_key logic (reuses _assert_parent_valid +
    # key_between). NOT a content mutation — never touches the CRDT text, so it is
    # NOT reversible via the Lore History panel (documented in the tool description).
    # parent_id semantics (Variant A): a value = new parent; null = project root.
    # after_id: a sibling (under the resulting parent) to land after; null = top.
    #
    # node_type: OMITTED = keep the
    # node's kind (a plain move — the pre-conversion behavior for both kinds);
    # "reference" converts a document into a reference of parent_id (the host);
    # "document" converts a reference into a tree document. Conversion is the SAME
    # structural operation, not a new tool — a no-op conversion (the kind the node
    # already is) degrades to a plain move.
    """

    document_id: str
    parent_id: str | None = None
    after_id: str | None = None
    node_type: Literal["document", "reference"] | None = None
    apply: ToolApply = ToolApply.confirm


class ToolRenameDocument(BaseModel):
    """rename_document body — set a new title on any node.

    # ARCH: pure surface over documents.service.rename_document (the rename
    # core, plan rename-core-one-path) — this model adds NO rename logic. The
    # doc-vs-reference split is invisible here: the core routes the broadcast
    # off the fetched row (is_ref_row), so there is no is_reference / node_type
    # parameter. Title validation (strip + non-empty) and the same-title no-op
    # live in the core, shared with both REST PATCH surfaces.
    """

    document_id: str
    title: str
    apply: ToolApply = ToolApply.confirm
