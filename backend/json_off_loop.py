"""JSON for multi-megabyte chat payloads, parsed and built off the event loop.

# ARCH: a chat's agent log runs to tens of MB, and the web process has ONE event
# loop for every signed-in user. FastAPI's own path (jsonable_encoder + one
# json.dumps) holds it for the whole encode, so the routes that carry a
# timeline return `json_response` and the driver fetchers read with `read_json`.
#
# WHY a thread alone is not enough: json's C code never releases the GIL inside
# one call, so a single big loads/dumps in a thread still freezes the loop for
# its whole length. Both helpers keep giving the interpreter a point to switch
# at: the parse through a Python-level hook per object, the dump by encoding
# the payload in pieces.
"""
import asyncio
import json
from datetime import datetime
from typing import Any

import httpx
from fastapi import Response

# Container levels the dump walks itself; what lies deeper is one C call. Deep
# enough to reach a single frame in the sessions list's piggyback
# (active_messages → messages → row → frames → frame).
_SPLIT_LEVELS = 5


def _same(obj: dict) -> dict:
    return obj


def _default(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"{type(value).__name__} is not JSON serializable")


_encode = json.JSONEncoder(
    ensure_ascii=False, allow_nan=False, separators=(",", ":"), default=_default,
).encode


def _dump(value: Any, levels: int = _SPLIT_LEVELS) -> str:
    if levels and isinstance(value, dict):
        return "{" + ",".join(
            f"{_encode(k)}:{_dump(v, levels - 1)}" for k, v in value.items()) + "}"
    if levels and isinstance(value, list):
        return "[" + ",".join(_dump(v, levels - 1) for v in value) + "]"
    return _encode(value)


async def read_json(resp: httpx.Response) -> Any:
    """The response's parsed body."""
    return await asyncio.to_thread(resp.json, object_hook=_same)


async def json_response(payload: dict) -> Response:
    """`payload` (str-keyed, JSON values and datetimes) as a ready JSON response."""
    body = await asyncio.to_thread(lambda: _dump(payload).encode("utf-8"))
    return Response(body, media_type="application/json")
