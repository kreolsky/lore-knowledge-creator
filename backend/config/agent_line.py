"""Agent line: edit/read caps, table-tool caps and the direct search layer."""
from settings_registry import _section, setting

from .chat import MAX_PROPOSAL_NEW_TEXT_CHARS

# ─── Agent line ──────────────────────────────────────────────────────────────
# ARCH: the agent line (harness) is the brain and the ONLY AI line — there is no
# in-process multi-tool agent loop, no zero-tools Ask line and no `mode` axis. Every
# AI chat is an agent chat, so there are no in-process loop bounds to configure here
# either.
# WHY single line: the dual-line hedge is gone — resolver branch, service and
# globals deleted, its chats archived read-only.
_section("agent", "Agent line")
# WHY: edits that cover >= this fraction of the document are rejected as
# full rewrites. The model is directed to create_document instead.  Why: a single edit covering most of the document is a wholesale replacement, not a patch; rejecting it forces create_document and keeps the apply path to bounded surgical edits.
AGENT_FULL_REWRITE_FRACTION = setting(
    "AGENT_FULL_REWRITE_FRACTION", float, default=0.9, min=0.1, max=1.0,
    label="Full-rewrite ban fraction",
    help="An edit_document old_string covering >= this fraction of the document "
         "is rejected as a wholesale replacement (create_document is the escape "
         "hatch).",
)
# Code-point length cap on edit_document old_string/new_string (mirrors the
# replace_selected_fragment guard so a runaway tool arg can't blow up Surreal).
AGENT_EDIT_MAX_CHARS = MAX_PROPOSAL_NEW_TEXT_CHARS
# Read-path spill bound: read_document
# returns `content` as an offset/limit slice, never the unbounded buffer.
# Default sized so a typical document still arrives in ONE call (~7.5K tokens);
# the self-describing next_offset metadata keeps paging an agent-driven
# decision instead of silent truncation.
# A bare constant, not a setting: the slice window is
# sized against AGENT_READ_MAX_CHARS, not chosen by an operator.
AGENT_READ_SLICE_CHARS = 30_000
# Hard ceiling for an explicit `limit`, DERIVED from AGENT_EDIT_MAX_CHARS (not a
# copied literal, which would drift): one read may fetch at most what one edit
# may write.
AGENT_READ_MAX_CHARS = setting(
    "AGENT_READ_MAX_CHARS", int, default=AGENT_EDIT_MAX_CHARS, min=1000,
    label="read_document hard ceiling, chars",
    help="Hard cap on an explicit read_document `limit`.",
)
# Caps on agent table-tool dimensions (create_table / add_table_rows /
# add_table_column + the batch edit_table_cell). A single mutating call must not mint
# an unbounded CRDT model — each cell is a Y.Map built inside one doc.transaction(),
# so rows×cols×cell-size bounds the broadcast + persistence cost. No-silent-degradation:
# over-budget is rejected with 400 before the model is built.
AGENT_TABLE_MAX_ROWS = setting(
    "AGENT_TABLE_MAX_ROWS", int, default=500, min=1, effect="restart",
    label="Table rows cap (schema)",
    help="Max rows per table tool call. Set in .env — the tool schemas bake "
         "the caps at import.",
)
AGENT_TABLE_MAX_CELL_CHARS = setting(
    "AGENT_TABLE_MAX_CELL_CHARS", int, default=10_000, min=1, effect="restart",
    label="Table cell cap, chars (schema)",
    help="Max chars per table cell. Set in .env — the tool schemas bake the caps "
         "at import.",
)
# Direct (non-semantic) title/substring match layer count for search_materials.
AGENT_SEARCH_DIRECT_K = setting(
    "AGENT_SEARCH_DIRECT_K", int, default=5, min=0,
    label="Direct search layer, hits",
    help="Title/substring match layer count for search_materials (fused with the "
         "semantic layer).",
)
