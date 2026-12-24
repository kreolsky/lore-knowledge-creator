"""Skills served over MCP — ONE resolver behind every reader an outside agent has.

# ARCH: `skills/list`, `skills/get`, `resources/read` (the MCP extension
# io.modelcontextprotocol/skills), `init` and the `get_skill` tool all read
# resolve_mcp_skills(ctx). What a key may see is decided here and nowhere else, so
# a reader cannot serve a skill another one withholds. see SYSTEM: mcp-gateway.

# WHY Python parses skill frontmatter here: `skills/list` must return it as data,
# and no plugin code runs on this path. The grammar is the plugin's
# (harness-driver/plugin/src/skills.ts parseSkillDoc) — a document that is a skill
# in the chat is a skill here — plus the two rules Claude adds for MCP: the name is
# not `anthropic-skills`, and the description holds no `---`.

The served SKILL.md is REBUILT: a frontmatter of `name` and `description` alone, the
body without its chat-only blocks, then the list of the skill's other files. Digests
and sizes are taken from exactly the bytes `resources/read` returns.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

import yaml
from agent_config_load import (
    load_instance_skill_docs,
    load_instance_skill_files,
    load_instance_skill_tombstones,
    load_skills_subtree,
)
from agent_skills import (
    build_skill_docs,
    drop_chat_only_blocks,
    project_embed_schemes,
    shipped_skill_docs,
)
from page_lock import locked_doc_ids

from doc_properties import FRONTMATTER_RE
from mcp_gateway.schemas import _served_mcp_names, preview_extractor_visible

logger = logging.getLogger(__name__)

SKILLS_EXTENSION = "io.modelcontextprotocol/skills"
SKILL_FILE = "SKILL.md"

#: The shipped skills an outside agent is offered. A CODE constant: the other
#: shipped skills teach tools this surface does not serve.
MCP_SHIPPED_SKILLS = ("main-read", "main-edit", "tables", "tasks", "history", "structure")

_NAME_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_NAME_MAX = 64


@dataclass(frozen=True)
class McpSkill:
    """One served skill: `files` maps a path relative to the skill's folder to its
    text, SKILL.md first."""

    name: str
    description: str
    files: dict[str, str]

    def uri(self, path: str = SKILL_FILE) -> str:
        return f"skill://{self.name}/{path}"

    def entry(self) -> dict[str, Any]:
        """The `skills/list` entry: frontmatter and the complete file manifest."""
        resources = []
        for path, text in self.files.items():
            raw = text.encode("utf-8")
            resources.append({
                "uri": self.uri(path),
                "digest": f"sha256:{hashlib.sha256(raw).hexdigest()}",
                "size": len(raw),
            })
        return {
            "uri": self.uri(),
            "frontmatter": {"name": self.name, "description": self.description},
            "resources": resources,
        }


@dataclass(frozen=True)
class _Candidate:
    """One layer's document before the overlay. `files` = (path, label, text) of
    everything beside SKILL.md."""

    layer: str
    location: str
    content: str
    files: list[tuple[str, str, str]] = field(default_factory=list)


def _parse(content: str) -> dict[str, Any] | str:
    """The document's skill fields, or why it is not a skill."""
    match = FRONTMATTER_RE.match(content or "")
    if not match:
        return "no frontmatter"
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        return f"YAML error: {' '.join(str(exc).split())}"
    if not isinstance(data, dict):
        return "frontmatter is not a mapping"
    name, description = data.get("name"), data.get("description")
    if not isinstance(name, str) or len(name) > _NAME_MAX or not _NAME_RE.fullmatch(name):
        return f"bad name: {name!r}"
    if not isinstance(description, str) or not description.strip():
        return "empty description"
    override, tools = data.get("mcp_description"), data.get("tools")
    if isinstance(override, str) and override.strip():
        description = override
    return {
        "name": name,
        "description": description.strip(),
        "tools": [t for t in tools if isinstance(t, str) and t] if isinstance(tools, list) else [],
        "body": content[match.end():],
    }


def _withheld(layer: str, skill: dict[str, Any], served_tools: set[str]) -> str | None:
    """Why a skill that won the overlay is not offered over MCP, or None."""
    if skill["name"] == "anthropic-skills":
        return "reserved name"
    if "---" in skill["description"]:
        return "`---` in the description"
    if layer == "project" or skill["name"] in MCP_SHIPPED_SKILLS:
        return None
    if layer == "shipped":
        return "not offered over MCP"
    missing = [t for t in skill["tools"] if t not in served_tools]
    return f"tools not served over MCP: {', '.join(missing)}" if missing else None


def _render(skill: dict[str, Any], files: list[tuple[str, str, str]]) -> McpSkill:
    """The served files. Frontmatter values are JSON strings (valid YAML), so no
    value can be retyped by the client's parser."""
    body = drop_chat_only_blocks(skill["body"]).strip()
    if files:
        body += "\n\n## Files\n\n" + "\n".join(f"- {label}: {path}" for path, label, _ in files)
    text = (
        f"---\nname: {json.dumps(skill['name'])}\n"
        f"description: {json.dumps(skill['description'], ensure_ascii=False)}\n---\n\n{body}\n"
    )
    return McpSkill(
        skill["name"], skill["description"],
        {SKILL_FILE: text, **{path: content for path, _, content in files}},
    )


def _gets_project_skills(ctx: dict) -> bool:
    """INVARIANT(security): the project's own skills go to a key whose
    `project_skills` is explicitly True, or to the internal key of the whole project.
    Why: skill documents lie outside a subtree key's scope; the person who holds the
    key decides, per key, that it may have them."""
    return ctx.get("project_skills") is True or (
        ctx.get("internal") is True and not ctx.get("scope_root")
    )


async def _project_candidates(ctx: dict) -> list[_Candidate]:
    """The project's skill documents, their material as files.

    # INVARIANT(security): a document its owner locked with a PIN is left out, as a
    # skill and as material, its title included.
    # Why: read_document refuses it to this key (SYSTEM: page-lock), and this is a
    # second way to the same text.

    The lock is applied after build_skill_docs: with a locked head removed first, its
    material would become skills of their own."""
    nodes = await load_skills_subtree(ctx["project_id"])
    if not nodes:
        return []
    texts = {node["id"]: node["content"] for node in nodes}
    locked = await locked_doc_ids(ctx["user"]["user_id"])
    hidden = [node["id"] for node in nodes if node["id"] in locked]
    if hidden:
        logger.info(
            "mcp skills: locked documents left out for key %s: %s",
            ctx.get("key_id"), ", ".join(hidden),
        )
    return [
        _Candidate("project", doc["location"], doc["content"], [
            (f"materials/{m['id']}.md", f"{' '.join(m['title'].split())} ({m['id']})", texts[m["id"]])
            for m in doc["child_docs"] if m["id"] not in locked
        ])
        for doc in project_embed_schemes(build_skill_docs(nodes))
        if doc["location"] not in locked
    ]


async def _instance_candidates() -> list[_Candidate]:
    files = await load_instance_skill_files()
    return [
        _Candidate("instance", doc["location"], doc["content"], [
            (path, path.rsplit("/", 1)[-1], text)
            for path, text in files.get(doc["location"], {}).items()
        ])
        for doc in project_embed_schemes(await load_instance_skill_docs())
    ]


def _shipped_candidates() -> list[_Candidate]:
    return [
        _Candidate("shipped", doc["location"], doc["content"])
        for doc in project_embed_schemes(shipped_skill_docs())
    ]


async def resolve_mcp_skills(ctx: dict) -> dict[str, McpSkill]:
    """The skills this key is served, by name: the chat's overlay (project >
    instance > shipped, a disabled instance row suppresses the shipped skill of that
    name), then the MCP filter. A key without project skills has no project layer at
    all, so a project's own `tasks` never hides the built-in one from it.

    WHY the name is taken before the filter: a winner that is not offered must not
    bring the lower layer's text back under the same name — the team replaced it."""
    tombstones = set(await load_instance_skill_tombstones())
    served_tools = _served_mcp_names(preview_visible=await preview_extractor_visible())
    out: dict[str, McpSkill] = {}
    taken: set[str] = set()
    dropped: list[str] = []
    project = await _project_candidates(ctx) if _gets_project_skills(ctx) else []
    for doc in [*project, *await _instance_candidates(), *_shipped_candidates()]:
        skill = _parse(doc.content)
        if isinstance(skill, str):
            dropped.append(f"{doc.location} ({skill})")
            continue
        name = skill["name"]
        if name in taken or (doc.layer == "shipped" and name in tombstones):
            continue
        taken.add(name)
        reason = _withheld(doc.layer, skill, served_tools)
        if reason is None:
            out[name] = _render(skill, doc.files)
        elif doc.layer != "shipped":
            dropped.append(f"{doc.location} ({reason})")
    if dropped:
        logger.info("mcp skills withheld from key %s: %s", ctx.get("key_id"), "; ".join(dropped))
    return out


async def read_skill_file(ctx: dict, uri: str) -> str | None:
    """The text behind a `skill://` URI; None for one that does not exist and,
    indistinguishably, for one this key may not see."""
    for skill in (await resolve_mcp_skills(ctx)).values():
        for path, text in skill.files.items():
            if skill.uri(path) == uri:
                return text
    return None


__all__ = [
    "MCP_SHIPPED_SKILLS", "SKILLS_EXTENSION", "SKILL_FILE", "McpSkill",
    "read_skill_file", "resolve_mcp_skills",
]
