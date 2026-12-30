"""Tool-API — personal secrets: list_secrets + http_request (SYSTEM: user-secrets).

The agent-facing half of the vault (backend/user_secrets.py holds the rows):
`list_secrets` shows the caller's enabled rows (name/description/hosts and the
`hidden_base_path` flag — never a value, never the path); `http_request` spends
one row against a host it is BOUND to, putting the row's hidden base path in
front of the path the model wrote. The plaintext — the value and the base
path — exists only between `open_parts` and the outbound request here, and
everything the call returns — status text, headers, body, error text — is
scrubbed of both and their common encodings before anything else sees it.

# ARCH (dsh comparison, recorded per the rented-brain rule): dsh ships no
# per-user credential vault and no egress-guarded fetch — `vendor/dsh/`
# web_search/fetch machinery is provider-side, so a Lore layer is justified by
# naming what dsh cannot state: host-bound personal keys owned by a Lore user,
# spent under Lore's key policy with the value never entering the harness
# stream.

# ARCH: this domain is console-key-gated (`_require_console_key`, the sandbox
# predicate) — internal whole-project keys only, so external MCP clients and
# subtree-scoped keys never reach the user's personal keys. No project-access
# check rides on top: the call spends the CALLER's own stored key, not a
# project resource, and the console key already names the in-app agent.
# sandbox.{files,transport} are imported at MODULE level here (not lazily like
# skills/imports do): they are leaves of this package's graph (access +
# settings + fastapi), the lazy form was only the cross-domain courtesy, and
# the import-shape ratchet prices every in-function import.
"""

import asyncio
import base64
import json
import logging
import mimetypes
import posixpath
import re
import uuid
from dataclasses import dataclass
from urllib.parse import (
    SplitResult,
    parse_qsl,
    quote,
    quote_plus,
    unquote,
    urlencode,
    urlsplit,
)

import egress_guard
import http_clients
import httpx
import user_secrets
from agent.context import get_agent_context
from fastapi import Body, Depends, HTTPException

from db import get_db
from models import ToolApply, ToolHttpRequest, ToolListSecrets
from routes.tool_api._common import _refuse_unconfirmable
from routes.tool_api.sandbox.files import (
    _require_console_key as _gate_console_key,
)
from routes.tool_api.sandbox.files import read_workspace_file, write_workspace_file
from routes.tool_api.sandbox.transport import (
    MAX_OUTPUT_CHARS,
    _require_sandbox_configured,
)
from routes.tool_api_telemetry import track_agent_tool

logger = logging.getLogger(__name__)

#: One exchange's whole-life budget: resolve, connect, send, read to the end.
REQUEST_TIMEOUT_S = 30
#: The same budget when the call carries a file: a service may work on it for
#: minutes (transcription). WHY 240: a turn silent for TURN_PROGRESS_GRACE_S
#: (300 s) is stopped, and the sandbox read is spent before this clock starts.
UPLOAD_TIMEOUT_S = 240
#: Agent-supplied request body ceiling (utf-8 bytes).
MAX_REQUEST_BODY_BYTES = 1024 * 1024
#: Sandbox file sent as a multipart part — held in memory for one call.
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
#: The port a URL without one dials, per scheme.
_DEFAULT_PORTS = {"https": 443, "http": 80}
# WHY: the slim backend image has no /etc/mime.types and Python's built-in
# table lacks ebook types — an EPUB would go out as application/octet-stream,
# which a library service may refuse to classify.
for _ctype, _ext in (
    ("application/epub+zip", ".epub"), ("application/x-fictionbook+xml", ".fb2"),
    ("application/x-mobipocket-ebook", ".mobi"), ("application/vnd.amazon.ebook", ".azw3"),
    ("application/vnd.comicbook+zip", ".cbz"),
):
    mimetypes.add_type(_ctype, _ext)
#: Response download ceiling. Over it is a 413, not a truncated read: a
#: half-open 20 MB stream is not a result an agent can use.
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024
#: Methods that only READ the bound host — they run without an ask.
_SILENT_METHODS = frozenset({"GET", "HEAD"})
#: Header names the agent can never set: the dial's Host and the credential
#: header are server-owned; length and framing are httpx's; accept-encoding
#: because a coding httpx cannot decode would carry a reflected value past the
#: scrub; the method overrides because they turn a silent GET into a write; the
#: URL overrides because a service honouring them answers for a path outside
#: the hidden base path.
_AGENT_FORBIDDEN_HEADERS = frozenset({
    "host", "authorization", "content-length", "transfer-encoding",
    "accept-encoding", "x-http-method-override", "x-http-method",
    "x-method-override", "x-original-url", "x-rewrite-url",
})


def _require_console_key(ctx: dict) -> None:
    """The pack's ONE principal gate — the sandbox predicate, reached through
    its single home so the two surfaces cannot drift.

    # INVARIANT(security): `http_request`/`list_secrets` execute ONLY for the
    # internal whole-project key (internal=True, scope_root=='').
    # Why: this excludes external mcp-gateway keys (a third-party MCP client
    # must never spend the user's personal keys) and user-minted subtree-scoped
    # keys (a key deliberately narrowed to one tree must not silently widen
    # into the owner's credential vault).
    """
    _gate_console_key(ctx)


# ─── list_secrets ─────────────────────────────────────────────────────────────


@track_agent_tool("list_secrets")
async def tool_list_secrets(
    body: ToolListSecrets = Body(default_factory=ToolListSecrets),
    ctx: dict = Depends(get_agent_context),
):
    """The caller's enabled personal keys as {name, description, hosts,
    hidden_base_path} — the model-facing catalog `http_request` spends from.
    The value and the base path are structurally absent: they never leave the
    Fernet ciphertext and this domain's dial; the flag only says the model
    must write its URL without the hidden part."""
    _require_console_key(ctx)
    db = await get_db()
    rows = await user_secrets.list_rows(db, ctx["user_id"])
    return {"secrets": [
        {
            "name": r.get("name"),
            "description": r.get("description") or "",
            "hosts": list(r.get("hosts") or []),
            "hidden_base_path": user_secrets.has_base_path(r),
        }
        for r in rows if r.get("enabled")
    ]}


# ─── http_request: the pieces ─────────────────────────────────────────────────


def _with_json_slashes(forms: list[str]) -> list[str]:
    """The forms, and each again with the `\\/` some JSON writers put for `/`.
    Every encoding needs it: base64 has a `/` of its own."""
    return [*forms, *(f.replace("/", "\\/") for f in forms if "/" in f)]


def _spellings(secret: str) -> list[str]:
    """The encodings a reflection could carry ONE string in: raw, both base64
    alphabets, and the url-encoded variants (with and without reserved chars,
    upper- and lower-case percent hex)."""
    raw_b = secret.encode("utf-8")
    encoded = [quote(secret), quote(secret, safe=""), quote_plus(secret)]
    return [
        secret,
        base64.b64encode(raw_b).decode(),
        base64.urlsafe_b64encode(raw_b).decode(),
        *encoded,
        *(re.sub(r"%[0-9A-F]{2}", lambda m: m[0].lower(), e) for e in encoded),
    ]


def _scrub_forms(value: str, base_path: str) -> list[str]:
    """The forms every served byte and error text is scrubbed of, longest
    first so `/p/login` becomes `[secret]/login` and never `/[secret]/login`,
    and a value that is a piece of the path never leaves the rest of it. The
    path goes without its trailing slash (the model's own part stays visible
    after `[secret]`), and again without the leading one — a framework echoes
    a path parameter that way. As saved it adds base64 alone: that encoding
    of a longer string starts with the path's own only at some lengths."""
    forms = _spellings(value) if value else []
    for saved in filter(None, (base_path, base_path.lstrip("/"))):
        forms += _spellings(saved.rstrip("/"))
        raw_b = saved.encode("utf-8")
        forms += [base64.b64encode(raw_b).decode(), base64.urlsafe_b64encode(raw_b).decode()]
    return sorted(dict.fromkeys(_with_json_slashes(forms)), key=len, reverse=True)


def _scrub(text: str, forms: list[str]) -> str:
    for f in forms:
        text = text.replace(f, "[secret]")
    return text


def _scrub_bytes(data: bytes, forms: list[str]) -> bytes:
    for f in forms:
        data = data.replace(f.encode("utf-8"), b"[secret]")
    return data


#: One JSON escape: `\u00XX` of a printable ASCII character, or any other pair.
_JSON_ESCAPE_RE = re.compile(r"\\(?:u00([2-7][0-9a-fA-F])|.)", re.DOTALL)


def _plain_escape(match: re.Match) -> str:
    """The character an escape stands for, in the one form json.dumps writes."""
    return json.dumps(chr(int(match[1], 16)))[1:-1] if match[1] else match[0]


def scrubbed_text(data: bytes, forms: list[str]) -> str:
    """The body of a page query's answer without the key. The caller parses it,
    so `\\u00XX` escapes are unfolded first (a framework may write `&` or `-`
    of an echoed key that way, and the parse would put it back together), and
    the key's own quotes and backslashes are matched as JSON writes them."""
    text = _scrub_bytes(data, forms).decode("utf-8-sig", errors="replace")
    if "\\u00" in text:
        text = _JSON_ESCAPE_RE.sub(_plain_escape, text)
    escaped = _with_json_slashes([json.dumps(f)[1:-1] for f in forms])
    return _scrub(text, sorted({*forms, *escaped}, key=len, reverse=True))


def _require_under_base(path: str) -> None:
    """Refuse the model's own path when one of its segments could climb.

    # INVARIANT(security): the dialled path is always under the base path.
    # Why: httpx folds `/base/../x` into `/x` and sends `%2e%2e`, `..%2F` and
    # `..\\` untouched, and a service may unfold them after us — a dot segment
    # in the model's path would leave the base. A NUL, a control or a
    # non-ASCII byte is refused too: an overlong UTF-8 dot (`%c0%ae`) or a
    # segment a server truncates at `%00` unfolds into a climb after us. Only
    # with a base path: a key without one already reaches any path of its host.
    """
    head = path.partition("?")[0]
    while True:  # percent-decode until it stops changing (`%252e` → `%2e` → `.`)
        decoded = unquote(head)
        if decoded == head:
            break
        head = decoded
    # A backslash, `?` and `#` split too (a service may read them as
    # separators), and a segment ends at `;` (path parameters). The detail
    # never quotes the path.
    if any(not " " <= ch < "\x7f" for ch in head):
        raise HTTPException(
            status_code=422,
            detail="the URL path cannot contain `.` or `..` segments, "
                   "NUL, control or non-ASCII bytes",
        )
    for segment in re.split(r"[/\\?#]", head):
        if segment.split(";", 1)[0] in (".", ".."):
            raise HTTPException(
                status_code=422,
                detail="the URL path cannot contain `.` or `..` segments",
            )


def _target_port(parts: SplitResult, scheme: str) -> int | None:
    """The URL's port as the binding sees it: None for https without one,
    80 for http without one."""
    try:
        # None when absent; the https default 443 folds in host_key. `.port`
        # RAISES on an out-of-range port — that is URL shape, so it maps to
        # the same 422, never an unhandled 500 on an agent-crafted URL.
        port = parts.port
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail=f"invalid URL port: {exc}",
        ) from exc
    if port is None and scheme == "http":
        port = _DEFAULT_PORTS["http"]
    if scheme == "http" and port == _DEFAULT_PORTS["https"]:
        # WHY: host_key folds :443 into the bare (https) binding — http on 443
        # would send that key in cleartext.
        raise HTTPException(
            status_code=422, detail="port 443 is TLS's port; use https://",
        )
    return port


def _parse_target_url(
    url: str, base_path: str = "",
) -> tuple[str, str, int | None, str]:
    """(scheme, host, port, path+query) of the agent's URL, after the shape
    gates — with a base path, a path that stays under it is one of them.

    # INVARIANT(security): https or http (port always named), no userinfo, a real host — checked BEFORE the binding.
    # Why: a bare host binding means 443, so a key saved for a host's https
    # must not leave over its plain http (which `_exchange` lets reach only an
    # OUTBOUND_ALLOW_CIDRS address); userinfo (`https://k@host/`) is a second
    # credential channel the handler does not own.
    """
    try:
        parts = urlsplit(url.strip())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"invalid URL: {exc}") from exc
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        raise HTTPException(
            status_code=422, detail="only https:// (or LAN http://) URLs are supported",
        )
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise HTTPException(status_code=422, detail="the URL has no host")
    if parts.username or parts.password:
        raise HTTPException(
            status_code=422,
            detail="userinfo in the URL is not supported (the credential "
                   "header is injected server-side)",
        )
    port = _target_port(parts, scheme)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    if base_path:
        _require_under_base(path)
    return scheme, host, port, path


def parse_page_url(url: str) -> tuple[str, str, int | None, str]:
    """An address or a query url of a live page (SYSTEM: page-live-data), after
    the shape gates and the dot-segment gate — with or without a base path,
    because the connected address is itself a path to stay under."""
    parts = _parse_target_url(url)
    _require_under_base(parts[3])
    return parts


def _outbound_headers(
    agent_headers: dict[str, str], row: dict, value: str,
) -> dict[str, str]:
    """Merge the agent's headers with the injected credential — the server
    owns Host, Authorization and the row's header_name, so the agent's copy of
    any of them is dropped and the injected header always wins. An empty
    value (a base-path-only row) injects nothing."""
    header_name = (row.get("header_name") or "").strip()
    banned = _AGENT_FORBIDDEN_HEADERS | ({header_name.lower()} if header_name else set())
    out = {
        k: v for k, v in agent_headers.items()
        if k.strip().lower() not in banned
    }
    if value and header_name and not (row.get("query_param") or ""):
        template = row.get("header_template") or user_secrets.DEFAULT_HEADER_TEMPLATE
        out[header_name] = user_secrets.render_header_template(template, value)
    return out


def _inject_query_key(path: str, query_param: str, value: str) -> str:
    """Query mode: drop the agent's own `query_param` (compared DECODED, so
    `?k%65y=` is stripped too) and append the key under that name.

    # INVARIANT(security): the server's parameter is the only one of its name.
    # Why: a duplicate the agent planted could be the one the host reads,
    # turning the bound call into a call under a key of the agent's choosing.
    """
    base, _, query = path.partition("?")
    kept = [
        (k, v) for k, v in parse_qsl(query, keep_blank_values=True)
        if k != query_param
    ]
    kept.append((query_param, value))
    return f"{base}?{urlencode(kept, quote_via=quote, safe='')}"


def _join_base_path(base_path: str, path: str) -> str:
    """The dialled path: the stored base path in front of the model's own
    path. A root path (only slashes) becomes the base exactly as saved; the
    query passes byte for byte."""
    head, sep, query = path.partition("?")
    if not head.strip("/"):
        return base_path + sep + query
    return base_path.rstrip("/") + "/" + head.lstrip("/") + sep + query


def _outbound_request(
    body: ToolHttpRequest, row: dict, value: str, base_path: str,
    scheme: str, host: str, port: int | None, path: str,
) -> tuple[dict[str, str], str]:
    """(headers, path) as dialled: the hidden base path in front of the
    model's path (the path was gated by `_require_under_base`), the
    credential in its header or — query mode — appended to the path; an empty
    value sends neither; Host pinned to the bound name. With a file the
    agent's Content-Type goes: httpx writes the multipart boundary."""
    headers = _outbound_headers(body.headers or {}, row, value)
    if body.file is not None:
        headers = {k: v for k, v in headers.items() if k.strip().lower() != "content-type"}
    if base_path:
        path = _join_base_path(base_path, path)
    query_param = row.get("query_param") or ""
    if query_param and value:
        path = _inject_query_key(path, query_param, value)
    default = port is None or port == _DEFAULT_PORTS[scheme]
    headers["Host"] = host if default else f"{host}:{port}"
    return headers, path


def _write_approval(ctx: dict, body: ToolHttpRequest, row: dict) -> str | None:
    """Why this write may apply without a card now, or None (ask the user).

    # INVARIANT(security): a non-GET/HEAD http_request applies ONLY on a
    # driver-attested request carrying a user's waiver; else the 409 ask.
    # Why: a foreign write under the user's name has no history to roll back,
    # so only the user can waive the card — per call, per chat × key, per key,
    # or by opting into auto — and only our driver can say they did: the
    # Tool-API is reachable by other agent-capable keys, and `apply` is a body
    # field. The MCP force flag never counts; external MCP keys are refused
    # earlier by _require_console_key.
    # The waivers: the user's approval of this call (`allowed-once` — also
    # what the driver's "allow in this chat" grant for THIS secret resolves
    # to), the chat's auto mode, or the key's `skip_approval` flag. The 409 is
    # scoped to the secret.
    """
    if ctx.get("verdict") == "allowed-once":
        return "verdict"
    if not ctx.get("driver_attested"):
        return None
    if body.apply == ToolApply.auto:
        return "auto"
    if row.get("skip_approval"):
        return "key_skip_approval"
    return None


def _require_write_approval(ctx: dict, body: ToolHttpRequest, row: dict) -> None:
    """Apply `_write_approval` and log its decision (the secret's NAME only)."""
    reason = _write_approval(ctx, body, row)
    logger.info(
        "http_request write %s secret=%s method=%s call=%s attested=%s",
        f"approved by {reason}" if reason else "asks the user",
        body.secret, body.method, ctx.get("call_id"), bool(ctx.get("driver_attested")),
    )
    if reason is None:
        _refuse_unconfirmable("http_request", grant_scope=body.secret)


async def _resolve_secret(db, user_id: str, name: str) -> tuple[dict, str, str]:
    """(row, value, base_path) for the user's enabled secret `name` — the
    domain's only decrypt site, so both secrets' lifetime is this one call."""
    row = await user_secrets.get_row(db, user_id, name)
    if not row or not row.get("enabled"):
        raise HTTPException(
            status_code=404,
            detail=f"no personal key named {name!r} "
                   "(list_secrets shows the available ones)",
        )
    # An MCP server key row (see SYSTEM: mcp-servers) is spent by the turn
    # payload's renderer against the server's own url, never by an
    # agent-picked dial: letting http_request resolve it would hand the
    # agent the key for any path of that host, which is exactly the
    # exfiltration the hosts binding refuses.
    if row.get("server_id"):
        raise HTTPException(
            status_code=403,
            detail=f"{name!r} is an MCP server key — the chat's MCP servers "
                   "spend it, not http_request",
        )
    parts = user_secrets.open_parts(row.get("ciphertext") or "")
    if parts is None:
        raise HTTPException(
            status_code=409,
            detail="the stored key can no longer be decrypted — ask the user "
                   "to re-enter it in the cabinet (Lore settings)",
        )
    return row, parts[0], parts[1]


async def _exchange(
    *, method: str, scheme: str, host: str, port: int | None, path: str,
    headers: dict[str, str], body_bytes: bytes | None, files: dict | None,
    form: dict[str, str] | None, timeout_s: int, max_bytes: int,
) -> tuple[httpx.Response, bytes]:
    """One request + its whole body, at an address the egress guard approved.

    # INVARIANT(security): the connection goes to the RESOLVED ip with
    # `sni_hostname`/Host pinned to the NAME.
    # Why: that closes DNS rebinding — a name that re-resolves to a refused
    # address between the guard's check and the connect changes nothing,
    # because the dial never re-resolves. TLS verification stays ON and checks
    # the name (the cert the ip presents must be valid for the host the user
    # bound the key to).
    """
    ips = await egress_guard.resolve_outbound_host(host)
    # INVARIANT(security): plain http only when EVERY dialled address is in OUTBOUND_ALLOW_CIDRS.
    # Why: the key crosses in cleartext — acceptable on the operator's own
    # LAN, never on a public route; checking the dialled ips (not the name)
    # keeps rebinding from routing around it.
    if scheme == "http" and not egress_guard.all_allowlisted(ips):
        raise egress_guard.EgressRefused(
            f"plain http is allowed only to the operator's LAN addresses; "
            f"{host} is not one of them — use https://",
        )
    ip = ips[0]
    netloc = f"[{ip}]" if ":" in ip else ip
    if port is not None:
        netloc += f":{port}"
    async with http_clients.isolated_client(timeout=timeout_s) as client:
        request = client.build_request(
            method, f"{scheme}://{netloc}{path}", headers=headers,
            content=body_bytes, data=form, files=files,
            extensions={"sni_hostname": host},
        )
        # stream=True: the body is read by _read_capped chunk-by-chunk, so the
        # download cap can abort mid-transfer — a non-stream send buffers the
        # whole response inside httpx before this handler ever sees a byte.
        resp = await client.send(request, follow_redirects=False, stream=True)
        return resp, await _read_capped(resp, max_bytes)


async def _read_capped(resp: httpx.Response, max_bytes: int) -> bytes:
    """Stream the response, refusing the MOMENT the cap is crossed — a cap
    checked after a full read is no cap at all: the bytes are already in
    backend memory, and only the exchange's time budget stands between an
    agent-pointed huge response and the process."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in resp.aiter_bytes():
        size += len(chunk)
        if size > max_bytes:
            await resp.aclose()
            raise HTTPException(
                status_code=413,
                detail=f"response over the {max_bytes // 1024 // 1024} MB "
                       "download cap",
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def _dial(
    body: ToolHttpRequest, target: tuple[str, str, int | None, str],
    headers: dict[str, str], forms: list[str], files: dict | None,
    max_bytes: int,
) -> tuple[httpx.Response, bytes]:
    """The guarded exchange + error mapping: every error text is scrubbed before
    it becomes an HTTPException detail (the driver proxies detail strings into
    the model's context).

    # INVARIANT(security): an encoding error's text is never served.
    # Why: the HTTP layer quotes the illegal header in it, credential included,
    # and a repr() of the value is not a form the scrub can match.
    """
    scheme, host, port, path = target
    body_bytes = body.body.encode("utf-8") if body.body is not None else None
    if body_bytes and len(body_bytes) > MAX_REQUEST_BODY_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"request body over the {MAX_REQUEST_BODY_BYTES}-byte cap",
        )
    timeout_s = REQUEST_TIMEOUT_S if body.file is None else UPLOAD_TIMEOUT_S
    try:
        async with asyncio.timeout(timeout_s):
            return await _exchange(
                method=body.method, scheme=scheme, host=host, port=port,
                path=path, headers=headers, body_bytes=body_bytes, files=files,
                form=body.file.form if body.file else None,
                timeout_s=timeout_s, max_bytes=max_bytes,
            )
    except (httpx.TimeoutException, TimeoutError) as exc:
        raise HTTPException(
            status_code=504,
            detail=f"the host did not finish answering within {timeout_s}s",
        ) from exc
    except (httpx.LocalProtocolError, httpx.InvalidURL, UnicodeError) as exc:
        raise HTTPException(
            status_code=422,
            detail="the URL or a header cannot be sent: use printable ASCII",
        ) from exc
    except (httpx.HTTPError, egress_guard.EgressRefused, OSError) as exc:
        detail = _scrub(str(exc) or exc.__class__.__name__, forms)
        code = 403 if isinstance(exc, egress_guard.EgressRefused) else 502
        raise HTTPException(status_code=code, detail=detail) from exc


# ─── http_request ─────────────────────────────────────────────────────────────


def _require_bound_host(row: dict, name: str, host: str, port: int | None) -> None:
    """The exfiltration guard: this call's (host, port) must be one of the
    row's exact save-time bindings — the agent can read a bound host's data
    with the key but never pick a destination of its own."""
    if not user_secrets.host_allowed(host, port, list(row.get("hosts") or [])):
        raise HTTPException(
            status_code=403,
            detail=f"the key {name!r} is not bound to {host}"
                   + (f":{port}" if port else "")
                   + "; it can only be used with its saved hosts",
        )


@dataclass(frozen=True, repr=False)
class KeyedTarget:
    """One key opened for one url of a host it is bound to. Holds plaintext:
    it lives from `open_keyed_target` to `dial_keyed_target`, and has no repr,
    so no log line or traceback can print it."""

    row: dict
    value: str
    base_path: str
    scheme: str
    host: str
    port: int | None
    path: str


async def open_keyed_target(db, user_id: str, name: str, url: str) -> KeyedTarget:
    """The user's key `name`, opened for `url` after the url-shape and
    bound-host gates. Nothing has left yet: the caller's own gates (a write
    approval) stand between this and `dial_keyed_target`."""
    row, value, base_path = await _resolve_secret(db, user_id, name)
    scheme, host, port, path = _parse_target_url(url, base_path)
    _require_bound_host(row, name, host, port)
    return KeyedTarget(row, value, base_path, scheme, host, port, path)


async def dial_keyed_target(
    target: KeyedTarget, body: ToolHttpRequest, files: dict | None = None,
    *, max_bytes: int = MAX_DOWNLOAD_BYTES,
) -> tuple[httpx.Response, bytes, list[str]]:
    """Send the request with the key injected: (response, RAW body, the forms
    the caller must scrub the response of before anything else sees it)."""
    t = target
    headers, path = _outbound_request(
        body, t.row, t.value, t.base_path, t.scheme, t.host, t.port, t.path,
    )
    forms = _scrub_forms(t.value, t.base_path)
    resp, data = await _dial(
        body, (t.scheme, t.host, t.port, path), headers, forms, files, max_bytes,
    )
    return resp, data, forms


def _require_payload_shape(body: ToolHttpRequest) -> None:
    """A silent method carries no body or file: a read that sends data is a
    write, and a write gets the ask. `body` and `file` are one payload slot."""
    if body.method in _SILENT_METHODS and (body.body is not None or body.file is not None):
        raise HTTPException(
            status_code=422, detail=f"{body.method} carries no body; use POST",
        )
    if body.body is not None and body.file is not None:
        raise HTTPException(
            status_code=422, detail="send either `body` or `file`, not both",
        )


async def _upload_part(ctx: dict, body: ToolHttpRequest) -> dict | None:
    """httpx `files=` for the agent's workspace file, or None without one.
    The read carries the sandbox's own console gate, leaf validation and
    symlink check (`read_workspace_file`)."""
    if body.file is None:
        return None
    data = await read_workspace_file(ctx, body.file.path, max_bytes=MAX_UPLOAD_BYTES)
    filename = body.file.filename or posixpath.basename(body.file.path.rstrip("/"))
    ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return {body.file.field: (filename, data, ctype)}


async def _response_result(
    resp: httpx.Response, data: bytes, body: ToolHttpRequest,
    forms: list[str], ctx: dict,
) -> dict:
    """The scrubbed, capped result: inline text up to MAX_OUTPUT_CHARS, or —
    with `save` — the backend-derived workspace path (`inbox/http/{uuid}/
    response.bin`; the agent never names the path, write_workspace_file
    relies on it)."""
    data = _scrub_bytes(data, forms)
    result: dict = {
        "status_code": resp.status_code,
        "reason": _scrub(resp.reason_phrase or "", forms),
        "headers": {
            _scrub(str(k), forms): _scrub(str(v), forms)
            for k, v in resp.headers.items()
        },
        "url": _scrub(body.url, forms),
    }
    if body.save:
        rel = f"inbox/http/{uuid.uuid4().hex}/response.bin"
        result["saved_path"] = await write_workspace_file(ctx, rel, data)
        result["bytes"] = len(data)
        return result
    text = _scrub(data.decode("utf-8", errors="replace"), forms)
    result["body"] = text[:MAX_OUTPUT_CHARS]
    result["truncated"] = len(text) > MAX_OUTPUT_CHARS
    return result


@track_agent_tool("http_request")
async def tool_http_request(
    body: ToolHttpRequest = Body(...),
    ctx: dict = Depends(get_agent_context),
):
    """Call a host one of the user's personal keys is BOUND to, with the key
    injected server-side. GET/HEAD run silently; every other method passes
    `_write_approval` first.

    # INVARIANT(security): a user secret never enters the sandbox, a log line,
    # a frame, a REST response or the model context.
    # Why: sandbox_bash returns stdout to the model, so any secret in a
    # command's env can be printed; the box is one shared unix account with
    # open internet. On THIS handler that means the value and the base path
    # exist only in the `KeyedTarget`, the outbound header and the dialled
    # path; `_dial` scrubs every error text and `_response_result` every
    # served byte of both BEFORE anything else sees them; a redirect is
    # returned, never followed (a 3xx Location cannot carry the key to a
    # second host).
    """
    _require_console_key(ctx)
    db = await get_db()
    target = await open_keyed_target(db, ctx["user_id"], body.secret, body.url)
    _require_payload_shape(body)

    if body.method not in _SILENT_METHODS:
        _require_write_approval(ctx, body, target.row)

    if body.save or body.file is not None:
        # Fail fast, before the dial: a save that cannot land anywhere must
        # not spend the key against the host first. The file is read only
        # after the verdict gate above — an unapproved call never touches it.
        await _require_sandbox_configured()
    files = await _upload_part(ctx, body)

    resp, data, forms = await dial_keyed_target(target, body, files)
    return await _response_result(resp, data, body, forms, ctx)
