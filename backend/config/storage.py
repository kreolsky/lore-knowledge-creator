"""Storage root, upload caps, accepted MIME sets and the page-lock grace window."""
import os
from pathlib import Path

from settings_registry import _section, setting

# ─── Storage ─────────────────────────────────────────────────────────────────

# INFRA WIRING, not configuration (plan component-wiring-not-settings): the
# storage root is the compose mount (/storage in every stack). The env read is
# the TEST seam — tests/backend/conftest.py:190 points each xdist worker at
# its own storage subtree; no compose, .env.example, deploy or README sets or
# mentions it.
STORAGE_PATH = Path(os.environ.get("STORAGE_PATH", "/storage"))

_section("storage", "Storage")
MAX_AUDIO_SIZE_MB = setting(
    "MAX_AUDIO_SIZE_MB", int, default=500, min=1,
    label="Max audio upload, MB",
    help="Upload limit for audio references. The multipart pre-reject applies the "
         "boot value; the authoritative check is live.",
)  # Upload limit for audio
MAX_IMAGE_SIZE_MB = setting(
    "MAX_IMAGE_SIZE_MB", int, default=50, min=1,
    label="Max image upload, MB",
    help="Upload limit for image references.",
)  # Upload limit for images
MAX_MARKDOWN_SIZE_MB = setting(
    "MAX_MARKDOWN_SIZE_MB", int, default=50, min=1,
    label="Max markdown upload, MB",
    help="Upload limit for markdown/text files.",
)  # Upload limit for markdown files
MAX_DOCX_SIZE_MB = setting(
    "MAX_DOCX_SIZE_MB", int, default=50, min=1,
    label="Max .docx import, MB",
    help="Upload limit for .docx imports.",
)  # Upload limit for .docx imports
# Not shared with MAX_DOCX_SIZE_MB: the two formats have different memory
# profiles per stored megabyte (PDF keeps three simultaneous copies at the cap —
# web read, worker read, multipart buffer; see plan pdf-import-pymupdf4llm Risks).
MAX_PDF_SIZE_MB = setting(
    "MAX_PDF_SIZE_MB", int, default=50, min=1,
    label="Max .pdf import, MB",
    help="Upload limit for .pdf imports (kept separate from docx: different memory "
         "profile per stored megabyte).",
)  # Upload limit for .pdf imports
MAX_ARCHIVE_SIZE_MB = setting(
    "MAX_ARCHIVE_SIZE_MB", int, default=100, min=1,
    label="Max archive upload, MB",
    help="Upload limit for agent-shared .zip archives (import_file sandbox_path).",
)  # Upload limit for agent-shared .zip archives (import_file sandbox_path)

# ─── Page lock (SYSTEM: page-lock) ────────────────────────────────────────────
# The UI-leg knob of the page PIN lock: after the user leaves a PIN-unlocked
# page's subtree, the unlock survives this many seconds before the PIN screen
# returns. The window lives in the tab session only (reload/close re-locks);
# the agent/MCP read gates stay keyed on users.locked_doc_ids and open
# NOTHING within it. 0 = off, exactly the pre-grace immediate re-lock.
_section("storage", "Page lock")
PAGE_LOCK_GRACE_S = setting(
    "PAGE_LOCK_GRACE_S", int, default=120, min=0, max=3600,
    label="Page-lock grace window, s",
    help="How long a page unlocked by its PIN stays unlocked after the user "
         "leaves it, before the PIN screen returns. 0 re-locks the moment "
         "they leave. The window never survives a reload or logout. Reaches "
         "clients on their next /api/auth/me (a reload, cold load or the "
         "post-login probe), not instantly.",
)  # Grace window served to clients on /me (auth.py)

AUDIO_MIMES = {
    "audio/webm",
    "video/webm",
    "audio/ogg",
    "audio/opus",
    "audio/mpeg",
    "audio/mp3",
    "audio/wav",
    "audio/x-wav",
    "audio/mp4",
    "audio/m4a",
    "audio/x-m4a",
    "audio/aac",
    "audio/3gpp",
    "audio/3gpp2",
}  # Accepted audio MIME types (video/webm: browsers and file(1) report webm as video/*)
IMAGE_MIMES = {
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
}  # Accepted image MIME types
