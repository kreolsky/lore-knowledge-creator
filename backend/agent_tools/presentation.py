"""A tool's own presentation of its result — what the chat chip shows in human terms.

# SYSTEM: tool-presentation — a Tool-API handler MAY add a top-level
# `presentation` key to its JSON response: a one-line summary plus the labelled
# rows and paragraphs the chat chip draws INSTEAD of the call's args gist. A
# tool that adds none keeps the generic chip; tools move here one at a time.

# ARCH: the card is produced by the tool's OWN handler, where the data and the
# titles already are — never derived in the driver or the browser from the
# tool's name. The driver strips the key out of the text the model reads and
# publishes it as the tool result's presentation meta; the browser draws the
# card and keeps that text as the chip's raw-result disclosure. One generic
# path on each side of the seam, zero branches on a tool name (a
# name-dispatched chip layer was tried and deleted: it drifted across three
# sites in two processes and replaced what the tool actually said).

The shape is a closed vocabulary:
  card  = {"card": "lore", "summary": str, "blocks": [Block, ...]}
  Block = {"type": "text", "text": str, "ref": Ref | None}
        — a paragraph, under an optional linked heading;
  Block = {"type": "ref", "label": str, "ref": Ref | None}
        — a labelled row; a None ref renders as a dash.
  Ref   = {"id": str, "title": str} — a document and its title as read NOW.

# INVARIANT(security): a Ref is read only through `doc_refs`, scoped to ONE
# project.
# Why: a tool may hand over model-supplied ids, and an unscoped read would
# print another project's document title in a chip.
"""
from __future__ import annotations

LORE_CARD = "lore"


async def doc_refs(
    db, project_id: str, ids: list[str], *, with_content: bool = False,
) -> dict[str, dict]:
    """`{id: {"id", "title"}}` for the LIVE documents of `project_id` among
    `ids` — one project-scoped read. An id that is deleted, retired or foreign
    is simply absent, so the caller renders it as no ref. `with_content` adds
    each row's `content` beside the title: a fact's content IS its text, read
    in this same query instead of a second one (the builders keep it out of
    the card's Ref)."""
    unique = list(dict.fromkeys(ids))
    if not unique:
        return {}
    rows = await db.query(
        "SELECT meta::id(id) AS id, title" + (", content" if with_content else "")
        + " FROM $ids.map(|$x| type::record('documents', $x)) WHERE project_id = $pid "
        "AND deleted_at IS NONE",
        {"pid": project_id, "ids": [i for i in unique if i]},
    ) or []
    refs: dict[str, dict] = {}
    for row in rows:
        ref = {"id": row["id"], "title": row["title"]}
        if with_content:
            ref["content"] = row.get("content") or ""
        refs[ref["id"]] = ref
    return refs


def _ref(ref: dict | None) -> dict | None:
    """A card's Ref is exactly `{id, title}` — whatever else the read carried
    (a fact's `content`) stays out of the card. The builders are the one door
    into the vocabulary above."""
    return None if ref is None else {"id": ref["id"], "title": ref["title"]}


def text_block(text: str, ref: dict | None) -> dict:
    """A paragraph, under an optional linked heading."""
    return {"type": "text", "text": text, "ref": _ref(ref)}


def ref_block(label: str, ref: dict | None) -> dict:
    """A labelled row; `ref=None` renders as a dash."""
    return {"type": "ref", "label": label, "ref": _ref(ref)}


def card(summary: str, blocks: list[dict]) -> dict:
    """A response's `presentation` value."""
    return {"card": LORE_CARD, "summary": summary, "blocks": blocks}
