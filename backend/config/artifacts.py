"""HTML artifacts: the separate serving origin and the page size cap."""
from settings_registry import _section, setting

# ─── HTML artifacts (SYSTEM: artifact-serve) ─────────────────────────────────
# The SEPARATE cookieless origin agent-written html pages are served from.
# A REGISTRABLE DOMAIN, never a subdomain of the app
# host: a page on art.<host> can set cookies on .<host> (cookie tossing /
# session fixation) and is same-site for the samesite="lax" session cookie on
# top-level GETs — CSRF origin checks do not cover that, so the split is
# registrable-domain-level by design. The startup guard
# (artifacts.check_artifact_origin_config) refuses a sibling
# subdomain for exactly this reason.
# Optional feature, precedent SANDBOX_ENABLED above: unset = the html sentence
# is not rendered into the create_document description and node_type="html" is
# refused with 422 — a valid deploy, not an error.
_section("tools", "HTML artifacts")
ARTIFACT_ORIGIN = setting(
    "ARTIFACT_ORIGIN", str, default="", effect="restart",
    label="Artifact origin",
    help="Origin (https://<registrable domain>) that serves agent-written "
         "interactive pages, e.g. https://lore-usercontent.example.com. Must "
         "be a SECOND registrable domain, never a subdomain of the app host. "
         "Empty = artifacts are not served and create_document refuses "
         "node_type=html. Restart-only: the host-split middleware, the CSP "
         "and the startup checks are boot-frozen.",
)
# Whole MB, int — one unit and one type across the size settings, exactly
# like the MAX_*_SIZE_MB neighbours. Effect live: every writer resolves it
# per call through settings.
ARTIFACT_MAX_HTML_MB = setting(
    "ARTIFACT_MAX_HTML_MB", int, default=5, min=1,
    label="Max html page, MB",
    help="Refusal ceiling for ONE html body, UTF-8 bytes — ONE limit for "
         "every writer: agent create, import_file, edit growth, "
         "replace_artifact_page, the human Source view. Read-side cost is bounded elsewhere: read_document "
         "pages by offset/limit (default window AGENT_READ_SLICE_CHARS"
         "), so a page is never returned whole.",
)
