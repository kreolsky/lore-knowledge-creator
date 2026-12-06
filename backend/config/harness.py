"""The rented harness line: driver address and secret, turn progress/wall/hold budgets."""
from pathlib import Path

from settings_registry import _section, setting

# ─── Agent line — the rented harness (THE line) ──────────────────────────────
# Address + secret of the harness-driver service. This is the ONE line: chats
# pinned to the earlier, retired line are archived read-only, and every NEW
# session pins this line (`DRIVER_LINE_NAME`, driver/client.py).
# Unset secret ⇒ the agent line is explicitly unavailable (no silent fallback).
# INVARIANT(security): the driver address and secret are not configuration.
# Why: nobody ever changes them, and every way to set one (env, the admin panel)
# was a way to make the two sides disagree — a mismatch kills the agent behind a
# 401 (a v0.20.3 install whose admin typed a secret stays dead across every
# upgrade). So the address is the compose service name, and the secret exists
# only as the file secrets-init generates per install into the volume the
# backend and the harness both mount: no env var, no admin key, no override.
# The secret cannot be hardcoded or dropped: /api/ is public, and it is what
# proves a caller is OUR harness — the only caller whose "the user approved" is
# honored (agent/context.py driver_attested) and the only one /api/driver/*
# hands boot credentials to.
_section("agent", "Agent line — the rented harness")
HARNESS_DRIVER_URL = "http://harness:8090"
#: The generated per-install secret (secrets-init → the `secrets` volume,
#: mounted at /secrets). Read at IMPORT: "" (no file) ⇒ the line is
#: UNCONFIGURED — the routing gate's explicit-unavailable signal. Readers use
#: `config.HARNESS_DRIVER_SECRET` at call time; nothing but this file binds it.
_DRIVER_SECRET_FILE = Path("/secrets/harness/driver_secret")
HARNESS_DRIVER_SECRET = (
    _DRIVER_SECRET_FILE.read_text().strip()
    if _DRIVER_SECRET_FILE.is_file() else ""
)
# Availability signal: Redis-cached probe of the driver /health
# endpoint. Positive TTL (ok) and negative TTL (down) decouple frontend Agent-mode
# gating from per-request probing — the capability flag is served from cache.
# Agent emergency stop, enforced as a HOLD-PAUSED, progress-extended deadline
# in the channel (driver.deadline._HoldPausedDeadline): every real driver frame
# re-arms the no-progress window to now + TURN_PROGRESS_GRACE_S, clamped at the
# absolute wall TURN_MAX_WALL_S. A turn that is demonstrably working is never
# killed by the wall clock — only a silent one is, one grace window after its
# last frame. Env-driven so a runaway turn self-terminates without depending
# on a human pressing stop.
# The grace judges a channel that is alive but producing nothing useful (a
# genuinely dead socket is a RECONNECT, not a breach).
# The re-armed no-progress window (s): the budget for ONE slow-but-legitimate
# stretch of the turn — a single tool call can run tens of seconds emitting no
# frames. Armed at turn start, re-armed by every relayed frame.
TURN_PROGRESS_GRACE_S = setting(
    "TURN_PROGRESS_GRACE_S", float, default=300.0, min=1,
    label="No-progress grace, s",
    help="Silence budget of a turn: re-armed by every driver frame; a turn with "
         "no frames for this long is stopped.",
)
# The absolute ceiling (s) from turn start that survives progress: past it a
# breach fires whatever the driver is doing — without it a tool-loop that
# keeps emitting frames would never terminate. Held time is excluded (an
# approval pause moves this ceiling like the deadline); worst-case wall =
# TURN_MAX_WALL_S + TURN_HOLD_MAX_S.
TURN_MAX_WALL_S = setting(
    "TURN_MAX_WALL_S", float, default=3600.0, min=1,
    label="Turn hard wall, s",
    help="Absolute ceiling from turn start; even a progress-making turn breaches "
         "at it.",
)
# The pause cap for one held turn: the driver's approval bound mirrors this
# (LORE_APPROVAL_MAX_S on the harness — compose defaults keep the pair equal;
# the coupling is compose defaults plus this comment). Also the ceiling the
# turn-lock heartbeat is sized against.
TURN_HOLD_MAX_S = setting(
    "TURN_HOLD_MAX_S", float, default=600.0, min=1,
    label="Approval hold cap, s",
    help="Aggregate pause budget while a mid-turn approval waits for the "
         "user.",
)
