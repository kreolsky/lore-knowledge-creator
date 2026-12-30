"""Isolated auto-backup service — dedup, integrity, handoff tracking.

# SYSTEM: auto-backup — isolated auto-backup service with dedup, integrity, handoff tracking
# ARCH: Single authority for all automatic checkpoint creation.
# INVARIANT: every auto-backup stores content_hash for integrity and dedup.  Why: the hash keys both integrity checks (detect a changed/corrupt payload) and dedup (skip a backup equal to the latest checkpoint) — without it every trigger would write a duplicate row.
# INVARIANT: no adjacent-duplicate auto-backup — both loss and handoff skip CREATE
#   when the text and the tables both equal the latest existing checkpoint (any label).
#   Why: user rule — two identical adjacent backups must not both be stored. Manual
#   named checkpoints (created via the checkpoints route) are exempt.

Trigger registry: each fixed label's trigger condition lives on its BackupLabel row
(`trigger` field) — the single point of declaration, next to the label value and the
thinnable flag. Manual checkpoints (arbitrary user labels via the checkpoints route)
are the only writer without a BackupLabel row, by design: a registry of FIXED labels
is the wrong place to describe arbitrary user labels.
"""

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass
from uuid import NAMESPACE_URL, uuid5

from content_hash import hash_content as _compute_hash
from cp_store import BlobUnavailable, create_checkpoint, resolve_checkpoint_content

import event_bus
from config import (
    BACKUP_DANGEROUS_ABSOLUTE,
    BACKUP_DANGEROUS_RATIO,
    BACKUP_MIN_CONTENT,
    FLUSH_INTERVAL_SEC,
    HANDOFF_MIN_CONTENT,
)
from db import fetch_one, get_db
from deps import json_safe
from models import is_ref_row
from table_serialize import canonical_tables_json, extract_table_labels

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BackupLabel:
    """A fixed backup label with its thinnable membership (the GFS-thinner contract).

    # ARCH: single declarative registry for all fixed backup labels. `thinnable=True`
    # means the label is eligible for GFS thinning (appears in AUTO_LABELS); False
    # means the row is immortal to thinning. Manual user labels are arbitrary and are
    # never registered here — they are always immortal by definition.
    # The `trigger` field carries the label's trigger description (what fires it +
    # the enqueue path) at its single point of declaration — it replaced the module
    # docstring's hand-written trigger registry, which drifted (listed 5 of 7 writers).
    """
    value: str
    thinnable: bool
    trigger: str


# One row per fixed label. Each BackupLabel carries its own thinnable flag so the
# thinnable membership is derived, not hand-maintained.
SAFETY_OPEN = BackupLabel(
    "safety-open", thinnable=True,
    trigger="Session-start safety copy — maybe_backup_on_open: fires on FULL-access "
            "open when the current text or tables differ from the newest checkpoint's "
            "(any label, last-session included). Enqueued from "
            "collab/join.py → auto_backup_open_task.",
)
EDITOR_HANDOFF = BackupLabel(
    "editor-handoff", thinnable=True,
    trigger="Editor handoff — maybe_backup_on_editor_handoff: fires once per user per "
            "session on first push when a *different* previous full-access editor "
            "exists. Enqueued from collab/session.py push path → "
            "auto_backup_handoff_task.",
)
AUTO_BACKUP = BackupLabel(
    "auto-backup", thinnable=True,
    trigger="Content loss (large delta) — maybe_backup_on_content_loss: fires on big "
            "delete/replace in text or table cells (BACKUP_DANGEROUS_RATIO / _ABSOLUTE). "
            "Enqueued from session flush → auto_backup_loss_task; also written inline by the REST "
            "PATCH path.",
)
AGENT_AUTO = BackupLabel(
    "agent-auto", thinnable=True,
    trigger="Agent pre-edit — agent/collab_writes."
            "_create_agent_pre_edit_checkpoint: unconditional snapshot of the pre-edit "
            "state before each committed agent mutation (one row per splice; written "
            "inline, not enqueued).",
)
# Per-user "last session" backup — one upserted checkpoint per (document, editor),
# snapshotting the document state at the moment that editor's session ended.
# thinnable=False: last-session self-bounds to one upserted row per user (keyed by
# created_by), so it must never be thinned like the multi-point safety history.
LAST_SESSION = BackupLabel(
    "last-session", thinnable=False,
    trigger="Session end — upsert_last_session_backup: per-(document, editor) upsert "
            "of the doc state at the moment that editor's session ended, via "
            "auto_backup_last_session_task.",
)
# before-restore safety snapshot — exactly one per doc, refreshed on each restore
# (documents/restore.py::restore_checkpoint_command). thinnable=False: it is the only
# undo-last-restore point and never accumulates.
BEFORE_RESTORE = BackupLabel(
    "_backup", thinnable=False,
    trigger="Before-restore safety — documents/restore.py::restore_checkpoint_command: "
            "exactly one per doc, refreshed on each restore.",
)

# INVARIANT(data-loss): every fixed backup label MUST be registered here. Adding a new trigger
# means adding one BackupLabel row — forgetting it leaves the label out of AUTO_LABELS
# silently (wrong thinning behavior, possibly data loss).  Why: AUTO_LABELS drives thinning/retention; an unregistered label is invisible to it and can be wrongly pruned — the data-loss risk is why registration is mandatory.
BACKUP_LABELS = (
    SAFETY_OPEN, EDITOR_HANDOFF, AUTO_BACKUP, AGENT_AUTO, LAST_SESSION, BEFORE_RESTORE,
)

# DERIVED, not hand-maintained. WHY: thinnable membership is derived from
# BackupLabel.thinnable — never hand-edit this set; flip the flag on the label instead.
# Why: the hand-built frozenset was a fragile contract scattered from where labels are
# declared — forget to add a new thinnable label and you get unbounded growth; add an
# immortal one and the GFS thinner silently destroys data.
AUTO_LABELS = frozenset(b.value for b in BACKUP_LABELS if b.thinnable)

# Back-compat aliases so existing `.label` writes stay string-valued (every current
# import site keeps working unchanged).
LABEL_SAFETY_OPEN = SAFETY_OPEN.value
LABEL_EDITOR_HANDOFF = EDITOR_HANDOFF.value
LABEL_AUTO_BACKUP = AUTO_BACKUP.value
LABEL_AGENT_AUTO = AGENT_AUTO.value
LABEL_LAST_SESSION = LAST_SESSION.value
LABEL_BEFORE_RESTORE = BEFORE_RESTORE.value
AUTO_BACKUP_DEDUP_WINDOW_SEC = 2 * FLUSH_INTERVAL_SEC + 1.0
_WS_NORM = re.compile(r'\s+')
_LOSS_TOKEN = re.compile(r'\w+|[^\w\s]')
_WORD = re.compile(r'\w')


def _tables_hash(tables_json: str | None) -> str:
    """Hash of the captured tables as cp_store stores it; not captured = no tables."""
    return _compute_hash(canonical_tables_json(tables_json or "{}"))


def _row_holds_state(row: dict, content_hash: str, tables_json: str | None) -> bool:
    """True when a checkpoint row holds this text AND these tables."""
    # INVARIANT: "same state" is equal text AND equal tables; a row without tables_hash
    # counts as having no tables. Why: a cell edit leaves the text as it was, so a
    # text-only check calls the copy redundant and the cells are lost.
    if row.get("content_hash") != content_hash:
        return False
    return (row.get("tables_hash") or _tables_hash(None)) == _tables_hash(tables_json)


async def _latest_hashed_checkpoint(db, document_id: str) -> dict | None:
    """The most recent non-deleted checkpoint that has a content_hash, for the dedup check."""
    # WHY: SurrealDB parser rejects `AND content_hash IS NOT NONE` combined with
    # `ORDER BY created_at` ("Missing order idiom" Validation error). Filter
    # null/missing hashes in Python instead — scan recent rows and pick first
    # one that has a hash. Legacy checkpoints without content_hash get skipped.
    # WHY: last-session rows are EXCLUDED from this adjacent-dup scan. Why: a
    # freshly-upserted last-session row (created_at = now) would otherwise mask a
    # genuine editor-handoff/content-loss safety backup with equal content, silently
    # skipping it. last-session is a parallel per-user channel, not part of the linear
    # safety history. The exclusion is pushed INTO the WHERE (not a Python skip) so the
    # LIMIT budget is spent only on dedup-eligible rows — otherwise a document with ≥5
    # editors (≥5 immortal last-session rows, all newer than the latest safety row)
    # would fill the window and silently degrade dedup to "never" (redundant backups).
    # WHY (paired scan): this scan and _latest_checkpoint (the session-start
    # scan) DELIBERATELY diverge on last-session and MUST NOT be consolidated: this
    # one excludes last-session (linear safety history), _latest_checkpoint includes
    # it (a last-session row holding the opened content already IS the session-start
    # copy). A future "consolidating the duplication" would silently reintroduce the
    # dead-open-snapshot bug (a fresh last-session upsert masking a genuine safety
    # backup, and vice versa).
    # WHY (dedup window bound): the LIMIT 5 is BOUNDED precisely because the
    # `label != $ls` exclusion pushes last-session rows OUT of this scan — without it
    # the 5-row window would be exhausted by immortal last-session rows and dedup would
    # silently degrade to "never" on busy multi-editor docs. Raising LIMIT without the
    # exclusion does not fix it (the exclusion is what makes the bound hold). Why 5:
    # the adjacent-dup check only needs to reach the most recent SAFETY checkpoint, and
    # a document has at most a handful of non-last-session rows in the recent window.
    # Note: SurrealDB requires the ORDER BY column (created_at) to be in the SELECT when
    # an extra AND predicate is present, hence the explicit column list.
    rows = await db.query(
        "SELECT content_hash, tables_hash, created_at FROM checkpoints "
        "WHERE document_id = $did AND deleted_at IS NONE "
        "AND label != $ls "
        "ORDER BY created_at DESC LIMIT 5",
        {"did": document_id, "ls": LABEL_LAST_SESSION},
    )
    for row in rows or []:
        if row.get("content_hash"):
            return row
    return None


async def _is_dup_of_latest(
    db, document_id: str, content_hash: str, tables_json: str | None,
) -> bool:
    """True when the latest checkpoint holds this text and these tables.

    INVARIANT: no adjacent-duplicate auto-backup — skip CREATE when text and tables ==
    latest checkpoint. Why: user rule, two identical adjacent backups must not both
    be stored.
    """
    latest = await _latest_hashed_checkpoint(db, document_id)
    return latest is not None and _row_holds_state(latest, content_hash, tables_json)


async def _latest_checkpoint(db, document_id: str) -> dict | None:
    """Return the truly most recent non-deleted checkpoint row with its hashes.

    Unlike _latest_hashed_checkpoint (which skips null-hash rows AND excludes
    last-session for the adjacent-dup guard), this returns the ACTUAL latest row of
    ANY label — the session-start dedup compares the opened content against the
    newest preserved state, whatever label holds it.

    # WHY (paired scan): includes last-session, while _latest_hashed_checkpoint
    # excludes it — the divergence is load-bearing in BOTH directions and must not
    # be "consolidated". Why: the session-start snapshot exists to preserve the doc
    # as this session found it; a last-session row holding exactly that content
    # already IS that copy (user opens → edits → leaves → reopens ⇒ no redundant
    # snapshot). Conversely the linear safety history (handoff/loss dedup) must not
    # see last-session or a fresh upsert would mask a genuine safety backup.
    """
    rows = await db.query(
        "SELECT created_at, content_hash, tables_hash FROM checkpoints "
        "WHERE document_id = $did AND deleted_at IS NONE "
        "ORDER BY created_at DESC LIMIT 1",
        {"did": document_id},
    )
    if rows:
        return rows[0]
    return None


async def maybe_backup_on_open(
    document_id: str,
    content: str,
    *,
    tables_json: str | None = None,
    is_reference: bool = False,
    _precomputed_hash: str | None = None,
) -> dict | None:
    """Create the session-start safety backup on document open.

    Fires on FULL-access open (gated in join.py) whenever the current text or tables
    differ from the newest checkpoint's (ANY label — including last-session: a
    last-session row holding exactly this state already IS the session-start copy;
    see the paired-scan WHY on _latest_checkpoint). There is NO age
    gate: the previous ≥3-day staleness gate was permanently held "fresh" by
    last-session / agent-auto / auto-backup rows on active documents, so it stopped
    firing at all — hash equality is the exact test for "is this state already
    preserved". Legacy checkpoints with null content_hash are treated as "can't
    compare" → back up (safer to snapshot than to skip a possibly-divergent doc).

    tables_json: captured table state (from the live session ydoc on the hot path) —
    forwarded to the unified writer so the safety backup is a full restore point.
    """
    if is_reference:
        return None
    if _protected_length(content, tables_json) < BACKUP_MIN_CONTENT:
        return None

    content_hash = _precomputed_hash or _compute_hash(content)
    db = await get_db()
    latest = await _latest_checkpoint(db, document_id)

    if latest is not None and _row_holds_state(latest, content_hash, tables_json):
        return None
    # WHY: safety-open backup stores content_hash for integrity. Author
    # is not tracked — the trigger fires purely on doc-state divergence, not on
    # who opened it. Why: any full-access user opening triggers the check; the
    # resulting snapshot protects the next editing session regardless of identity.
    checkpoint = await create_checkpoint(
        document_id=document_id,
        content=content,
        tables_json=tables_json,
        label=LABEL_SAFETY_OPEN,
        comment="Session-start safety backup",
        created_by=None,
    )

    safe_cp = json_safe(checkpoint)
    await event_bus.emit("checkpoint_created", entity_type="doc", entity_id=document_id,
                         event={"type": "checkpoint_created", "checkpoint": safe_cp})

    logger.info("Safety-open backup: doc=%s", document_id)
    return checkpoint


async def maybe_backup_on_editor_handoff(
    document_id: str,
    content: str,
    from_user_id: str,
    from_user_name: str,
    tables_json: str | None = None,
) -> tuple[dict | None, str]:
    """Create auto-backup when a new user starts editing (editor handoff).

    Called from collab push handlers when a user pushes for the first time
    in a session and there is a previous editor to attribute the backup to.

    Args:
        document_id: the document being edited
        content: current document content (BEFORE new user's edit is applied)
        from_user_id: user_id of the previous editor (whose work we're preserving)
        from_user_name: display name of the previous editor
        tables_json: captured table state from the live session ydoc (hot path).

    Returns:
        (checkpoint_dict_or_None, content_hash_str)
    """
    content_hash = _compute_hash(content)

    if _protected_length(content, tables_json) < HANDOFF_MIN_CONTENT:
        return None, content_hash

    db = await get_db()
    if await _is_dup_of_latest(db, document_id, content_hash, tables_json):
        return None, content_hash

    # WHY: SELECT-then-CREATE is not atomic. Two parallel handoff triggers can
    # both pass dedup and both write a checkpoint. Cost is one extra checkpoint
    # (no data loss); not worth a cross-process lock. Hash-based dedup at the
    # next handoff naturally absorbs the duplicate.
    display_name = from_user_name or from_user_id
    checkpoint = await create_checkpoint(
        document_id=document_id,
        content=content,
        tables_json=tables_json,
        label=LABEL_EDITOR_HANDOFF,
        comment=f"Auto-backup before {display_name}'s edits",
        created_by=from_user_id,
    )

    safe_cp = json_safe(checkpoint)
    await event_bus.emit("checkpoint_created", entity_type="doc", entity_id=document_id,
                         event={"type": "checkpoint_created", "checkpoint": safe_cp})

    logger.info("Editor handoff backup: doc=%s from=%s", document_id, display_name)
    return checkpoint, content_hash


async def upsert_last_session_backup(
    document_id: str,
    content: str,
    editor_id: str,
    editor_name: str,
    *,
    tables_json: str | None = None,
    is_reference: bool = False,
) -> dict | None:
    """Upsert the per-user "last session" checkpoint — one row per (document, editor).

    Snapshots the document state at the moment that editor's session ended. The row is
    keyed by (document_id, created_by=editor_id, label=LABEL_LAST_SESSION): a subsequent
    session end by the SAME user UPDATES the existing row in place (refreshing content,
    hash, user_name, created_at), keeping its checkpoint_id stable so the panel can
    reconcile by id. A different user gets a separate row. X→Y→X keeps one X + one Y.

    Does NOT call _is_dup_of_latest — its own (doc, user) existence check is the gate
    (last-session is a parallel per-user channel, not the linear safety history).
    Emits checkpoint_created on BOTH create and update (no checkpoint_updated event —
    the serialized row carries its stable checkpoint_id and the panel upserts by id).

    INVARIANT: references never produce a last-session backup (mirrors handoff). Why:
    references are media, not authored prose; their session end is not a user-edit state.

    ARCH: the record id is deterministic — uuid5 over (document_id, editor_id) — so the
    UPSERT keys on a stable id. Why NOT SELECT-then-CREATE: that is a check-then-act race
    (two concurrent session-end triggers for the same user, or read-after-write visibility
    lag across SurrealDB WebSocket connections) that produced duplicate last-session rows.
    UPSERT-by-id is a single atomic statement that creates-or-updates exactly one row per
    (doc, editor), keeping its checkpoint_id stable by construction (mirrors cp_store).
    """
    # INVARIANT: references never get a last-session backup.  Why: references are derived/imported content (is_reference=true), not user-authored session state — backing them up has no restore value and clutters the checkpoint store.
    if is_reference:
        return None

    # Deterministic id: one stable record per (document, editor). uuid5 yields a proper
    # UUID (matches the checkpoints id convention) while being reproducible across
    # replicas/triggers, so concurrent upserts collapse to the same row.
    cp_id = str(uuid5(NAMESPACE_URL, f"last-session:{document_id}:{editor_id}"))
    checkpoint = await create_checkpoint(
        document_id=document_id,
        content=content,
        tables_json=tables_json,
        label=LABEL_LAST_SESSION,
        comment=None,
        created_by=editor_id,
        id=cp_id,
    )
    # user_name is NOT a stored checkpoints field (SCHEMAFULL; the GET /checkpoints
    # route resolves it from `users` by created_by). Attach it to the emitted payload
    # so the live snapshot-created event carries the editor's name without a re-fetch.
    checkpoint["user_name"] = editor_name

    safe_cp = json_safe(checkpoint)
    await event_bus.emit("checkpoint_created", entity_type="doc", entity_id=document_id,
                         event={"type": "checkpoint_created", "checkpoint": safe_cp})

    logger.info("Last-session backup upserted: doc=%s editor=%s", document_id, editor_name)
    return checkpoint


async def maybe_backup_on_content_loss(
    document_id: str, new_content: str, *,
    baseline_content: str | None = None,
    baseline_tables_json: str | None = None,
    new_tables_json: str | None = None,
    is_reference: bool = False,
) -> dict | None:
    """Create auto-backup when valuable existing text or table cells are about to be lost.

    Three gates: baseline must be long enough to matter, then count the
    chars lost by the words that disappeared, then check danger thresholds.
    When baseline_content is provided (from collab session cache), skips the DB read.

    INVARIANT: the baseline is ALWAYS the raw anchor-form text + its paired
    tables_json.
    Why: the loss backup pairs BASELINE text with BASELINE tables — by the time the
    loss task runs the tables map has already mutated, so a fresh capture would pair
    baseline text with current tables → anchor↔id drift.

    ``baseline_content`` is the prior content text captured at flush;
    ``baseline_tables_json`` is the tables state captured on the SAME flush as
    baseline_content (session._last_flushed_tables_json); the caller (session flush)
    caches both on the same flush. The no-baseline
    fallback (baseline_content is None) derives BOTH from the persisted Y.Doc via
    capture_live_state — never from the GFM-derived documents.content, which would store
    dead pipe text on restore.
    """
    # INVARIANT: references never auto-backup (loss or handoff).
    # Why: references are media, not authored prose (user rule). Callers that hold the
    # doc (collab session, REST PATCH) pass is_reference directly; the no-baseline
    # branch below re-checks via the DB as a fallback.
    if is_reference:
        return None

    db = await get_db()
    baseline = await _loss_baseline(document_id, baseline_content, baseline_tables_json)
    if baseline is None:
        return None

    loss = _dangerous_loss(*baseline, new_content, new_tables_json)
    if loss is None:
        return None
    chars_lost, shrank = loss
    if await _is_redundant_loss_backup(db, document_id, *baseline):
        return None

    return await _write_loss_backup(
        document_id, *baseline, chars_lost=chars_lost, shrank=shrank,
    )


async def _loss_baseline(
    document_id: str, baseline_content: str | None, baseline_tables_json: str | None,
) -> tuple[str, str | None] | None:
    """The caller's captured baseline, else the persisted one; None for a reference."""
    if baseline_content is not None:
        return baseline_content, baseline_tables_json
    derived = await _derive_loss_baseline(document_id)
    if derived is None:
        return None
    derived_content, live_tables_json = derived
    if baseline_tables_json is None:
        baseline_tables_json = live_tables_json
    return derived_content, baseline_tables_json


def _protected_parts(content: str, tables_json: str | None) -> dict[str, str]:
    """What a person can lose: the text under "", the cell text of each table under its id."""
    parts = {"": content}
    tables = json.loads(tables_json or "{}")
    if not tables:
        return parts
    # WHY only anchored tables: a model can outlive its anchor in the text, and the
    # person no longer sees that table. Widths and merges are not a loss.
    for table_id in extract_table_labels(content):
        if table := tables.get(table_id):
            parts[table_id] = "\n".join(cell for row in table["rows"] for cell in row if cell)
    return parts


def _parts_length(parts: dict[str, str]) -> int:
    return sum(map(len, parts.values()))


def _protected_length(content: str, tables_json: str | None) -> int:
    """Length of the text plus the cells of the tables it shows."""
    return _parts_length(_protected_parts(content, tables_json))


def _dangerous_loss(
    baseline_content: str, baseline_tables_json: str | None,
    new_content: str, new_tables_json: str | None,
) -> tuple[int, bool] | None:
    """(chars lost, did it shrink) when the change crosses a danger threshold, else None.

    ``new_tables_json`` None = the change left the tables as they were (the REST PATCH
    writes only text).
    """
    if new_tables_json is None:
        new_tables_json = baseline_tables_json
    old_parts = _protected_parts(baseline_content, baseline_tables_json)
    new_parts = _protected_parts(new_content, new_tables_json)
    baseline_len = _parts_length(old_parts)
    if baseline_len < BACKUP_MIN_CONTENT:
        return None
    # WHY: a part equal on both sides cannot change the count; leaving it out keeps a
    # cell edit from rescanning a large text. The rest is counted together, so a row
    # moved to another table, or text moved into one, is not a loss.
    chars_lost = _count_chars_lost(
        "\n".join(part for key, part in old_parts.items() if new_parts.get(key) != part),
        "\n".join(part for key, part in new_parts.items() if old_parts.get(key) != part),
    )
    if chars_lost is None:
        return None
    loss_ratio = chars_lost / baseline_len
    if chars_lost < BACKUP_DANGEROUS_ABSOLUTE and loss_ratio < BACKUP_DANGEROUS_RATIO:
        return None
    return chars_lost, baseline_len > _parts_length(new_parts)


async def _is_redundant_loss_backup(
    db, document_id: str, baseline_content: str, baseline_tables_json: str | None,
) -> bool:
    """True when the dedup window or the latest checkpoint already holds this state."""
    if await _has_recent_auto_backup(db, document_id):
        return True
    content_hash = _compute_hash(baseline_content)
    # INVARIANT: no adjacent-duplicate auto-backup — skip CREATE when text and tables ==
    # latest checkpoint. Why: user rule — an identical backup that fell OUTSIDE the
    # time window above must still not be stored twice in a row.
    return await _is_dup_of_latest(db, document_id, content_hash, baseline_tables_json)


async def _derive_loss_baseline(document_id: str) -> tuple[str, str | None] | None:
    """The persisted anchor-form baseline + its tables; None for a reference."""
    # WHY fetch_one here: only to honor the references-never-backup rule.
    # capture_live_state returns (text, tables) — not is_reference — so a
    # reference edited with an unknown baseline still bails here. This is a
    # cheap read; the expensive Y.Doc load below runs only for real documents.
    doc = await fetch_one("documents", document_id)
    # INVARIANT: reference-documents do NOT participate in auto-checkpointing.  Why: a reference row is derived/imported (is_ref_row), not user-authored — checkpointing it has no restore value, so it's skipped before any backup is created.
    if doc and is_ref_row(doc):
        return None
    # INVARIANT(corruption): the baseline is ALWAYS the raw anchor-form text, NEVER the
    # derived documents.content. Why: documents.content is the GFM read-model where
    # expand_tables already inlined each table as a pipe table; storing it as a
    # checkpoint baseline makes a restore rebuild dead, non-editable GFM text
    # instead of the `![label](table:id)` anchor + lossless tables_json. The
    # persisted Y.Doc is the authoritative anchor-form source. capture_live_state
    # reads the content text AND tables_json from the SAME loaded doc so anchors ↔
    # table ids stay paired (the capture-timing invariant). This branch is the
    # worker's last-resort derivation (the hot path always passes a captured
    # baseline); document this against the cp_store "worker never touches Y.Doc"
    # invariant — that one guards *capture pairing*, not this last-resort read.
    from ydoc_store import capture_live_state
    return await capture_live_state(document_id)


def _count_chars_lost(baseline_content: str, new_content: str) -> int | None:
    """Characters lost or replaced; None when the change is whitespace-only."""
    chars_lost = max(0, len(baseline_content) - len(new_content))
    if chars_lost >= BACKUP_DANGEROUS_ABSOLUTE:
        return chars_lost
    # Gate 2a: whitespace-only fast-path.
    # If the two contents are equal after normalizing all whitespace (indent,
    # runs of spaces/newlines, CRLF), changed chars = 0 → no content-loss backup.
    if _WS_NORM.sub('', baseline_content) == _WS_NORM.sub('', new_content):
        return None
    missing = Counter(_LOSS_TOKEN.findall(baseline_content))
    missing.subtract(_LOSS_TOKEN.findall(new_content))
    # WHY: pure length diff misses same-length replacements (select-all + paste).
    # WHY +1: a word takes the space next to it along; without it a replacement just
    # over the threshold counts below it.
    words_lost = sum(
        count * (len(token) + 1 if _WORD.match(token) else 1)
        for token, count in missing.items() if count > 0
    )
    # INVARIANT: loss is counted by the words that disappeared from text and tables, never by
    # the first…last-diff span; whitespace-only reformatting is not a loss, and neither is moved text.
    # Why: the span over-counts scattered indent edits and fired spurious 41 KB backups
    # (doc 9b73b302); text that only changed its place is still in the document.
    return max(chars_lost, words_lost)


async def _has_recent_auto_backup(db, document_id: str) -> bool:
    """True when an auto-backup row for the document falls inside the dedup window."""
    _dedup_ms = int(AUTO_BACKUP_DEDUP_WINDOW_SEC * 1000)
    # WHY: dedup window applies ONLY to label='auto-backup' and is derived
    # from FLUSH_INTERVAL_SEC. Why: agent-edit pre-checkpoint and the subsequent
    # auto-backup target the same content within one flush cycle; both would
    # otherwise persist. Manual user checkpoints (any other label) are never
    # deduped — losing one is data loss. Window = 2 * FLUSH_INTERVAL_SEC + 1s
    # slack tracks the flush cycle automatically. Check runs AFTER cheap gates so
    # we don't query for no-op flushes.
    # Label is passed as a param (\$label), not string-interpolated.
    recent = await db.query(
        f"SELECT VALUE count() FROM checkpoints "
        f"WHERE document_id = $did AND label = $label "
        f"AND created_at > time::now() - {_dedup_ms}ms "
        f"AND deleted_at IS NONE "
        f"GROUP ALL",
        {"did": document_id, "label": LABEL_AUTO_BACKUP},
    )
    # INVARIANT: this dedup is what lets two backup writers coexist — the REST PATCH
    # inline path and auto_backup_loss_task (worker) can both target the same document;
    # identical content within the window collapses to one checkpoint. Why: the hot
    # collab-flush backup was moved to the worker (Phase F); the REST PATCH and
    # editor-handoff paths stayed inline, and both can race the worker on the same doc.
    return bool(recent and recent[0] > 0)


async def _write_loss_backup(
    document_id: str, baseline_content: str, baseline_tables_json: str | None,
    *, chars_lost: int, shrank: bool,
) -> dict:
    """Store the baseline as an auto-backup checkpoint and announce it."""
    if shrank:
        _comment = f"Auto-backup ({chars_lost} chars lost)"
    else:
        _comment = f"Auto-backup ({chars_lost} chars changed)"
    checkpoint = await create_checkpoint(
        document_id=document_id,
        content=baseline_content,
        tables_json=baseline_tables_json,
        label=LABEL_AUTO_BACKUP,
        comment=_comment,
        created_by=None,
    )

    safe_cp = json_safe(checkpoint)
    await event_bus.emit("checkpoint_created", entity_type="doc", entity_id=document_id,
                         event={"type": "checkpoint_created", "checkpoint": safe_cp})

    logger.info("Content-loss backup: doc=%s chars_lost=%d", document_id, chars_lost)
    return checkpoint


async def validate_checkpoint_integrity(checkpoint_id: str, record: dict | None = None) -> dict:
    """Verify checkpoint content integrity against stored hash.

    Returns {valid: bool/null, checkpoint_id, stored_hash, computed_hash}.
    Legacy checkpoints without hash return {valid: null, reason: "no_hash"}.

    Pass `record` when the caller already fetched the checkpoint (backend rule:
    reduce reads, don't add them) — otherwise it is loaded here.
    """
    if record is None:
        record = await fetch_one("checkpoints", checkpoint_id)
    if not record:
        return {"valid": None, "checkpoint_id": checkpoint_id, "reason": "not_found"}

    stored_hash = record.get("content_hash")
    content_ref = record.get("content_ref")

    # Resolve via the single shared helper (resolve_checkpoint_content). When the
    # blob is unreadable and no inline fallback exists, it raises BlobUnavailable — we
    # surface that as `reason: blob_unreadable` (valid: None) so restore returns 503
    # (transient, NOT corruption's 409) and the diagnostic /validate reports the real
    # cause. Hashing the empty fallback here would compute hash("") != stored_hash →
    # valid: False → a false "corrupted" diagnosis. Skip the tables check in this
    # branch — restore would fail resolving the blob regardless.
    if content_ref:
        try:
            content = await resolve_checkpoint_content(record)
        except BlobUnavailable:
            return {
                "valid": None,
                "checkpoint_id": checkpoint_id,
                "reason": "blob_unreadable",
                "stored_hash": stored_hash,
            }
    else:
        content = record.get("content") or ""

    if stored_hash is None:
        # No content hash → content is legacy-pass, but tables_hash may still be present
        # (partial migration). Fall through to the tables check below rather than returning
        # early so a present tables_hash is still validated.
        content_valid = None
    else:
        computed_hash = _compute_hash(content)
        content_valid = stored_hash == computed_hash

    # WHY: validate BOTH fields independently before combining. Why: a partial
    # migration can have content_hash present + tables_hash null (or vice versa); evaluating
    # them together without short-circuiting keeps the mixed-null case correct (a null hash
    # on one field is legacy-pass for THAT field, not a blanket pass). A mismatch on EITHER
    # non-null hash → valid=False (restore already blocks on valid is False).
    tables_stored = record.get("tables_hash")
    tables_json = record.get("tables_json")
    if tables_stored is None:
        tables_valid = None  # legacy-pass for the tables field
    else:
        tables_valid = tables_stored == _compute_hash(tables_json or "")

    if content_valid is None and tables_valid is None:
        return {
            "valid": None,
            "checkpoint_id": checkpoint_id,
            "reason": "no_hash",
        }

    # Combine: a None on one field is a legacy-pass; the combined result is valid only when
    # every present (non-null) hash matches.
    parts: list[bool] = []
    if content_valid is not None:
        parts.append(content_valid)
    if tables_valid is not None:
        parts.append(tables_valid)
    combined = all(parts)

    result: dict = {"valid": combined, "checkpoint_id": checkpoint_id}
    if content_valid is not None:
        result["stored_hash"] = stored_hash
        result["computed_hash"] = _compute_hash(content)
    return result
