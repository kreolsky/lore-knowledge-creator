"""Tool-argument models: the sandbox, secrets and workspace-file tools."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

from models.tools.common import RunId, SkillName, ToolApply


class ToolSandboxBash(BaseModel):
    """Args for `sandbox_bash`.

    # INVARIANT(security): there is deliberately NO workspace/user/path field. Why:
    # the workspace is derived from the agent key's owning user (see
    # routes/tool_api/sandbox.workspace_for) — a path argument would let one user's
    # agent drive another user's workspace. Pydantic ignores unknown keys by default,
    # so a hallucinated `workspace` arg is dropped here rather than honored.
    """

    command: str = Field(min_length=1, max_length=10_000)
    timeout: float | None = Field(default=None, gt=0)
    # `detach: true` starts the command in the background and returns
    # {status:"running", run_id} at once; the run is collected later via
    # `sandbox_run_status`. The run's wall-clock ceiling is the detached ceiling
    # (config), NOT the caller's `timeout` — a detached run is for work that
    # outlives the turn by design.
    detach: bool = False
    # Hands this ONE run the external agent's model credential, over the SSH channel
    # as LORE_EXTERNAL_AGENT_KEY. A boolean, never the value: the agent asks for the
    # credential and never learns, quotes or transports it.
    with_external_agent_key: bool = False


class ToolListSecrets(BaseModel):
    """`list_secrets` body — no arguments: the rows are the caller's own
    (the agent key resolves to its owning user), so nothing to address."""


class ToolHttpFile(BaseModel):
    """A sandbox-workspace file sent as one multipart part."""

    path: str = Field(min_length=1, max_length=1024)
    field: str = Field(default="file", min_length=1, max_length=128)
    filename: str | None = Field(default=None, min_length=1, max_length=255)
    # Text fields sent beside the file in the same multipart body.
    form: dict[
        Annotated[str, Field(min_length=1, max_length=128)],
        Annotated[str, Field(max_length=10_000)],
    ] | None = Field(default=None, max_length=32)


class ToolHttpRequest(BaseModel):
    """`http_request` body — one call to a secret's bound host.

    # INVARIANT(security): `secret` is a NAME, never a value. Why: the value
    # lives only in the Fernet ciphertext and the handler's injected header;
    # an argument carrying it would put the key straight into the model
    # context (SYSTEM: user-secrets). Pydantic drops unknown keys, so a
    # hallucinated `value`/`api_key` arg is ignored, not honored.

    `apply` is the chat's auto mode, injected by the driver over the model's
    arg; the handler honors `auto` only on a driver-attested request (see
    INVARIANT(security) in routes/tool_api/secrets._write_approval).
    """

    secret: str = Field(min_length=1, max_length=64)
    url: str = Field(min_length=8, max_length=2048)
    method: Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    # Host / Authorization / the row's header_name are stripped by the handler;
    # the injected credential header always wins.
    headers: dict[str, str] = Field(default_factory=dict, max_length=64)
    # Text request body; the byte cap (1 MB of utf-8) is enforced at the handler.
    body: str | None = Field(default=None, max_length=2_000_000)
    # Multipart upload of a workspace file; exclusive with `body` (handler).
    file: ToolHttpFile | None = None
    save: bool = False
    apply: ToolApply = ToolApply.confirm


class PageDataSource(BaseModel):
    """One address an html page may load, and the caller's key it uses."""

    secret: str = Field(min_length=1, max_length=64)
    address: str = Field(min_length=8, max_length=2048)


class ToolConnectPageData(BaseModel):
    """`connect_page_data` body. `apply` is the chat's auto mode, injected by
    the driver; the handler ignores it: the card is always shown."""

    document_id: str
    sources: list[PageDataSource] = Field(min_length=1, max_length=10)
    apply: ToolApply = ToolApply.confirm


class ToolSandboxRunStatus(BaseModel):
    """Args for `sandbox_run_status` — poll a detached run.

    # INVARIANT(security): run_id is a LOOKUP KEY inside the caller's own workspace,
    # never a path. Why: the workspace path is derived from the key (workspace_for),
    # so an argument that reached the filesystem would be the same escape that
    # invariant exists to close. Pattern-locked to a uuid4 hex at the schema
    # boundary — a hostile id is a 422 before the handler ever sees it.
    """

    run_id: RunId


class ToolSandboxRunKill(BaseModel):
    """Args for `sandbox_run_kill` — stop one of the caller's own runs.

    # INVARIANT(security): run_id is pattern-locked exactly like
    # ToolSandboxRunStatus. Why: it is a LOOKUP KEY inside the caller's own
    # workspace (derived from the key), never a path — a hostile id is a 422
    # at the schema boundary. The kill itself only ever signals a group whose
    # /proc cmdline names the run dir (see _build_run_kill_script); the pid
    # file alone is untrusted input on a shared unix account.
    """

    run_id: RunId


class ToolSandboxViewImage(BaseModel):
    """Args for `sandbox_view_image` — an image file in the caller's workspace.

    The path is checked against the key-derived workspace by read_workspace_file
    (structural leaf check + far-end realpath prefix), never trusted here.
    """

    file_path: str



class ToolSandboxFetchReference(BaseModel):
    """sandbox_fetch_reference body — copy an uploaded reference INTO the workspace.

    # ARCH: the inbound half of the SFTP file bridge.
    # One argument, `reference_id` — the agent has nothing else to choose (the
    # backend already knows the reference id and the stored safe_name), so there
    # is NO destination-path parameter. No path argument means no hole to guard
    # on this side (the INVARIANT(security) in workspace_for is untouched by the
    # inbound direction). Console-only (internal whole-project key), never served
    # over MCP.
    """

    reference_id: str


class ToolSandboxFetchSkill(BaseModel):
    """sandbox_fetch_skill body — materialize a project skill's file subtree
    INTO the caller's workspace.

    # ARCH: read-only mirror of sandbox_fetch_reference for skills: one argument
    # (the frontmatter name), the destination is backend-derived
    # (`{ws}/skills/{project_id}/{name}/…`), so there is no path hole to guard.
    # Console-only (internal whole-project key), never served over MCP.
    """

    name: SkillName


class ToolSandboxFetchArtifact(BaseModel):
    """sandbox_fetch_artifact body — write an html page's live source INTO the
    caller's workspace.

    # ARCH: the page-source twin of sandbox_fetch_reference. The source is the
    # LIVE CRDT text (resolve_live_doc_state), never the DB content column —
    # the agent must edit what a connected editor would see. Destination is
    # backend-derived (`artifacts/<document_id>/index.html`), so there is no
    # path argument to guard. Console-only (internal whole-project key), never
    # served over MCP.
    """

    document_id: str
