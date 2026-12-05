"""Tool-argument models: save_skill and its file grammar."""
from __future__ import annotations

from pydantic import BaseModel, Field, field_validator, model_validator

from models.tools.common import SkillName, ToolApply

# ARCH: a skill FILE is a child document whose title is a relative path under
# `scripts/` or `references/` — the Agent Skills bundle layout dsh's
# skill-filesystem reads (vendor/dsh/packages/skill/skill-filesystem), so a
# later export is a directory listing, not a mapping. Content is the file's text
# VERBATIM (no fence, no frontmatter): the round trip must be byte-identical.
SKILL_FILE_PATH_RE = r"^(scripts|references)/[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)?$"
SKILL_FILE_MAX_BYTES = 256 * 1024


class SkillFile(BaseModel):
    """One file attached by save_skill: `path` is the title the child document
    gets (grammar SKILL_FILE_PATH_RE — no `..`, at most 3 segments);
    `sandbox_path` is where the file sits in the caller's workspace."""

    path: str = Field(pattern=SKILL_FILE_PATH_RE)
    sandbox_path: str = Field(min_length=1)

    @field_validator("path")
    @classmethod
    def _no_dot_segments(cls, v: str) -> str:
        if any(seg in ("..", ".") for seg in v.split("/")):
            raise ValueError("skill file path must not contain . or .. segments")
        return v


class ToolSaveSkill(BaseModel):
    """save_skill body — upsert a project skill under the Skills folder.

    # ARCH: the SERVER assembles the frontmatter — `name` / `description` /
    # `tools` arrive as plain fields and are serialized into the head document
    # by the handler, so the agent never writes YAML the plugin would silently
    # skip when malformed. Placement is likewise the server's: the Skills
    # folder from ensure_agent_system_docs, never a caller-supplied parent.
    """

    # The plugin's isSkillName grammar (vendor/dsh/packages/skill/skill/src/
    # index.ts SKILL_NAME), enforced server-side so a bad name is a 422 HERE,
    # never a silent catalog skip plugin-side. $ is safe (not \Z, which the
    # pydantic-core regex engine rejects): the before-validator strips the
    # value, so no trailing newline can sneak past the anchor.
    name: SkillName
    # ONE line — the catalog trigger. Newlines would break the assembled
    # frontmatter scalar, so they are refused, not escaped into multi-line YAML.
    description: str = Field(min_length=1, max_length=1000,
                             pattern=r"^[^\n\r]+$")
    body: str = Field(min_length=1)
    tools: list[str] | None = None
    # Whitespace-only normalizes to None: an accidental `spec: ""` must read as
    # "keep the existing Spec child", never wipe it to an empty document.
    spec: str | None = None
    # Omitted ⇒ existing file children untouched (same rule as spec); given ⇒
    # each listed file upserted by title, unlisted ones left in place.
    files: list[SkillFile] | None = None
    apply: ToolApply = ToolApply.confirm

    @field_validator("name", "description", "body", "spec", mode="before")
    @classmethod
    def _strip_values(cls, v):
        return v.strip() if isinstance(v, str) else v

    @model_validator(mode="after")
    def _blank_spec_means_absent(self) -> "ToolSaveSkill":
        if self.spec is not None and not self.spec.strip():
            self.spec = None
        return self
