"""Shared tool-argument types: the apply mode and the patterns several tools declare once."""
from __future__ import annotations

from enum import Enum
from typing import Annotated

from pydantic import Field


# ARCH: apply modes map 1:1 to the two write behaviors. "confirm" is
# the default (Q6: confirmation by default); "auto" applies through the CRDT path
# immediately when RBAC + project flag allow it.
class ToolApply(str, Enum):
    confirm = "confirm"
    auto = "auto"


# The pattern each `run_id` field is locked to; the INVARIANT(security) on the
# field says why the lock sits at the schema boundary.
RunId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
# The Agent Skills bundle's isSkillName grammar (vendor/dsh/packages/skill/skill/src/
# index.ts SKILL_NAME); the field comments say why it is enforced server-side.
SkillName = Annotated[str, Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
