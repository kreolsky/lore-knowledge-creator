"""The MCP skills extension's request handlers — skills/list, skills/get and the
resources/* reads that serve skill files.

Gate 2 for every method that is not a tool call lives here, with the methods
that run it: `authenticate` reads the Bearer off the handler context's request
and maps a refusal to a JSON-RPC error. server.py's tools/list imports it and
tools/call imports `bearer_token`. see SYSTEM: mcp-gateway.
"""
from __future__ import annotations

from api_key_auth import authenticate_agent_token
from fastapi import HTTPException
from mcp import types
from mcp.server.context import ServerRequestContext
from mcp.shared.exceptions import MCPError

from mcp_gateway.skills import read_skill_file, resolve_mcp_skills

# Every skill answer depends on the key and on live documents: never cached.
_UNCACHED = {"ttlMs": 0, "cacheScope": "private"}


class SkillsListParams(types.RequestParams):
    cursor: str | None = None


class SkillsGetParams(types.RequestParams):
    uri: str


def bearer_token(request) -> str:
    """Read the Bearer token off the handler context's HTTP request. The ASGI
    gate (1) already rejected missing/malformed headers, so this is the same
    defensive mirror _call_tool has always had. A context with no request (a
    non-HTTP transport) raises the same 401 as a malformed header, so every
    caller has exactly ONE failure type to handle."""
    auth = request.headers.get("authorization", "") if request is not None else ""
    if not auth.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization")
    return auth[len("Bearer "):]


def _jsonrpc_error(exc: HTTPException) -> MCPError:
    """An HTTPException from the listing's auth → a JSON-RPC error the client
    can read: message = the HTTP detail, data.status_code = the HTTP status.
    Raised as MCPError because the lowlevel server maps exactly that to a
    JSON-RPC error response (a bare exception would collapse to code 0 with a
    str() message and lose the structure)."""
    return MCPError(
        code=-32000,
        message=str(exc.detail),
        data={"status_code": exc.status_code},
    )


async def authenticate(ctx: ServerRequestContext) -> dict:
    """Gate 2 of a method that is not a tool call: the key context, or a JSON-RPC
    error carrying the refusal."""
    try:
        return await authenticate_agent_token(bearer_token(ctx.request))
    except HTTPException as exc:
        raise _jsonrpc_error(exc) from exc


def _unknown_uri(uri: str) -> MCPError:
    """WHY one answer for "does not exist" and "this key may not see it": a second
    one would tell a key which skills the project has."""
    return MCPError(code=types.INVALID_PARAMS, message="Unknown skill or file", data={"uri": uri})


async def list_skills(ctx: ServerRequestContext, _params: SkillsListParams) -> dict:
    skills = await resolve_mcp_skills(await authenticate(ctx))
    return {"resultType": "complete", "skills": [s.entry() for s in skills.values()], **_UNCACHED}


async def get_skill(ctx: ServerRequestContext, params: SkillsGetParams) -> dict:
    skills = await resolve_mcp_skills(await authenticate(ctx))
    skill = next((s for s in skills.values() if s.uri() == params.uri), None)
    if skill is None:
        raise _unknown_uri(params.uri)
    return {"resultType": "complete", "skill": skill.entry(), **_UNCACHED}


async def list_resources(
    ctx: ServerRequestContext, _params: types.PaginatedRequestParams | None,
) -> types.ListResourcesResult:
    """Empty: skill files are listed in their skill's manifest."""
    await authenticate(ctx)
    return types.ListResourcesResult(resources=[], ttl_ms=0, cache_scope="private")


async def read_resource(
    ctx: ServerRequestContext, params: types.ReadResourceRequestParams,
) -> types.ReadResourceResult:
    uri = str(params.uri)
    text = await read_skill_file(await authenticate(ctx), uri)
    if text is None:
        raise _unknown_uri(uri)
    mime = "text/markdown" if uri.endswith(".md") else "text/plain"
    return types.ReadResourceResult(
        contents=[types.TextResourceContents(uri=uri, mimeType=mime, text=text)],
        ttl_ms=0, cache_scope="private",
    )


__all__ = [
    "SkillsGetParams", "SkillsListParams", "authenticate", "bearer_token",
    "get_skill", "list_resources", "list_skills", "read_resource",
]
