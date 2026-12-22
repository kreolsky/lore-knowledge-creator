"""MCP get_file + get_artifact_source — signed-URL transport for a node's stored
file bytes and an html page's whole source (download).

# D4: the byte channel is symmetric — attach_file
# mints an upload URL, get_file mints a download URL. The tool mints a short-lived
# JWT binding exactly one ref_id; an UNAUTHENTICATED route then serves the bytes by
# token. This is the only route that serves bytes without a session.

# INVARIANT(security): the token authorizes exactly one ref_id and expires; it is
# Why: not a session and grants nothing else. The TTL, the single-ref_id binding, and
# the `exp` requirement (options={"require": ["exp"]}, mirroring auth.py:120) are
# what keep it from becoming a general file oracle — none of the three is optional.

The mint runs at tool-call time (under per-call Bearer auth, AFTER
resolve_reference_file verified the agent key's project owns the ref), so a bad
ref_id 404s immediately rather than minting a dead URL. The serve route re-resolves
the file by ref_id alone (project_id=None — the token already bound authorization),
which still enforces is_reference + containment + exists.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt
import settings
from fastapi import HTTPException

from config import ALGORITHM, SECRET_KEY


async def mint_download_token(ref_id: str) -> tuple[str, str]:
    """Mint a short-lived JWT binding exactly one ref_id. Returns (token, iso_expires).

    Signed with the existing SECRET_KEY + ALGORITHM (same pair as the session
    cookie in auth.py) — no new key material, no new table, no persisted row. The
    token carries ONLY kind + ref_id + exp; it grants nothing else and cannot be
    widened (a project_id claim would be redundant — the mint already verified
    ownership).

    TTL is read at call time through settings (row → env → default) so a
    settings PUT (e.g. shortening it) reaches the next minted URL.
    """
    ttl = await settings.get("MCP_DOWNLOAD_TOKEN_TTL_S")
    now = datetime.now(timezone.utc)
    exp = now + timedelta(seconds=ttl)
    token = jwt.encode(
        {"kind": "mcp_download", "ref_id": ref_id, "exp": exp, "iat": now},
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    return token, exp.isoformat()


def verify_download_token(token: str) -> str:
    """Verify a download token, returning the bound ref_id. Raises 403 on any
    failure (expired, tampered, missing exp, wrong kind, wrong shape) — uniform
    403 so a probe learns only "not valid", never which check failed."""
    try:
        payload = jwt.decode(
            token, SECRET_KEY, algorithms=[ALGORITHM],
            options={"require": ["exp"]},
        )
    except jwt.PyJWTError:
        raise HTTPException(status_code=403, detail="Download link invalid or expired")
    # INVARIANT(security): reject any token whose kind is not mcp_download.
    # Why: token-type separation must rest on an explicit claim, not on the
    # absence of a ref_id in sibling tokens — upload and staged-download tokens
    # are signed with the SAME key (mirrors upload.py's verify_upload_token and
    # staging.py's staged kind check).
    if payload.get("kind") != "mcp_download":
        raise HTTPException(status_code=403, detail="Download link invalid or expired")
    ref_id = payload.get("ref_id")
    if not isinstance(ref_id, str) or not ref_id:
        raise HTTPException(status_code=403, detail="Download link invalid or expired")
    return ref_id


_ARTIFACT_SOURCE_KIND = "mcp_artifact_source"
_SOURCE_INVALID = "Source link invalid or expired"


async def mint_artifact_source_token(document_id: str, sha256: str) -> tuple[str, str]:
    """Mint a short-lived JWT binding one html page AND the sha256 of the
    source the mint saw. Returns (token, iso_expires).

    The serve route answers the live source only while it still hashes to
    `sha256` — the URL delivers exactly the bytes the tool call promised, or a
    named 409, never a newer body under the old hash. TTL as mint_download_token.
    """
    ttl = await settings.get("MCP_DOWNLOAD_TOKEN_TTL_S")
    now = datetime.now(timezone.utc)
    exp = now + timedelta(seconds=ttl)
    token = jwt.encode(
        {"kind": _ARTIFACT_SOURCE_KIND, "document_id": document_id,
         "sha256": sha256, "exp": exp, "iat": now},
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    return token, exp.isoformat()


def verify_artifact_source_token(token: str) -> tuple[str, str]:
    """Verify a page-source token → (document_id, sha256). Uniform 403 on any
    failure, like verify_download_token."""
    try:
        payload = jwt.decode(
            token, SECRET_KEY, algorithms=[ALGORITHM],
            options={"require": ["exp"]},
        )
    except jwt.PyJWTError:
        raise HTTPException(status_code=403, detail=_SOURCE_INVALID)
    # INVARIANT(security): reject any token whose kind is not mcp_artifact_source.
    # Why: every MCP byte token is signed with the SAME key — a get_file token
    # must never read a page source here, nor a source token a stored file there.
    if payload.get("kind") != _ARTIFACT_SOURCE_KIND:
        raise HTTPException(status_code=403, detail=_SOURCE_INVALID)
    document_id, sha256 = payload.get("document_id"), payload.get("sha256")
    if not (isinstance(document_id, str) and document_id
            and isinstance(sha256, str) and sha256):
        raise HTTPException(status_code=403, detail=_SOURCE_INVALID)
    return document_id, sha256


__all__ = [
    "mint_artifact_source_token", "mint_download_token",
    "verify_artifact_source_token", "verify_download_token",
]
