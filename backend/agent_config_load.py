"""Loader for the agent-config reserved subtree — BFS walk + bulk content fetch.

Resolves the skeleton folder ids, builds a parent→children map via a per-level
parent_id BFS (O(config) rows, not O(project)), and fetches content only for the resolved config nodes. The assembled
dict feeds build_agent_system_prompt; load_skills_subtree is the scoped walk
behind the turn payload's raw skills wire so the prompt build and the payload
share one config-tree walk.

# ARCH (perf): payload is proportional to the config subtree. Step 1: skeleton
# lookup keyed on is_system=true (idx_documents_system). Step 2: per-level
# parent_id BFS (idx_documents_sibling_order) from those known roots. Step 3:
# content fetched ONLY for the resolved config nodes.
"""
from __future__ import annotations

import settings
from agent_config_seed import _REQUIRED_ROLES, help_doc_id
from persona_settings import (
    AGENT_KEYS,
    PersonaSettings,
    parse_persona,
    resolve_agent_settings,
)

from db import get_db, record_refs


def _walk_subtree(
    children_by_parent: dict[str, list[dict]], folder_id: str,
) -> list[dict]:
    """Pre-order DFS over a PREBUILT parent→children map (children already in
    sort_key order from the ORDER BY of the slim query). Returns every LIVE
    descendant row of `folder_id` at any depth. Children are plain docs (no
    is_system/role filter) — the tree is organization only; the whole live subtree
    is injected. The map is built once by the caller and reused for every folder."""
    result: list[dict] = []
    # DFS stack seeded in reverse so pop() yields first child first. `visited`
    # guards against a parent_id cycle (robustness — a cycle would otherwise loop
    # forever; no behavior change on valid tree data).
    visited: set[str] = {folder_id}
    stack = list(reversed(children_by_parent.get(folder_id, [])))
    while stack:
        node = stack.pop()
        if node["id"] in visited:
            continue
        visited.add(node["id"])
        result.append(node)
        for child in reversed(children_by_parent.get(node["id"], [])):
            stack.append(child)
    return result


async def _fetch_content(db, ids: list[str]) -> dict[str, str]:
    """Bulk-fetch content for a set of doc ids. Parametrized (no id interpolation)
    so doc ids never reach query text. Returns {id: content}."""
    if not ids:
        return {}
    refs, params = record_refs("documents", ids)
    rows = await db.query(
        f"SELECT meta::id(id) AS id, content FROM documents "
        f"WHERE id IN [{refs}] AND deleted_at IS NONE",
        params,
    )
    return {r["id"]: (r.get("content") or "") for r in (rows or [])}


def _fill_content(out: dict, content_map: dict[str, str]) -> None:
    """Stamp fetched content onto every placeholder node in `out` by id."""
    for v in out.values():
        nodes = v if isinstance(v, list) else [v] if isinstance(v, dict) else []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            nid = node.get("id")
            if nid and nid in content_map:
                node["content"] = content_map[nid]


async def _bfs_config_subtree(
    db, project_id: str, sp_folder_id: str | None, folder_ids: list[str],
) -> dict[str, list[dict]]:
    """Per-level BFS from the known config folder roots → parent→children map.

    # ARCH (perf): retrieves O(config) rows, not O(project). The subtree ROOTS are
    # deterministic ids, so one indexed query per depth level (parent_id IN $ids,
    # hitting idx_documents_sibling_order) replaces the old whole-project slim scan.
    # Config trees are 2–3 levels deep → 2–4 small round-trips.
    #
    # Personas are depth-1: the system_prompt folder seeds the frontier but its
    # children (personas) are NOT descended — grandchildren under a persona were
    # never personas and were never injected. The cumulative
    # folders descend fully. `visited` guards against a parent_id cycle (robustness;
    # a cycle would also hang _walk_subtree — no behavior change on valid data).
    #
    # Per-level `ORDER BY sort_key` + grouping by parent yields the per-parent
    # child order _walk_subtree's pre-order DFS relies on.
    """
    children_by_parent: dict[str, list[dict]] = {}
    frontier = [fid for fid in ([sp_folder_id] + folder_ids) if fid]
    visited: set[str] = set(frontier)
    while frontier:
        # `is_reference DESC` keeps refs in the band they occupied before refs
        # got sort_keys (MEASURED: SurrealDB ORDER BY sort_key ASC places NONE
        # BEFORE strings, so a keyless ref led docs) — with keys, refs would
        # interleave with docs by sort_key; the band pins what the agent is told.
        rows = await db.query(
            "SELECT meta::id(id) AS id, system_role, title, sort_key, parent_id, "
            "is_reference FROM documents WHERE project_id = $pid AND parent_id IN $ids "
            "AND deleted_at IS NONE ORDER BY is_reference DESC, sort_key ASC",
            {"pid": project_id, "ids": frontier},
        )
        next_frontier: list[str] = []
        for r in (rows or []):
            children_by_parent.setdefault(r["parent_id"], []).append(r)
        for r in (rows or []):
            rid = r["id"]
            if rid in visited:
                continue  # cycle guard
            visited.add(rid)
            # Personas (children of the Personas folder) are terminal — depth-1.
            if r["parent_id"] != sp_folder_id:
                next_frontier.append(rid)
        frontier = next_frontier
    return children_by_parent


async def load_agent_system_docs(project_id: str) -> dict[str, object]:
    """Return system docs by role for prompt assembly.

    Skeleton singletons (`system_root`, `system_prompt`, `rules_folder`,
    `skills_folder`) are one dict each. `personas` is a list of
    the DIRECT children of the Personas folder (identified by parent_id, not a role
    tag); only the SELECTED one injects.

    For the two cumulative folders (rules/skills) the WHOLE live subtree
    is loaded by walking parent_id to any depth (tree = organization only), returned
    under `rules_children` / `skills_children` as a list of
    `{id,title,content,parent_id}`. There is no is_system/role filter on descendants: children
    are plain docs.

    # ARCH (perf): three-phase load, payload proportional to the config subtree, NOT
    # the whole document tree. Step 1: a skeleton lookup keyed on is_system=true
    # (idx_documents_system) resolves the folder ids. Step 2: a per-level parent_id
    # BFS (idx_documents_sibling_order) from those known roots builds the
    # parent→children map (personas depth-1; folders full-depth). Step 3: content
    # is fetched ONLY for the resolved config nodes. Root/system_prompt stay empty
    # (never injected with content).
    """
    db = await get_db()

    # Skeleton lookup (indexed on is_system). Resolves the folder ids.
    skeleton = await db.query(
        "SELECT meta::id(id) AS id, system_role, title FROM documents "
        "WHERE project_id = $pid AND is_system = true AND deleted_at IS NONE",
        {"pid": project_id},
    )
    out: dict[str, object] = {}
    for r in (skeleton or []):
        role = r.get("system_role")
        if not role or role not in _REQUIRED_ROLES:
            continue
        out[role] = {"id": r["id"], "title": r.get("title") or "", "content": ""}

    sp_folder = out.get("system_prompt")
    sp_folder_id = sp_folder.get("id") if isinstance(sp_folder, dict) else None
    folder_ids: list[str] = []
    for folder_role in ("rules_folder", "skills_folder"):
        folder = out.get(folder_role)
        fid = folder.get("id") if isinstance(folder, dict) else None
        if fid:
            folder_ids.append(fid)

    # BFS from the known roots → parent→children map (reused for personas
    # + every folder walk).
    children_by_parent = await _bfs_config_subtree(
        db, project_id, sp_folder_id, folder_ids,
    )

    # Personas = DIRECT children of the Personas folder (depth-1, positional).
    persona_ids: list[str] = []
    personas: list[dict] = []
    if sp_folder_id:
        for child in children_by_parent.get(sp_folder_id, []):
            persona_ids.append(child["id"])
            personas.append(
                {"id": child["id"], "title": child.get("title") or "", "content": ""}
            )
    out["personas"] = personas

    # Whole-subtree descendants for each cumulative folder (any depth, plain docs).
    relevant_ids: list[str] = []
    for folder_role, child_key in (
        ("rules_folder", "rules_children"),
        ("skills_folder", "skills_children"),
    ):
        folder = out.get(folder_role)
        folder_id = folder.get("id") if isinstance(folder, dict) else None
        if not folder_id:
            out[child_key] = []
            continue
        relevant_ids.append(folder_id)
        descendants = _walk_subtree(children_by_parent, folder_id)
        out[child_key] = [
            {"id": d["id"], "title": d.get("title") or "", "content": "",
             # parent_id rides along for the folder-shape SKILL wire (heads vs
             # material — build_skill_docs groups on it) and for the rules
             # section's path headers (_child_section_blocks walks it up).
             "parent_id": d.get("parent_id")}
            for d in descendants
        ]
        relevant_ids.extend(d["id"] for d in descendants)
    relevant_ids.extend(persona_ids)

    # Content only for the resolved config nodes.
    if relevant_ids:
        _fill_content(out, await _fetch_content(db, relevant_ids))
    return out


async def load_instance_skill_docs() -> list[dict]:
    """The wire's `instance` layer: every ENABLED instance_skills row WITH
    content, as raw documents (`location` is the stable marker
    "instance:<name>" — no project row exists to name). Instance-global, not
    project-scoped: the layer rides every project's turn payload and the
    plugin overlays it BETWEEN project and shipped (skills.ts
    resolveSkillCatalog); its files ride as path-titled child_docs. Rows with content NONE (pure tombstones over shipped
    skills) and disabled rows never serve here — a tombstone suppresses, it
    does not provide."""
    db = await get_db()
    rows = await db.query(
        "SELECT name, content, files FROM instance_skills "
        "WHERE enabled = true ORDER BY name"
    ) or []
    # WHY: files ride as path-titled child_docs — the plugin lists exactly
    # those under `## Files` (skills.ts frameSkillBody); the id is a stable
    # marker only, nothing reads an instance file by id.
    return [
        {"location": f"instance:{row['name']}", "content": row.get("content") or "",
         "child_docs": [
             {"id": f"instance:{row['name']}:{f['path']}", "title": f["path"]}
             for f in (row.get("files") or [])
         ]}
        for row in rows
        if row.get("content")
    ]


async def load_instance_skill_files() -> dict[str, dict[str, str]]:
    """The files of every enabled instance skill WITH content:
    {"instance:<name>": {path: text}}. The chat reads them in the sandbox; the MCP
    gateway serves the bytes itself."""
    db = await get_db()
    rows = await db.query(
        "SELECT name, files FROM instance_skills WHERE enabled = true"
    ) or []
    return {
        f"instance:{row['name']}": {
            f["path"]: f.get("content") or "" for f in (row.get("files") or [])
        }
        for row in rows
    }


async def instance_skill_disabled(db, name: str) -> bool:
    """True when the admin disabled the shipped skill `name` for the instance.

    The standard off-switch — a disabled instance_skills row of that name, the
    same row load_instance_skill_tombstones serves to the skill loader — read
    here by every server-side gate (chat-recall's index tasks and read handlers,
    memory's write handlers), so there is no second switch to drift from the one
    the loader honours.
    """
    rows = await db.query(
        "SELECT enabled FROM instance_skills WHERE name = $n", {"n": name},
    ) or []
    return any(r.get("enabled") is False for r in rows)


async def load_instance_skill_tombstones() -> list[str]:
    """The wire's `instance_tombstones`: NAMES of disabled instance_skills
    rows — the admin's off-switch, the only one: a disabled row suppresses the
    shipped skill of that name for every project. A NAME list, not bodies — a
    disabled row has no body to parse, its name IS the key."""
    db = await get_db()
    rows = await db.query(
        "SELECT name FROM instance_skills WHERE enabled = false ORDER BY name"
    ) or []
    return [str(row["name"]) for row in rows]


async def load_skills_subtree(project_id: str) -> list[dict]:
    """Load ONLY the skills subtree (folder + descendants + content) — a scoped walk
    that skips rules. Reuses the same per-level BFS + bulk content fetch as
    load_agent_system_docs. Feeds the turn payload's raw skills wire
    (build_prompt_and_skill_docs) so the prompt build and the payload share one
    config-tree walk."""
    db = await get_db()
    skel = await db.query(
        "SELECT meta::id(id) AS id FROM documents "
        "WHERE project_id = $pid AND is_system = true "
        "AND system_role = 'skills_folder' AND deleted_at IS NONE",
        {"pid": project_id},
    )
    if not skel:
        return []
    folder_id = skel[0]["id"]
    children_by_parent = await _bfs_config_subtree(db, project_id, None, [folder_id])
    descendants = _walk_subtree(children_by_parent, folder_id)
    nodes = [{
        "id": d["id"], "title": d.get("title") or "", "content": "",
        # parent_id rides along for the folder-shape skill wire (heads vs
        # material — build_skill_docs groups on it).
        "parent_id": d.get("parent_id"),
    } for d in descendants]
    _fill_content(
        {"nodes": nodes},
        await _fetch_content(db, [d["id"] for d in descendants]),
    )
    return nodes


async def live_help_root(project_id: str) -> dict | None:
    """`{id, title}` of this project's Lore guide root, or None if deleted or moved out."""
    db = await get_db()
    rows = await db.query(
        "SELECT meta::id(id) AS id, title FROM type::record('documents', $id) "
        "WHERE project_id = $pid AND deleted_at IS NONE",
        {"id": help_doc_id(project_id, "index"), "pid": project_id},
    )
    return rows[0] if rows else None


#: Every admin setting the cascade reads: each key's default and its ceiling.
AGENT_ADMIN_SETTINGS = tuple(dict.fromkeys(
    name for spec in AGENT_KEYS.values() for name in (spec.admin, spec.ceiling) if name))


async def load_agent_layers(user_id: str | None) -> tuple[dict, dict]:
    """`(admin, profile)` — the two layers resolve_agent_settings merges under a
    persona: the admin values by setting name, and `user_id`'s profile
    (users.agent_defaults; {} when unset or no user) by cascaded key.

    WHY from the users row and not the JWT payload: get_current_user does not
    carry agent_defaults, and a profile change must reach the next turn."""
    admin = await settings.get_all(list(AGENT_ADMIN_SETTINGS))
    if not user_id:
        return admin, {}
    db = await get_db()
    rows = await db.query(
        "SELECT agent_defaults FROM type::record('users', $id)", {"id": user_id},
    ) or []
    profile = (rows[0].get("agent_defaults") if rows else None) or {}
    return admin, {k: v for k, v in profile.items() if k in AGENT_KEYS}


async def memory_personas(db, user_id: str, project_id: str) -> set[str]:
    """Ids of the project's personas with chat memory ON for `user_id`, and ""
    (Default) when the admin and profile layers alone turn it on.

    WHY one owner: this is THE answer to "is memory on for (user, persona)" off
    the turn path — the brain mark, the labeller, the sweep, the toc reason and
    the picker all read it, through the same resolve_agent_settings the turn
    uses; a second reader would leave a chat with memory but no topics, no mark,
    and a toc saying memory is off.
    """
    admin, profile = await load_agent_layers(user_id)

    def remembers(settings: PersonaSettings) -> bool:
        # Unreadable frontmatter that mentions memory turns it off in the turn too.
        resolved = resolve_agent_settings(admin, profile, settings)
        return resolved.chat_memory_budget > 0 and resolved.memory_error is None

    on = {""} if remembers(PersonaSettings(body="")) else set()
    folders = await db.query(
        "SELECT meta::id(id) AS id FROM documents WHERE project_id = $pid "
        "AND is_system = true AND system_role = 'system_prompt' AND deleted_at IS NONE",
        {"pid": project_id},
    ) or []
    if not folders:
        return on
    personas = await db.query(
        "SELECT meta::id(id) AS id, content FROM documents WHERE project_id = $pid "
        "AND parent_id IN $ids AND deleted_at IS NONE",
        {"pid": project_id, "ids": [f["id"] for f in folders]},
    ) or []
    return on | {p["id"] for p in personas if remembers(parse_persona(p.get("content") or ""))}
