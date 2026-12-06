"""MCP gateway (external agents): extractor toggle, signed URL lifetimes and the memory run-key TTL."""
from settings_registry import _section, setting

# The MCP_* trio sits under config's Storage header but belongs to Tools — its
# registry section is "MCP gateway (external agents)".
_section("tools", "MCP gateway (external agents)")
# preview_extractor (the env var keeps the tool's older `RUN_EXTRACTOR` name) is a
# ~50s dev/benchmark tool that dry-runs the local LLM. Off the default MCP surface
# (a heavy tool advertised to every external client is a footgun). An explicitly-
# enabled deployment (the CIR benchmark work) sets MCP_RUN_EXTRACTOR=1 to surface it.
MCP_RUN_EXTRACTOR = setting(
    "MCP_RUN_EXTRACTOR", bool, default=False,
    label="Let external agents test-run the extractor",
    help="Adds the preview_extractor tool for agents connected over MCP: it runs "
         "the extractor on one reference and returns the result without creating "
         "a document. Meant for model benchmarks; each call takes ~50s on the "
         "local LLM, so keep it off unless you need it.",
)
# TTL (seconds) on the signed download URL minted by the MCP get_file tool. Short
# by design — the token authorizes exactly one ref_id and expires; it is not a
# session and grants nothing else. 5 minutes is enough for a client to fetch after
# a tool call, short enough that a leaked URL stops working quickly.
MCP_DOWNLOAD_TOKEN_TTL_S = setting(
    "MCP_DOWNLOAD_TOKEN_TTL_S", int, default=300, min=1,
    label="File download link lifetime, s",
    help="An external agent downloads a file through a temporary link that opens "
         "only that file. After this many seconds the link stops working.",
)
# TTL (seconds) on the signed UPLOAD URL minted by attach_file. Longer than the
# download TTL on purpose: the whole point is files the base64 path could
# not carry (hundreds of MB), and the clock covers the client's ENTIRE stream, not
# just the moment of a request. 15 min uploads ~500MB on a slow link while still
# expiring a leaked URL quickly. See INVARIANT in mcp_gateway/upload.py.
MCP_UPLOAD_TOKEN_TTL_S = setting(
    "MCP_UPLOAD_TOKEN_TTL_S", int, default=900, min=1,
    label="File upload link lifetime, s",
    help="An external agent uploads a file (e.g. long audio) through a temporary "
         "link. The whole upload must finish within this many seconds.",
)

# TTL (seconds) on a MEMORY consolidation run's scoped agent key
# (`mint_memory_run_key` → `mint_run_key`). Sub-day on purpose: the run key is a
# LIVE credential only for the run's lifetime, and the run's row IS the run — a
# 90-day row that is never reaped is accumulation, not a credential anyone can
# use (its plaintext dies at mint). 6 h matches the session run-pointer horizon
# (memory/run_key.MEM_RUN_TTL_S); beyond it the session has no pointer anyway.
# Mitigation for a run that outlives the TTL: a tool call then 401s loudly at the
# next auth (reads as a bug, but only on a run nobody resumed).
# A bare constant, not a setting: nobody meaningfully
# chose it — sizing runs longer is a release change, not a live knob.
MEM_RUN_KEY_TTL_S = 6 * 3600
