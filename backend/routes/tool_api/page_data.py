"""Tool-API — connect_page_data: an html page gets the user's key for an address
(see SYSTEM: page-live-data).

The second half of the secrets domain: it spends nothing, it records that a
page may ask for data with the caller's own key.
"""
import logging

import page_connections
from agent.context import get_agent_context
from artifacts import is_artifact_row
from fastapi import Body, Depends, HTTPException

from db import get_db
from models import PageDataSource, ToolConnectPageData
from routes.tool_api._common import _refuse_unconfirmable
from routes.tool_api.secrets import (
    _require_console_key,
    open_keyed_target,
    parse_page_url,
)
from routes.tool_api_telemetry import track_agent_tool
from scope import gate_mutation_target

logger = logging.getLogger(__name__)


async def _require_connectable(db, user_id: str, source: PageDataSource) -> None:
    """The refusals of one source: its address, then the key and its hosts."""
    address = parse_page_url(source.address)
    if page_connections.has_variable(source.address):
        raise HTTPException(
            status_code=422,
            detail="an address has no variables: give the fixed part of the url",
        )
    if page_connections.has_repeated_parameter(address):
        raise HTTPException(
            status_code=422, detail="the address names one query parameter twice",
        )
    await open_keyed_target(db, user_id, source.secret, source.address)


async def _new_sources(
    db, document_id: str, sources: list[PageDataSource],
) -> list[PageDataSource]:
    """The sources no connection of the page — nor an earlier one of this call
    — covers.

    # INVARIANT(security): a covered address is left as it is, whoever asks.
    # Why: the source stays on the key of the person who connected it; only
    # that person disconnects it.
    """
    covered = [
        parse_page_url(row["address"])
        for row in await page_connections.list_for_document(db, document_id)
    ]
    fresh = []
    for source in sources:
        address = parse_page_url(source.address)
        if any(page_connections.covers(c, address) for c in covered):
            continue
        covered.append(address)
        fresh.append(source)
    return fresh


@track_agent_tool("connect_page_data")
async def tool_connect_page_data(
    body: ToolConnectPageData = Body(...),
    ctx: dict = Depends(get_agent_context),
):
    """Let an html page load data from outside addresses with the caller's OWN
    keys. One approval card carries every new source; none new, no card.

    # INVARIANT(security): it applies ONLY on this call's own approval — auto
    # mode and "allow in this chat" do not skip the card.
    # Why: one click opens data to everyone who can open the page, guests
    # included, for as long as the connection stands.
    """
    _require_console_key(ctx)
    target, _ = await gate_mutation_target(
        user=ctx["user"], doc_id=body.document_id, project_id=ctx["project_id"],
        scope_root=ctx.get("scope_root"),
    )
    if not is_artifact_row(target):
        raise HTTPException(
            status_code=422, detail="only an html page can load outside data",
        )
    db = await get_db()
    for source in body.sources:
        await _require_connectable(db, ctx["user_id"], source)
    fresh = await _new_sources(db, body.document_id, body.sources)
    if not fresh:
        return {"status": "already_connected"}
    if ctx.get("verdict") != "allowed-once":
        logger.info(
            "connect_page_data asks the user document=%s call=%s",
            body.document_id, ctx.get("call_id"),
        )
        _refuse_unconfirmable("connect_page_data")
    connected = [
        s.address for s in fresh
        if await page_connections.create(
            db, body.document_id, ctx["user_id"], s.secret, s.address,
        )
    ]
    logger.info(
        "page data connected document=%s user=%s secrets=%s",
        body.document_id, ctx["user_id"], sorted({s.secret for s in fresh}),
    )
    return {"status": "connected", "connected": connected}
