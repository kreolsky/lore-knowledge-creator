"""Lore subtree ⇄ Markdown-folder zip (GitHub/Obsidian-compatible layout).

# SYSTEM: subtree-md — the tree ⇄ folder mapper both MCP tools share:
# export_subtree_md (subtree → staged zip + signed URL) and import_subtree_md
# (zip → subtree under a parent). This package owns the DOMAIN half (walk,
# naming, translation, zip build / zip walk, link relinking); the handlers in
# routes/tool_api/subtree.py own auth + the staged-artifact transport
# (mcp_gateway/staging.py).

# ARCH: export reuses the single-doc export donors instead of rebuilding them:
# the live-session snapshot pattern (documents/service.py export_document —
# expand_tables over the active session's ydoc, else the DB row, which the
# flush pipeline already stores GFM-expanded), and the transclusion/project
# wall semantics of _inline_transclusions (one level deep, project equality —
# an outside target is inlined as text, never leaked as a link).

# Dedup discipline: the naming/dedup pass runs FIRST over the whole tree and
# link rewriting consumes its OUTPUT — links point at actual exported paths,
# never at titles. Titles are not unique in Lore, but filenames are per
# directory, which is what makes relative links resolvable on re-import.

Round-trip losses accepted by design: document ids, manual sibling order
(export is alphabetical), comments/history/permissions, links and embeds
pointing outside the subtree, empty leaves, non-inline attachments.
"""
from .export import export_subtree
from .importer import import_subtree_zip

__all__ = ["export_subtree", "import_subtree_zip"]
