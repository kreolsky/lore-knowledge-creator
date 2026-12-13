"""Tool-argument models: references, file/subtree import and export, artifact pages, image generation."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from models.tools.common import ToolApply


class ToolViewReferenceImage(BaseModel):
    """`view_reference_image` body — an image reference of the key's project."""

    document_id: str = Field(min_length=1)



class ToolImportFile(BaseModel):
    """import_file body — import a FILE as a new document or reference.

    # ARCH: ONE tool for documents and references, discriminated by
    # `node_type`. Boundary: "text I authored" → create_document; "bytes I am
    # importing" → import_file. `_import_document`'s internal `content` /
    # `content_base64` parameters serve sandbox files (`_resolve_sandbox_path`),
    # never the model — a model cannot emit multi-MB base64 into a tool call.

    # Exactly one input form: `sandbox_path` (a workspace file, console-only) OR
    # `message_id` + `attachment_index` (a stored chat image, in-chat agent
    # only). An image is ADDRESSED by its message id (the prompt's
    # `[attached images: …]` marker, an `images: N` recall read, or
    # `view_chat_image`). Binary image/audio/archive requires
    # node_type="reference" (a binary is never a document).

    # Auto-only (no ProposalKind): the bytes are user-supplied data, not a text
    # edit to confirm. Off the MCP surface.
    """

    filename: str = ""
    # node_type is the tool-surface kind name; the row column is is_reference.
    node_type: Literal["document", "reference"] = "document"
    sandbox_path: str | None = None
    # `message_id` + `attachment_index` address ONE stored chat image: the id
    # of the message carrying it, and the image's 0-based position among that
    # message's images (the same indexing `view_chat_image` serves).
    message_id: str | None = None
    attachment_index: int | None = None
    title: str = ""
    # parent_id is BOTH placements, discriminated by node_type: the tree parent
    # for a document, the HOST for a reference. One relation, one name.
    parent_id: str | None = None

    @model_validator(mode="after")
    def _require_one_input_form(self) -> "ToolImportFile":
        # XOR: `sandbox_path` OR `message_id` + `attachment_index`; a bare
        # `attachment_index` is refused with the fix named.
        has_path = self.sandbox_path is not None
        has_msg = self.message_id is not None
        has_idx = self.attachment_index is not None
        if has_path == (has_msg or has_idx):
            raise ValueError(
                "Provide exactly one of `sandbox_path` (a workspace file, "
                "console-only) or `message_id` + `attachment_index` (a chat "
                "image, in-chat agent only)"
            )
        if not has_path and has_msg != has_idx:
            raise ValueError(
                "`attachment_index` requires `message_id` (from the prompt's "
                "`[attached images: …]` marker, an `images: N` recall read, or "
                "`view_chat_image`) — the latest-message default is gone"
            )
        # A reference attaches to a host (parent_id), as on create_document.
        if self.node_type == "reference" and not self.parent_id:
            raise ValueError(
                "node_type=\"reference\" requires parent_id (the host document)"
            )
        return self


class ToolExportSubtreeMd(BaseModel):
    """export_subtree_md body — subtree → staged Markdown zip + signed URL.

    Non-mutating by declaration: the call changes no Lore state (the staged
    zip is ephemeral storage swept by TTL), so a read-only key may call it.
    """

    document_id: str


class ToolImportSubtreeMd(BaseModel):
    """import_subtree_md body — an md-folder zip → a Lore subtree under a parent.

    Auto-only (the import_file posture: the bytes are user-supplied data, not
    a text edit to confirm — no `apply` field, never held). At most ONE zip
    source: `staged_id` (the mcp-upload staging flow) or `sandbox_path` (a
    workspace file, console-only). NEITHER means MINT — the call returns a
    short-lived upload URL to POST the zip to, then re-call with the POST's
    `staged_id`.
    """

    parent_id: str | None = None
    staged_id: str | None = None
    sandbox_path: str | None = None

    @model_validator(mode="after")
    def _at_most_one_source(self) -> "ToolImportSubtreeMd":
        if self.staged_id is not None and self.sandbox_path is not None:
            raise ValueError(
                "Provide at most one of `staged_id` or `sandbox_path`"
            )
        return self



class ToolReplaceArtifactPage(BaseModel):
    """replace_artifact_page body — replace an html page's WHOLE body with a
    sandbox-built file, keeping the document's identity (id, links, History,
    tree place).

    # ARCH: the in-place alternative to creating a duplicate page for a large
    # rewrite. This tool REFUSES a markdown target, so edit_document's
    # full-rewrite ban is not bypassable for markdown.

    # INVARIANT(security): `apply` is resolved like edit_document's — confirm → 409 ask.
    # Why: a whole-body rewrite must not bypass the approval `edit_document`
    # gets on the same page; the driver holds a call ONLY on that 409, and
    # `apply` also makes the tool holdable (holdable_names reads it).
    """

    document_id: str
    sandbox_path: str
    apply: ToolApply = ToolApply.confirm


class ToolReprocessReference(BaseModel):
    """reprocess_reference body — re-run the import pipeline on a reference.

    # ARCH: the sanctioned alternative to re-deriving a reference's text from its
    # binary in the sandbox. Agent-only: never projected into the MCP schema.
    """

    reference_id: str
    apply: ToolApply = ToolApply.confirm


class ToolGenerateImage(BaseModel):
    """generate_image body — produce an image via ComfyUI and attach it as an
    image reference to the working document.

    # ARCH: the agent passes a SEED prompt (its rendering of the user's current
    # request); the handler runs a DEDICATED refinement LLM call that expands it
    # into an SD prompt. The refiner sees ONLY the seed (INVARIANT in
    # routes/tool_api/image_gen.py), so cross-turn continuity is the AGENT's job:
    # it resends a COMPLETE scene each call, never a delta.
    # `document_id` is REQUIRED — an image is never a standalone document.
    # Agent-only: never projected into the MCP schema.
    """

    # ARCH: `count` is the batch size (1-4), written into the admin workflow's
    # [lore:batch] node on every call (count=1 included); count > 1 without that
    # node is refused by the launcher. N images are variations of one seed
    # (distinct noise) rendered in a single ComfyUI batch.
    count: int = Field(default=1, ge=1, le=4)

    # WHY: above the 4000 the tool spec names — a model misjudges its own text
    # length, and a refusal makes a weak one resend the same prompt in a loop.
    prompt: str = Field(min_length=1, max_length=8000)
    document_id: str
    orientation: Literal["square", "portrait", "landscape"] = "square"
