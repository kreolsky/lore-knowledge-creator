"""The length limit of a document or reference title, shared by every path that writes one.

Imports nothing of ours: `models` and the pure `markdown_chunker` both use it.
"""

import logging

from fastapi import HTTPException

logger = logging.getLogger(__name__)

# WHY 500: a title is put in front of every embedded chunk, so an unbounded one makes the
# embeddings API refuse the whole document; honest titles run to several hundred characters.
TITLE_MAX = 500


def refuse_long_title(title: str, *, action: str, target: str | None, remedy: str) -> None:
    """400 with the way out when `title` is over TITLE_MAX; every refusal is logged.

    The line-break count tells the senders apart: a browser field turns breaks into
    spaces, an agent sends them as they are.
    """
    if len(title) <= TITLE_MAX:
        return
    logger.warning(
        "Long title refused: action=%s target=%s length=%d line_breaks=%d",
        action, target, len(title), title.count("\n"),
    )
    refusal = HTTPException(status_code=400, detail=(
        f"title is too long: {len(title)} characters, the limit is {TITLE_MAX}. "
        f"A title is a short name, not the text itself. {remedy}"
    ))
    # WHY: the gateway's advice for a plain 400 is "stop", which contradicts the remedy.
    refusal.next_action = "send a short title and retry"
    raise refusal


def shorten_title(title: str) -> str:
    """`title` cut to TITLE_MAX with a closing "…"; the cut is logged.

    WHY some creations shorten while a rename or an agent's own create refuses: a refusal
    inside a zip import or a memory batch would leave half of the work done, and an upload
    must not fail over a file name nobody typed as a title.
    """
    if len(title) <= TITLE_MAX:
        return title
    logger.warning("Title shortened on create: %d characters, limit %d", len(title), TITLE_MAX)
    return title[:TITLE_MAX - 1] + "…"
