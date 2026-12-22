"""Infrastructure wiring: version stamp, fingerprint guard, session-auth constants, converter, Redis, Surreal and egress CIDRs."""
import ipaddress
import os
from pathlib import Path

import instance_secret

from .storage import STORAGE_PATH

# ─── Release version ─────────────────────────────────────────────────────────

# The release tag (`vMAJOR.MINOR.PATCH`) the deploy stamped in — see the `release` skill.
# WHY not _require_env: the tag only exists in a deployed image; dev and CI run from a
# working tree with no deploy step, and crashing the backend there buys nothing. The
# fallback is a LOUD sentinel, never an empty string — an unversioned build must be
# identifiable in a bug report, not indistinguishable from a real release.
APP_VERSION = os.environ.get("APP_VERSION") or "dev"

# ─── Schema fingerprint guard (SYSTEM: schema-fingerprint) ──────────────────
# Severity dial for the boot-time stale-schema-restore guard, deliberately NOT
# crash-on-missing-config: this is a guard's severity, not critical data. Default
# ON: recorded fields missing from the live schema is data-loss-grade drift
# (2026-06-30 / 2026-07-28) and refuses boot. `false` is the operator escape
# hatch — boot a wedged environment (e.g. a SurrealDB output-format change
# tripping a false positive) without a code push; the drift still logs LOUD.
# WHY env-only, no admin row: the escape hatch is needed exactly when the backend
# cannot boot, so an admin page could never reach it; the critical log names it.
SCHEMA_FINGERPRINT_FATAL = (os.environ.get("SCHEMA_FINGERPRINT_FATAL") or "true").lower() in (
    "1", "true", "yes", "on",
)

# ─── Auth ────────────────────────────────────────────────────────────────────

# The JWT signing key (SECRET_KEY, below) is deliberately NOT a setting — no
# env var, no admin row. It is generated per install at
# $STORAGE_PATH/.lore/secret_key (instance_secret), a NAMED exception to
# "secrets live in the secrets volume": the file predates secrets-init and
# moving it would rotate the key (logging out every session). It signs only
# session cookies and short MCP tokens. The cookie's Secure flag is not a
# setting either: it follows the browser's scheme (auth.set_session_cookie).
ALGORITHM = "HS256"  # JWT algorithm
COOKIE_MAX_AGE = 60 * 60 * 24 * 14  # Session cookie lifetime (14 days)

# "" = no env leg: the key exists only as the per-install file.
SECRET_KEY = instance_secret.resolve("", STORAGE_PATH)  # JWT signing key

# DOCX→Markdown conversion is offloaded to the stateless `converter` container
# (Pandoc, later swappable for ML engines). Internal Docker-network address —
# wiring between Lore's own required components, not configuration (see the
# agent-line INVARIANT below for the why).
CONVERTER_URL = "http://converter:8002"
EXPORT_CONVERTER_TIMEOUT_S = 120  # DOCX/PDF export via the converter (slow; > WEB_CONVERTER_TIMEOUT)

# ─── CRDT / Backplane / Job Queue ────────────────────────────────────────────

# INFRA WIRING, not configuration (plan component-wiring-not-settings): the
# Redis backing jobs, the backplane and caches is the compose service. The env
# read is the TEST seam — tests/backend/conftest.py:201 isolates each xdist
# worker on Redis db 15-N (the autouse fixture FLUSHDBs it); a bare constant
# here would point the suite at the LIVE db 0 and wipe it. No compose,
# .env.example, deploy or README sets or mentions it.
REDIS_URL = os.environ.get("REDIS_URL", "redis://redis:6379/0")

# ─── Database ────────────────────────────────────────────────────────────────
#
# INFRA WIRING, not configuration (plan component-wiring-not-settings): the
# database is the compose service — the address and the sign-in user are
# constants, and the password exists only as the file secrets-init generates
# into the `secrets` volume (SURREAL_PASS_FILE; read at call time by
# db.pool.surreal_password, never an env var). The app signs in as the
# namespace-level SURREAL_USER (scripts/init_secrets.app_user_surql); root's
# password (SURREAL_ROOT_PASS_FILE) is for ops scripts and the suite's
# one-time user setup, never the app.
# INVARIANT(security): the app's password lives in the `app` dir of the
# secrets volume, apart from root's material in `surreal` (pass + init.surql,
# which carries root's password in clear). Why: prod/public mount only the
# `app` and `harness` subpaths into backend and workers, so code run inside an
# app container cannot read root's password; a file the app needs placed back
# under `surreal` is unreachable there and locks the app out of its DB.
# The env reads on the
# namespace/database are the TEST seam — tests/backend/conftest.py:32 and :50
# point the suite at the lore_test namespace and the per-worker test_gwN
# databases; a bare constant would land the suite's per-test DELETE cleanup
# on the LIVE lore/main and wipe it. No compose, .env.example, deploy or
# README sets or mentions either name.
SURREAL_URL = "ws://surreal:8000/rpc"
SURREAL_USER = "lore"
SURREAL_NS = os.environ.get("SURREAL_NS", "lore")
SURREAL_DB = os.environ.get("SURREAL_DB", "main")
SURREAL_PASS_FILE = Path("/secrets/app/surreal-pass")
SURREAL_ROOT_PASS_FILE = Path("/secrets/surreal/pass")
# Read-only view of the surreal data volume, mounted into the backend by all
# three compose files (dev binds ./data/surreal; prod/public mount the volume).
# admin_info stats the FILES under it (GET /api/admin/info/storage); it never
# reads their contents. INFRA WIRING, not configuration — the path is fixed by
# compose, like SURREAL_URL above; no env carries it.
SURREAL_DB_DIR = Path("/surreal-data/lore.db")

# ─── Outbound egress (SYSTEM: user-secrets, backend/egress_guard.py) ────────
# Comma-separated CIDRs the backend may dial despite being non-public — the
# operator's escape hatch for a service on their own LAN (a Confluence the
# agent reaches through a user's stored key). Empty = private, loopback,
# link-local, CGNAT, multicast and reserved addresses are ALWAYS refused: the
# backend sits next to surreal and redis, and a secret-bound host is user
# input, so the default must not be able to reach them.
# WHY env-only, no admin row: the dial names the operator's own network and
# widens a security guard — an admin session able to flip it open is exactly
# the compromised principal it exists against (the SCHEMA_FINGERPRINT_FATAL
# precedent: a guard's escape hatch lives where the deployment is controlled).
OUTBOUND_ALLOW_CIDRS = os.environ.get("OUTBOUND_ALLOW_CIDRS", "")
for _cidr in filter(None, (c.strip() for c in OUTBOUND_ALLOW_CIDRS.split(","))):
    ipaddress.ip_network(_cidr, strict=False)  # a malformed range crashes the boot
