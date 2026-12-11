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

    # ARCH: merges the former
    # upload_document + upload_reference into ONE tool discriminated by
    # `is_reference`. The shared import executor (`_import_document`) is branched
    # on is_reference at the record factory, exactly as create_document already
    # discriminates doc vs reference — so the surface is internally consistent.

    # Plain `content` (authored text) is REMOVED from this surface. Authored
    # text goes to create_document (which may propose); importing bytes applies
    # immediately. The boundary the model observes: "text I authored" →
    # create_document; "bytes I am importing" → import_file. `_import_document`'s
    # internal `content` parameter is retained — `_resolve_sandbox_path` produces
    # it for a text/.md file read from the workspace (a FILE import, not authored
    # text), so sandbox .md files still flow through the shared text gate +
    # conditional normalize_markdown.

    # Exactly one input form: `sandbox_path` (a workspace file, console-only) OR
    # `message_id` + `attachment_index` (a stored chat image, in-chat agent
    # only). The former "latest message" default of `attachment_index` is
    # REMOVED (operator ruling: old calls are not needed) — an image is
    # ADDRESSED by its message id (the prompt's `[attached images: …]` marker,
    # an `images: N` recall read, or `view_chat_image`), so an
    # `attachment_index` without `message_id` is a 422 that names the fix.
    # Binary image/audio/archive (.zip) requires node_type="reference" (a
    # binary is never a document).

    # `content_base64` LEAVES the
    # agent surface — zero calls in all of telemetry, and unreachable in practice
    # (the agent can only produce bytes via the sandbox, where sandbox_path is
    # explicitly preferred by the tool's own description). It is removed from the
    # schema, the model, and the XOR validator. `_import_document`'s INTERNAL
    # `content_base64` parameter STAYS — `_resolve_sandbox_path` produces it for
    # binary/.docx workspace files. A model cannot emit multi-MB base64 into a tool
    # call; the byte channels are sandbox_path (produced) and attachment_index
    # (persisted), neither of which the model authors.

    # Auto-only on BOTH surfaces (no ProposalKind): the bytes are user-supplied
    # data, not a text edit to confirm. Console-only props (`sandbox_path`,
    # `message_id`, `attachment_index`) are agent-only (import_file is off the
    # MCP surface).
    """

    filename: str = ""
    # node_type is the ONLY kind name (the is_reference boolean argument is
    # deleted from the tool surface — same rename as create_document, so ONE
    # word names the kind on every tool). The row column stays is_reference.
    node_type: Literal["document", "reference"] = "document"
    sandbox_path: str | None = None
    # `message_id` + `attachment_index` address ONE stored chat image: the id
    # of the message carrying it, and the image's 0-based position among that
    # message's images (the same indexing `view_chat_image` serves).
    message_id: str | None = None
    attachment_index: int | None = None
    title: str = ""
    # parent_id is BOTH placements, discriminated by node_type: the tree parent
    # for a document, the HOST for a reference. The former host `document_id`
    # argument is deleted — everywhere else that key means "the node I operate
    # on", and one relation must not have two names (the observed agent failure:
    # not finding the word it just used, it concluded the mechanics differ).
    parent_id: str | None = None

    @model_validator(mode="after")
    def _require_one_input_form(self) -> "ToolImportFile":
        # XOR: `sandbox_path` (a workspace file, console-only) OR `message_id` +
        # `attachment_index` (a stored chat image, in-chat agent only). The
        # latest-message default is gone, so `attachment_index` alone is
        # refused here with the fix named — the 422 is the safety net for any
        # old skill/prompt doc still teaching the bare index.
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
        # D4-consistency: a reference attaches to a host (parent_id). Mirrors
        # create_document's invariant (creates.py — a reference requires a
        # parent_id host); without it the surface would accept a hostless
        # reference on upload but reject the same on create_document.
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
    # rewrite. The full-rewrite ban on edit_document (markdown str_replace
    # guard) stays untouched: this tool REFUSES a markdown target, so the ban
    # is not bypassable for markdown.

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

    # ARCH: the sanctioned alternative to
    # re-deriving a reference's text from its binary in the sandbox. One argument,
    # `reference_id`, plus the shared `apply` field. Agent-only: never served over
    # external MCP (never added to AGENT_TOOLS), so this model is never projected
    # into the MCP schema.
    """

    reference_id: str
    apply: ToolApply = ToolApply.confirm


class ToolGenerateImage(BaseModel):
    """generate_image body — produce an image via ComfyUI and attach it as an
    image reference to the working document.

    # ARCH: the agent passes a SEED prompt (its
    # rendering of the user's current request); the handler runs a DEDICATED
    # refinement LLM call that expands that seed into an SD prompt. The refiner
    # sees ONLY the seed — no chat history, no prior image (INVARIANT in
    # routes/tool_api/image_gen.py + agent_tools/specs/media.py) — so cross-turn continuity
    # is the AGENT's job: it must resend a COMPLETE scene each call, never a delta
    # ("make it darker" alone strands the rest of the scene).
    # `document_id` is REQUIRED — an image is never a standalone document, and
    # the working doc is the only place a reference can attach. Agent-only: never
    # served over external MCP, so this model is never projected into the MCP
    # schema.
    """

    # ARCH: `count` is the batch size (1-4), written into the admin workflow's
    # [lore:batch] node on every call (count=1 included); count > 1 without that
    # node is refused by the launcher. N images are variations of one seed
    # (distinct noise) rendered in a single ComfyUI batch (~1× time for all N).
    # Agent-only surface: never projected into the MCP schema (never added to
    # AGENT_TOOLS).
    count: int = Field(default=1, ge=1, le=4)

    # WHY: above the 4000 the tool spec names — a model misjudges its own text
    # length, and a refusal makes a weak one resend the same prompt in a loop.
    prompt: str = Field(min_length=1, max_length=8000)
    document_id: str
    orientation: Literal["square", "portrait", "landscape"] = "square"
