"""What both directions share: filesystem-safe naming, the link regex, the alt-dims suffix and the async regex.sub."""
from __future__ import annotations

import re

_ILLEGAL_FS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_MAX_NAME_LEN = 120


def sanitize_name(title: str) -> str:
    """Filesystem-safe single-line name from a document title."""
    s = _ILLEGAL_FS.sub(" ", title or "")
    s = re.sub(r"\s+", " ", s).strip().strip(".")
    return (s[:_MAX_NAME_LEN] or "Untitled").strip()


# The embed-node grammar lives in markdown_grammar (EMBED_RE); the lookbehind
# below keeps the link pass off image syntax — `![alt](...)` is the embed
# pass's grammar; a plain link never starts with the bang.
_LINK_RE = re.compile(r"(?<!\!)\[([^\]]*)\]\(([^)]+)\)")
_DIMS_RE = re.compile(r"\|\d+x\d+$")


def _strip_dims(alt: str) -> str:
    """Drop the `|WxH` dimension suffix from an image alt (dims do not survive
    a folder layout; the alt text does)."""
    return _DIMS_RE.sub("", alt)


async def _sub_async(pattern: re.Pattern, repl, text: str) -> str:
    """regex.sub with an ASYNC repl — matches are awaited in order. Both users
    (import embeds pull binaries, export embeds resolve rows) must stay
    sequential: concurrent awaits contend on the shared Surreal connection."""
    out: list[str] = []
    pos = 0
    for m in pattern.finditer(text):
        out.append(text[pos:m.start()])
        out.append(await repl(m))
        pos = m.end()
    out.append(text[pos:])
    return "".join(out)
