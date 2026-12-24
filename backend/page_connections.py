"""# SYSTEM: page-live-data — an html page loads outside API data with a connected key.

The page declares its queries in its own source; a viewer's browser sends only a
query's name and variables (routes/artifact_data.py), and the server calls the
API with the key of the person who connected the address
(routes/tool_api/page_data.py). This module holds the rows of
`page_connections`, the address check, and the queries block of a page.
"""
from __future__ import annotations

import json
import re
import uuid
from urllib.parse import parse_qsl, quote

import user_secrets
from surrealdb import AsyncSurreal

from db import extract_id

_BLOCK_TYPE = "application/lore-queries"
#: How far back from the type attribute its `<script` tag may start.
_TAG_WINDOW = 200
_VAR_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
MAX_VAR_CHARS = 200

#: (scheme, host, port, path+query) — what routes/tool_api/secrets parses a url into.
UrlParts = tuple[str, str, int | None, str]


class PageQueryError(ValueError):
    """The page's declaration or the viewer's variables cannot make a url."""


# ─── The queries block ────────────────────────────────────────────────────────


def _queries_block(source: str) -> str | None:
    """The text of the page's first queries block. Plain searches, no pattern:
    a page is up to several MB of someone's text, and this runs per query."""
    at = source.find(_BLOCK_TYPE)
    while at != -1:
        tag = source.rfind("<", max(0, at - _TAG_WINDOW), at)
        if tag != -1 and source[tag:tag + 7].lower() == "<script":
            start = source.find(">", at)
            end = source.find("</script", start)
            return source[start + 1:end] if start != -1 and end != -1 else None
        at = source.find(_BLOCK_TYPE, at + 1)
    return None


def declared_url(source: str, name: str) -> str:
    """The url template the page declares under `name`."""
    block = _queries_block(source)
    if block is None:
        raise PageQueryError(f"the page has no <script type=\"{_BLOCK_TYPE}\"> block")
    try:
        queries = json.loads(block)
    except (ValueError, RecursionError) as exc:
        raise PageQueryError("the page's queries block is not valid JSON") from exc
    query = queries.get(name) if isinstance(queries, dict) else None
    url = query.get("url") if isinstance(query, dict) else None
    if not isinstance(url, str):
        raise PageQueryError("the page declares no query with this name and a url")
    return url


def has_variable(url: str) -> bool:
    return _VAR_RE.search(url) is not None


def fill_variables(template: str, variables: dict[str, object]) -> str:
    """The template with every `{var}` replaced by its url-encoded value.

    # INVARIANT(security): a variable stands only as a whole query-parameter
    # value, and its value is percent-encoded with no safe characters.
    # Why: the values come from any viewer, a guest included — one that could
    # reach the path or add a parameter would choose what the key reads.
    """
    base, sep, query = template.partition("?")
    if has_variable(base):
        raise PageQueryError("a variable may stand only as a whole query-parameter value")
    used: set[str] = set()
    pieces = []
    for piece in query.split("&") if sep else []:
        key, eq, value = piece.partition("=")
        whole = _VAR_RE.fullmatch(value)
        if whole is None:
            if has_variable(piece):
                raise PageQueryError(
                    "a variable may stand only as a whole query-parameter value")
            pieces.append(piece)
            continue
        if has_variable(key):
            raise PageQueryError("a variable may stand only as a whole query-parameter value")
        pieces.append(f"{key}{eq}{_encoded_value(whole[1], variables)}")
        used.add(whole[1])
    if set(variables) - used:
        raise PageQueryError("the query was sent a variable it does not declare")
    return base + sep + "&".join(pieces)


def _encoded_value(name: str, variables: dict[str, object]) -> str:
    value = variables.get(name)
    if not isinstance(value, str) or len(value) > MAX_VAR_CHARS:
        raise PageQueryError(
            f"the variable {name!r} must be a string of at most {MAX_VAR_CHARS} characters")
    try:
        return quote(value, safe="")
    except UnicodeEncodeError as exc:  # a lone surrogate from JSON
        raise PageQueryError(f"the variable {name!r} is not valid text") from exc


# ─── The address check ────────────────────────────────────────────────────────


def _params(query: str) -> list[tuple[str, str]]:
    return parse_qsl(query, keep_blank_values=True)


def has_repeated_parameter(address: UrlParts) -> bool:
    """An address naming one parameter twice could never cover a url."""
    names = [k for k, _ in _params(address[3].partition("?")[2])]
    return len(names) != len(set(names))


def covers(address: UrlParts, url: UrlParts) -> bool:
    """Is `url` inside the connected `address`?

    # INVARIANT(security): same scheme, host and port; same path or a `/` child;
    # every address parameter in the url exactly once with the same value.
    # Why: the approval card named this address and nothing else, and a page's
    # editor writes the url. A doubled parameter could be the copy the service
    # reads; `;` counts as a separator too, because some services split on it.
    # Both paths have passed the dot-segment gate (parse_page_url).
    """
    if address[:3] != url[:3]:
        return False
    fixed_path, _, fixed_query = address[3].partition("?")
    path, _, query = url[3].partition("?")
    if path != fixed_path and not path.startswith(fixed_path.rstrip("/") + "/"):
        return False
    params = _params(query)
    names = [k for k, _ in _params(query.replace(";", "&"))]
    return all(
        names.count(key) == 1 and (key, value) in params
        for key, value in _params(fixed_query)
    )


# ─── Rows ─────────────────────────────────────────────────────────────────────


async def list_for_document(db: AsyncSurreal, document_id: str) -> list[dict]:
    """The page's connections, earliest first.

    # INVARIANT(security): when several cover one url the EARLIEST is used, and
    # its unavailable key refuses the query, never passing to a later one.
    # Why: a source someone connected stays on their key — a later, wider or
    # narrower connection must not take it over.
    """
    rows = await db.query(
        "SELECT * FROM page_connections WHERE document_id = $did",
        {"did": document_id},
    )
    return sorted(rows or [], key=lambda r: (r["created_at"], str(extract_id(r["id"]))))


async def create(
    db: AsyncSurreal, document_id: str, user_id: str, secret_name: str, address: str,
) -> bool:
    """Insert one connection; False when the page already has this address."""
    try:
        await db.query(
            "CREATE type::record('page_connections', $id) CONTENT $data",
            {"id": uuid.uuid4().hex, "data": {
                "document_id": document_id, "user_id": user_id,
                "secret_name": secret_name, "address": address,
            }},
        )
    except Exception as exc:  # noqa: BLE001 — two people approving one address at once
        if not user_secrets.is_unique_violation(exc):
            raise
        return False
    return True


async def list_for_user(db: AsyncSurreal, user_id: str) -> list[dict]:
    rows = await db.query(
        "SELECT * FROM page_connections WHERE user_id = $uid ORDER BY created_at",
        {"uid": user_id},
    )
    return list(rows or [])


async def delete_own(db: AsyncSurreal, user_id: str, connection_id: str) -> bool:
    """Disconnect one of the user's OWN connections; False when it is not theirs."""
    rows = await db.query(
        "DELETE page_connections WHERE id = type::record('page_connections', $id) "
        "AND user_id = $uid RETURN BEFORE",
        {"id": connection_id, "uid": user_id},
    )
    return bool(rows)


async def delete_for_secret(db: AsyncSurreal, user_id: str, secret_name: str) -> None:
    await db.query(
        "DELETE page_connections WHERE user_id = $uid AND secret_name = $name",
        {"uid": user_id, "name": secret_name},
    )


async def delete_for_user(db: AsyncSurreal, user_id: str) -> None:
    await db.query("DELETE page_connections WHERE user_id = $uid", {"uid": user_id})
