"""Agent sandbox: SSH host/key/port/user and the detached-run ceilings."""
import base64
import os
from pathlib import Path

from settings_registry import _section, setting

# ─── Agent sandbox (SYSTEM: agent-sandbox) ───────────────────────────────────
# The agent's console host. The backend knows only a host, a key and a path — never
# whether the far end is the dev compose service or the prod LXC (CT 703). That is
# what keeps the deployment difference out of the code.
_section("tools", "Agent sandbox")
SANDBOX_SSH_HOST = setting(
    "SANDBOX_SSH_HOST", str, default="",
    label="Sandbox SSH host",
    help="Host of the agent console box. Empty host or key = the console "
         "tools are not served.",
)
SANDBOX_SSH_PORT = setting(
    "SANDBOX_SSH_PORT", int, default=22, min=1, max=65535,
    label="Sandbox SSH port",
    help="SSH port of the agent console box.",
)
SANDBOX_SSH_USER = setting(
    "SANDBOX_SSH_USER", str, default="agent",
    label="Sandbox SSH user",
    help="Unix account every console channel connects as (one shared "
         "account; separation is per-workspace).",
)
# INVARIANT(security): base64 of the PRIVATE key, and it lives only in env or in
# the operator's key file — never in the image or the repo.
# Why: both are rebuildable/readable by anyone with the source, which would make
# it a published credential. Base64 because a PEM's newlines do not survive .env
# parsing.
SANDBOX_SSH_KEY_B64 = setting(
    "SANDBOX_SSH_KEY_B64", "secret", default="",
    label="Sandbox SSH private key (base64)",
    help="Base64 of the PRIVATE key (a PEM's newlines do not survive .env "
         "parsing). Env wins over SANDBOX_SSH_KEY_FILE.",
)
# The bundled sandbox's keygen writes the pair into a named volume; the backend
# mounts it read-only and reads the private half from disk. Empty = no file leg
# (the external-sandbox contract: key in env only — the shape prod runs).
# WHY env-only, no admin row: it is a path inside the container that the compose
# file sets (docker-compose.public.yml), not an operator choice.
SANDBOX_SSH_KEY_FILE = os.environ.get("SANDBOX_SSH_KEY_FILE", "")


def _sandbox_key_from(env_value: str, file_path: str) -> str:
    """The key fold: env value, else base64 of the file, else empty.

    A missing file must resolve to EMPTY, not raise — an unset key means "the
    sandbox tool is not served" (SANDBOX_ENABLED below), the same valid-deploy
    stance as an unset host.
    """
    if env_value:
        return env_value
    if file_path and Path(file_path).is_file():
        return base64.b64encode(Path(file_path).read_bytes()).decode("ascii")
    return ""


# WHY the rebind (the instance_secret.resolve precedent behind SECRET_KEY
# above): every consumer reads the key at CALL time through settings — the
# agent-tool gate (agent/tools.py) and the SSH transport
# (routes/tool_api/sandbox/transport.py) — and settings._resolve ends in
# getattr(config, key), so folding the file leg INTO the key's own config
# value reaches all of them with no second read site to drift. Env always
# wins, so an external sandbox overrides the bundled key.
SANDBOX_SSH_KEY_B64 = _sandbox_key_from(SANDBOX_SSH_KEY_B64, SANDBOX_SSH_KEY_FILE)
# The sandbox is OPTIONAL: unset SANDBOX_SSH_HOST means the tool is not served at all
# (see agent_toolset). This is deliberately NOT a crash-on-missing-config case —
# a deploy without a sandbox is a valid deploy, and every other chat must still work.
SANDBOX_ENABLED = bool(SANDBOX_SSH_HOST and SANDBOX_SSH_KEY_B64)

# Wall-clock ceiling on a DETACHED run (`sandbox_bash(detach=true)`) — enforced by
# `timeout` on the sandbox, the same mechanism as the foreground path. Far above
# TURN_PROGRESS_GRACE_S and the 300 s foreground cap on purpose: the whole point of the
# mode is a run that outlives the turn (a test suite, a build). It still bounds the
# leak: the sandbox is shared by every user, and a client-side abandon does NOT kill
# the remote process, so unbounded detach would leak a process permanently.
SANDBOX_DETACH_TIMEOUT_S = setting(
    "SANDBOX_DETACH_TIMEOUT_S", int, default=14400, min=60,
    label="Detached run ceiling, s",
    help="Wall-clock bound on a detached sandbox_bash run (far above the "
         "turn budget on purpose — the mode exists for runs that outlive "
         "the turn).",
)
# GC threshold for finished detached-run directories (`.runs/{run_id}`). Reaped on
# the next detached spawn — a cleanup nobody schedules is a cleanup that never runs.
# A run dir older than this is finished by construction: SANDBOX_DETACH_TIMEOUT_S is
# a hard ceiling, so nothing spawned can still be alive after N days.
SANDBOX_RUNS_GC_DAYS = setting(
    "SANDBOX_RUNS_GC_DAYS", int, default=7, min=1,
    label="Run dirs GC, days",
    help="Finished detached-run directories older than this are reaped on "
         "the next spawn (the only scheduled GC the console has).",
)
# The model credential a FOREIGN agent CLI running in the sandbox authenticates with.
# Delivered per run over the SSH channel as LORE_EXTERNAL_AGENT_KEY, only for a call
# that asked for it (`sandbox_bash(with_external_agent_key=true)`) — never exported
# into the shared `agent` account's environment.
# INVARIANT(security): this value must never be interpolated into a command string.
# Why: the detached wrapper writes its command verbatim to `.runs/{run_id}/cmd`
# (routes/tool_api/sandbox._wrap_detached), and every run of every user reads the box
# as the same unix account — a secret placed in the command outlives the run on disk,
# which is strictly worse than the ambient environment this per-run delivery replaces.
SANDBOX_EXTERNAL_AGENT_KEY = setting(
    "SANDBOX_EXTERNAL_AGENT_KEY", "secret", default="",
    label="External agent CLI key",
    help="Model credential delivered per run to a foreign agent CLI that "
         "asked for it (sandbox_bash with_external_agent_key).",
)
