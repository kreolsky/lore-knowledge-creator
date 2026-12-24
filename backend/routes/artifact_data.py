"""An html page's declared queries, run with the key its editor connected.

Two routes, a member's and a guest's, over one body (see SYSTEM:
page-live-data). Every refusal is `{code, detail}` with a fixed status, never
401, 502 or 503: the app's client signs the viewer out on the first and drops
the body of the other two.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime

import page_connections
import redis_pool
from artifacts import is_artifact_row
from collab.events import merge_live_content
from fastapi import APIRouter, Depends, HTTPException
from page_connections import PageQueryError
from pydantic import ValidationError
from rate_limit import check_page_query_rate_limit
from starlette.responses import Response

from access import require_document_read
from auth import get_current_user
from db import extract_id, fetch_one, get_db
from models import PageQueryRequest, ToolHttpRequest
from routes.public_share import _require_doc
from routes.tool_api.secrets import (
    dial_keyed_target,
    open_keyed_target,
    parse_page_url,
    scrubbed_text,
)

router = APIRouter()
logger = logging.getLogger(__name__)

CACHE_TTL_S = 300
#: A bigger answer is served but not cached: a guest picks the variables, so
#: the number of cached answers is theirs to choose, and Redis is shared.
CACHE_MAX_BYTES = 1024 * 1024
MAX_ANSWER_BYTES = 5 * 1024 * 1024

_STATUS = {
    "bad_query": 422, "not_connected": 409, "key_unavailable": 424,
    "source_error": 424, "too_many": 429,
}
#: What a failed dial means to the viewer, by the status `_dial` raises.
_DIAL_REASON = {504: "timeout", 413: "too_large", 403: "address_refused"}


def _refusal(
    document_id: str, code: str, detail: str, *, secret: str = "", **fields,
) -> HTTPException:
    """The refusal to raise, logged with the document and the key's NAME."""
    logger.info(
        "Request refused: page query document=%s secret=%s code=%s %s",
        document_id, secret or "-", code, fields or "",
    )
    return HTTPException(
        status_code=_STATUS[code], detail={"code": code, "detail": detail, **fields},
    )


async def _page_source(document_id: str) -> str:
    """The text `/a/<id>` serves right now, unflushed edits included."""
    row = await fetch_one("documents", document_id)
    if not row or row.get("deleted_at"):
        raise HTTPException(status_code=404, detail="Document not found")
    if not is_artifact_row(row):
        raise HTTPException(status_code=422, detail="Document is not an html artifact")
    return merge_live_content(row, document_id).get("content") or ""


async def _declared_query_url(document_id: str, body: PageQueryRequest) -> str:
    """The url the page declares for this query, variables filled in.

    # INVARIANT(security): the url is read from the page's own text, never
    # from the request.
    # Why: a guest edits any request in the browser console, so an address
    # taken from the request would open everything the key can read.
    """
    source = await _page_source(document_id)
    try:
        template = page_connections.declared_url(source, body.name)
        return page_connections.fill_variables(template, body.vars)
    except PageQueryError as exc:
        raise _refusal(document_id, "bad_query", str(exc)) from exc


async def _covering_connection(db, document_id: str, url: str) -> dict:
    try:
        parts = parse_page_url(url)
    except HTTPException as exc:
        raise _refusal(document_id, "bad_query", str(exc.detail)) from exc
    for row in await page_connections.list_for_document(db, document_id):
        if page_connections.covers(parse_page_url(row["address"]), parts):
            return row
    raise _refusal(
        document_id, "not_connected", "nobody has connected a key to this address yet",
    )


def _answer(text: str) -> str:
    """The response body: `data` is parsed JSON, or the text when it is not."""
    fetched_at = datetime.now(UTC).isoformat()
    try:
        # allow_nan: Python reads NaN and 1e999, a browser's JSON.parse does not.
        return json.dumps({"data": json.loads(text), "fetchedAt": fetched_at}, allow_nan=False)
    except (ValueError, RecursionError):
        return json.dumps({"data": text, "fetchedAt": fetched_at})


async def _fetch(db, document_id: str, connection: dict, url: str) -> str:
    """Call the source with the connection's key and build the answer."""
    secret = connection["secret_name"]
    try:
        request = ToolHttpRequest(secret=secret, url=url)
    except ValidationError as exc:
        raise _refusal(document_id, "bad_query", "the url is too long or not valid text", secret=secret) from exc
    try:
        target = await open_keyed_target(db, connection["user_id"], secret, url)
    except HTTPException as exc:
        if exc.status_code == 422:
            raise _refusal(document_id, "bad_query", str(exc.detail), secret=secret) from exc
        raise _refusal(
            document_id, "key_unavailable",
            "the key this page uses is deleted, disabled or no longer fits the address",
            secret=secret,
        ) from exc
    if not await check_page_query_rate_limit(document_id):
        raise _refusal(
            document_id, "too_many", "too many requests from this page, try in a minute",
            secret=secret,
        )
    try:
        resp, data, forms = await dial_keyed_target(target, request, max_bytes=MAX_ANSWER_BYTES)
    except HTTPException as exc:
        if exc.status_code == 422:
            raise _refusal(document_id, "bad_query", str(exc.detail), secret=secret) from exc
        raise _refusal(
            document_id, "source_error", "the source did not answer", secret=secret,
            reason=_DIAL_REASON.get(exc.status_code, "unreachable"),
        ) from exc
    if not 200 <= resp.status_code < 300:
        raise _refusal(
            document_id, "source_error", "the source answered with an error",
            secret=secret, status=resp.status_code,
        )
    # INVARIANT(security): the body is scrubbed of the key BEFORE it is parsed,
    # cached or served.
    # Why: a service that echoes the request would hand the key to a guest and
    # to Redis.
    return _answer(scrubbed_text(data, forms))


async def _run_query(document_id: str, body: PageQueryRequest) -> Response:
    """The shared body of both routes; the caller has proved read access."""
    url = await _declared_query_url(document_id, body)
    db = await get_db()
    # The connection is read before the cache: a revoked one stops at once.
    connection = await _covering_connection(db, document_id, url)
    digest = hashlib.sha256(url.encode("utf-8", "surrogatepass")).hexdigest()
    key = f"page_data:{extract_id(connection['id'])}:{digest}"
    redis = await redis_pool.get_redis()
    answer = await redis.get(key)
    if answer is None:
        answer = await _fetch(db, document_id, connection, url)
        if len(answer) <= CACHE_MAX_BYTES:
            await redis.set(key, answer, ex=CACHE_TTL_S)
    return Response(
        content=answer, media_type="application/json",
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/api/documents/{document_id}/data")
async def document_page_data(
    document_id: str, body: PageQueryRequest, user: dict = Depends(get_current_user),
):
    """Run one of the page's declared queries (any project read access)."""
    await require_document_read(document_id, user)
    return await _run_query(document_id, body)


@router.post("/api/public/documents/{document_id}/data")
async def public_document_page_data(document_id: str, body: PageQueryRequest):
    """Run one of a published page's declared queries for a guest, through the
    ONLY public funnel (`_require_doc`)."""
    await _require_doc(document_id)
    return await _run_query(document_id, body)
