"""The task convention's shared pieces: what two or more of the other
files of the package use — the one refusal shape, the small header readers
and the report cap (see SYSTEM: task-convention)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import NoReturn

from fastapi import HTTPException

from db import extract_id
from db.records import SAFE_ID_RE
from mentions import extract_content_edges

#: Cap on each reported list of next_task (invalid / blocked / reserved /
#: in_progress) — the counts carry the full size.
_REPORT_CAP = 20


def _refuse(code: str, detail: str, **extra) -> NoReturn:
    """The ONE refusal shape of the convention: 409 + {code, detail} — a
    project-state conflict (misconfigured schema, contested claim), not a
    malformed request."""
    raise HTTPException(
        status_code=409, detail={"code": code, "detail": detail, **extra},
    )


def row_parent_id(row: dict) -> str | None:
    """The row's parent as a plain id — a fetched row may carry a record
    link, the chain carries plain ids; None at the project root."""
    return extract_id(row.get("parent_id")) or None


def _parse_iso(value) -> datetime | None:
    """An ISO datetime from the grammar's normalized header value, or None.

    A naive datetime is UTC (the grammar's own rule). None for anything the
    caller should not act on: not a string, or unparseable — an unparseable
    `claimed_until` is treated as NOT past (the conservative answer: never
    silently take over a claim we cannot read)."""
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def doc_ref_id(entry) -> str | None:
    """A document reference (a `depends` entry, a persona's `regimes_under`) → a document id: a Lore link (`[t](doc:id)` /
    `[t](id)`, read by the mentions tokenizer) or a bare SAFE_ID_RE id.
    None = unresolvable."""
    if not isinstance(entry, str):
        return None
    entry = entry.strip()
    if not entry:
        return None
    edges = extract_content_edges(entry)
    if edges:
        return edges[0][0]
    if SAFE_ID_RE.match(entry):
        return entry
    return None


def refusal_text(exc: HTTPException) -> str:
    detail = exc.detail
    return detail.get("detail", str(detail)) if isinstance(detail, dict) else str(detail)
