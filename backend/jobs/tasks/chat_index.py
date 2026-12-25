"""chat-recall index — reconcile a (user, project)'s chat_chunks against its live messages.

# ARCH: the index is a RECONCILIATION, never a writer hook. The pair task diffs
# the pair's live, indexable messages against chat_chunks by (content_hash,
# model): it purges chunks whose message is gone / deleted, whose session is
# deleted / a note / `unindexed`, or whose hash or model is stale; then embeds
# the pending messages, newest first, up to CHAT_INDEX_RUN_BUDGET chunks. Old
# chunks of a live message are dropped up to CHAT_PURGE_RUN_BUDGET per run, and a
# message is indexed only once none of them is left.
# A turn end posts a run SCOPED to its chat; every other trigger posts a full one.
# A scoped run turns full for its remaining passes once it takes the rerun flag,
# and a run that leaves work behind (budget spent, crash) sets that flag for the next.
# A run RE-PLANS until a pass finds no work or the budget is spent: a trigger
# posted while the run is in flight collapses onto it (same job_id), so the run
# itself must pick up what landed meanwhile. Leftovers past the budget wait for
# the next trigger (full, see above) or the hourly sweep — the task never re-enqueues itself (a
# self-post under the same job_id collapses onto the running job, jobs/pool.py).
# While the skill is disabled or embeddings are unconfigured nothing is
# embedded, but what is no longer indexable is still purged. Writers only post
# the trigger (chat_sessions.recall.schedule_chat_index).
"""
from __future__ import annotations

import logging
from itertools import batched

import settings
from agent_config_load import instance_skill_disabled
from chat_sessions.conversation import origin_of
from chat_sessions.recall import (
    CHAT_RECALL_SKILL,
    leave_rerun,
    schedule_chat_index,
    take_rerun,
)
from content_hash import hash_content
from markdown_chunker import chunk_markdown
from vector_purge import purge_chunks

import embeddings
from db import get_db

logger = logging.getLogger(__name__)

# Chunks written per pair run (embedded or reused). A cold corpus drains over
# the next triggers and hourly sweeps instead of one provider burst.
CHAT_INDEX_RUN_BUDGET = 200
# Superseded chunks (old text or model of a live message) dropped per pair run.
# Why a cap: after a model change every pair is posted at once, and uncapped
# paced purges sharing one lock would hold all worker slots for many minutes.
CHAT_PURGE_RUN_BUDGET = 1000
# Plan passes per run; only bounds a writer that keeps landing messages faster
# than the run drains them.
CHAT_INDEX_MAX_PASSES = 5


async def _live_messages(
    db, user_id: str, project_id: str, chat_id: str | None = None,
) -> list[dict]:
    """The pair's indexable messages: live, non-empty, in a live non-note,
    non-`unindexed` session the user owns in this project (only `chat_id`'s when
    given). Each row carries its
    text's `content_hash` (content_hash.hash_content, computed by the DB), never
    the text: only what is about to be embedded is loaded (_contents).

    WHY no documents.chats_unindexed filter: hidden-document chats stay
    indexed — inside-subtree viewers and digest both search them through the
    same index; filtering here would silently kill both (the hide is a
    read-time predicate in recall_search.visible_sessions).
    """
    # DEBT: every search (index_coverage) and every full reconcile makes the
    # DB hash the pair's whole message corpus — O(corpus) per call; a stored
    # per-message hash would spare it. Why deferred: hashing in the DB is fast
    # enough at today's corpora, and the full diff is what keeps the index a
    # disposable, self-healing cache.
    sessions = await db.query(
        "SELECT meta::id(id) AS sid FROM chat_sessions "
        "WHERE user_id = $uid AND project_id = $pid AND deleted_at IS NONE "
        "AND is_note = false AND unindexed = false",
        {"uid": user_id, "pid": project_id},
    ) or []
    sids = [s["sid"] for s in sessions if chat_id in (None, s["sid"])]
    if not sids:
        return []
    # WHY blank is a column, not a WHERE: a function call in the WHERE costs
    # SurrealDB its pre-decode filter and makes a small pair's read 3x slower.
    rows = await db.query(
        "SELECT meta::id(id) AS id, chat_id, role, created_at, origin_id, "
        "crypto::sha256(content) AS content_hash, string::trim(content) = '' AS blank "
        "FROM messages WHERE chat_id IN $sids AND deleted_at IS NONE",
        {"sids": sids},
    ) or []
    return [r for r in rows if not r["blank"]]


async def _contents(db, message_ids: list[str]) -> dict[str, str]:
    """`message id → text` for the still-live messages among `message_ids`."""
    rows = await db.query(
        "SELECT meta::id(id) AS id, content "
        "FROM $ids.map(|$x| type::record('messages', $x)) WHERE deleted_at IS NONE",
        {"ids": message_ids},
    ) or []
    return {r["id"]: r["content"] for r in rows}


def _chunk_scope(user_id: str, project_id: str, chat_id: str | None) -> tuple[str, dict]:
    """`(WHERE clause, params)` for the pair's chat_chunks, one chat's when given."""
    where, params = "user_id = $uid AND project_id = $pid", {"uid": user_id, "pid": project_id}
    if chat_id is None:
        return where, params
    return f"{where} AND chat_id = $cid", {**params, "cid": chat_id}


async def plan_chat_index(
    db, user_id: str, project_id: str, model: str, chat_id: str | None = None,
) -> tuple[list[dict], list[dict]]:
    """`(pending messages newest first, stale chunks as {id, message_id})` for the
    pair, or for its one chat `chat_id`.

    A message is indexed iff it has chunks and every one carries its current
    content hash and the current model; any stale chunk re-queues the WHOLE
    message (all its chunks are dropped), so a message is never half-indexed.
    """
    messages = await _live_messages(db, user_id, project_id, chat_id)
    fresh, outdated = await _fresh_and_outdated(
        db, messages, user_id, project_id, model, chat_id)
    where, params = _chunk_scope(user_id, project_id, chat_id)
    stale = await db.query(
        "SELECT meta::id(id) AS id, message_id FROM chat_chunks "
        f"WHERE {where} AND message_id IN $mids",
        {**params, "mids": sorted(outdated)},
    ) or [] if outdated else []
    pending = [m for m in messages if m["id"] not in fresh]
    pending.sort(key=lambda m: str(m.get("created_at") or ""), reverse=True)
    return pending, stale


async def index_coverage(
    db, user_id: str, project_id: str, model: str, exclude_chat_ids: set[str],
    only_chat_ids: set[str] | None = None,
) -> tuple[int, int]:
    """`(indexed, total)` over the pair's indexable messages outside
    `exclude_chat_ids` (and inside `only_chat_ids` when given — the sessions a
    scoped search actually searched) — the same predicate and freshness rule as
    the plan, so a reader's `indexed: N of M` never disagrees with what the task does."""
    messages = [m for m in await _live_messages(db, user_id, project_id)
                if m["chat_id"] not in exclude_chat_ids
                and (only_chat_ids is None or m["chat_id"] in only_chat_ids)]
    fresh, _ = await _fresh_and_outdated(db, messages, user_id, project_id, model)
    return sum(1 for m in messages if m["id"] in fresh), len(messages)


async def _fresh_and_outdated(
    db, messages: list[dict], user_id: str, project_id: str, model: str,
    chat_id: str | None = None,
) -> tuple[set[str], set[str]]:
    """The pair's (or one chat's) message ids that hold chunks, split into fully indexed ones
    and ones whose chunks are all to be dropped."""
    want = {m["id"]: m["content_hash"] for m in messages}
    where, params = _chunk_scope(user_id, project_id, chat_id)
    groups = await db.query(
        "SELECT message_id, content_hash, model FROM chat_chunks "
        f"WHERE {where} GROUP BY message_id, content_hash, model",
        params,
    ) or []
    outdated = {g["message_id"] for g in groups
                if g["content_hash"] != want.get(g["message_id"]) or g["model"] != model}
    return {g["message_id"] for g in groups} - outdated, outdated


async def _stored_vectors(db, hashes: list[str], model: str) -> dict[tuple[str, str], list]:
    """Vectors already stored under (content_hash, model), keyed by
    (content_hash, chunk text) — a branch copy of a message costs no embed."""
    if not hashes:
        return {}
    rows = await db.query(
        "SELECT content_hash, content, embedding FROM chat_chunks "
        "WHERE content_hash IN $hs AND model = $m",
        {"hs": hashes, "m": model},
    ) or []
    return {(r["content_hash"], r["content"]): r["embedding"] for r in rows}


async def _chunk_rows(
    message: dict, texts: list[str], user_id: str, project_id: str, model: str,
    vectors: dict[tuple[str, str], list],
) -> list[dict]:
    """The message's chat_chunks rows; only chunk texts with no stored vector
    reach the embedding API, and their vectors join `vectors` for the run."""
    h = hash_content(message["content"])
    missing = [t for t in dict.fromkeys(texts) if (h, t) not in vectors]
    if missing:
        # Chunks are a document: embedded PLAIN (see the INVARIANT of embed_texts).
        for t, vec in zip(missing, await embeddings.embed_texts(missing), strict=True):
            vectors[(h, t)] = vec
    return [{
        "user_id": user_id, "project_id": project_id,
        "chat_id": message["chat_id"], "message_id": message["id"],
        "origin_key": origin_of(message), "role": message["role"],
        "created_at": message["created_at"], "ord": i, "content": t,
        "content_hash": h, "model": model, "embedding": vectors[(h, t)],
    } for i, t in enumerate(texts)]


async def _index_pending(
    db, pending: list[dict], user_id: str, project_id: str, model: str, budget: int,
) -> int:
    """Embed + write pending messages up to `budget` chunks; returns chunks written.
    One INSERT per message, so a crash never leaves a message half-indexed."""
    max_chars = await settings.get("RETRIEVAL_CHUNK_MAX_CHARS")
    input_max = await settings.get("EMBEDDING_INPUT_MAX_CHARS")
    written = 0
    # WHY batches: a cold corpus has thousands pending and a run writes at most
    # `budget` chunks, so the text past the batch that spends it is never read.
    for batch in batched(pending, CHAT_INDEX_RUN_BUDGET):
        contents = await _contents(db, [m["id"] for m in batch])
        vectors = await _stored_vectors(
            db, sorted({m["content_hash"] for m in batch}), model)
        for message in batch:
            content = contents.get(message["id"]) or ""
            texts = [c.content for c in chunk_markdown(
                content, max_chunk_chars=max_chars, input_max_chars=input_max)]
            if not texts:
                continue
            if written and written + len(texts) > budget:
                return written
            rows = await _chunk_rows(
                {**message, "content": content}, texts, user_id, project_id, model, vectors)
            await db.query("INSERT INTO chat_chunks $rows", {"rows": rows})
            written += len(rows)
    return written


async def _embedding_model() -> str | None:
    """The current EMBEDDING_MODEL, or None when embeddings are unconfigured."""
    try:
        await embeddings._ensure_config()
    except embeddings.EmbeddingConfigError:
        return None
    return await settings.get("EMBEDDING_MODEL")


async def _purge(db, user_id: str, project_id: str, chunk_ids: list[str]) -> None:
    await purge_chunks(db, "chat_chunks", chunk_ids, "user_id = $uid AND project_id = $pid",
                       {"uid": user_id, "pid": project_id})


def _split_stale(
    pending: list[dict], stale: list[dict], budget: int, first: bool,
) -> tuple[list[str], list[str], list[dict]]:
    """`(unindexable chunk ids, superseded chunk ids to drop now, messages free to
    index)`. Superseded chunks go whole messages at a time, in the order of
    `pending`, up to `budget`; the `first` message goes even if it is larger."""
    by_message: dict[str, list[str]] = {}
    for c in stale:
        by_message.setdefault(c["message_id"], []).append(c["id"])
    superseded: list[str] = []
    free: list[dict] = []
    full = False
    for m in pending:
        ids = by_message.pop(m["id"], [])
        if ids:
            full = full or (len(superseded) + len(ids) > budget
                            and not (first and not superseded))
            if full:
                continue
            superseded += ids
        free.append(m)
    # What is left belongs to no indexable message.
    return [i for ids in by_message.values() for i in ids], superseded, free


async def _purge_unindexable(db, user_id: str, project_id: str) -> int:
    """Delete the pair's chunks whose message is no longer indexable; returns
    how many. Needs no model, so it runs while indexing itself is off."""
    # INVARIANT(security): what the user deleted or marked unindexed leaves
    # chat_chunks even while the skill is disabled or embeddings are unconfigured.
    # Why: the read-time predicate keeps it from being served, but a deletion
    # must not leave the text stored for as long as the admin keeps recall off.
    chunks = await db.query(
        "SELECT meta::id(id) AS id, message_id FROM chat_chunks "
        "WHERE user_id = $uid AND project_id = $pid",
        {"uid": user_id, "pid": project_id},
    ) or []
    if not chunks:
        return 0
    live = {m["id"] for m in await _live_messages(db, user_id, project_id)}
    gone = [c["id"] for c in chunks if c["message_id"] not in live]
    await _purge(db, user_id, project_id, gone)
    return len(gone)


async def indexing_state(db) -> tuple[str, str | None]:
    """`(state, model)`: `("on", model)`, or `("skill_disabled" |
    "embeddings_unconfigured", None)` while indexing is off."""
    if await instance_skill_disabled(db, CHAT_RECALL_SKILL):
        return "skill_disabled", None
    model = await _embedding_model()
    if model is None:
        return "embeddings_unconfigured", None
    return "on", model


async def _indexing_model(db) -> str | None:
    """The model to index under, or None while indexing is off (skill disabled
    or embeddings unconfigured)."""
    return (await indexing_state(db))[1]


async def index_chat_messages(
    ctx, user_id: str, project_id: str, chat_id: str | None = None,
) -> None:
    """Reconcile one (user, project) pair's chat_chunks, or only `chat_id`'s — see
    the module ARCH."""
    db = await get_db()
    model = await _indexing_model(db)
    if model is None:
        purged = await _purge_unindexable(db, user_id, project_id)
        if purged:
            logger.info("chat index off user=%s project=%s: purged %d chunks",
                        user_id, project_id, purged)
        return
    # WHY finally: the run may have consumed a flag it did not act on, and the next
    # turn end is scoped — a crash or a spent budget hands the owed full pass on.
    work_left = True
    try:
        work_left = await _reconcile(ctx, db, user_id, project_id, model, chat_id)
    finally:
        if work_left:
            await leave_rerun(ctx)


async def _reconcile(
    ctx, db, user_id: str, project_id: str, model: str, chat_id: str | None,
) -> bool:
    """The run's plan passes; True when it ends with work possibly left."""
    purged = written = superseded = 0
    work_left = True
    # INVARIANT(security): a taken rerun flag drops the chat scope for the rest of the run.
    # Why: the collapsed post may be another chat's «Не запоминать», and a scoped pass
    # would consume its flag without purging that chat (see recall._post_reconcile).
    if await take_rerun(ctx):
        chat_id = None
    for _ in range(CHAT_INDEX_MAX_PASSES):
        pending, stale = await plan_chat_index(db, user_id, project_id, model, chat_id)
        gone, old, free = _split_stale(
            pending, stale, CHAT_PURGE_RUN_BUDGET - superseded, first=not superseded)
        # INVARIANT(security): unindexable chunks go first and in full, outside the cap.
        # Why: a chat marked «Не запоминать» during a run must lose its chunks in that
        # run (see the INVARIANT in recall._post_reconcile), not at the hourly sweep.
        await _purge(db, user_id, project_id, gone)
        await _purge(db, user_id, project_id, old)
        superseded += len(old)
        # WHY the guard: _index_pending writes its first message whatever the
        # budget, and a rerun pass past the budget is owed the purge only.
        wrote = await _index_pending(
            db, free if written < CHAT_INDEX_RUN_BUDGET else [],
            user_id, project_id, model, CHAT_INDEX_RUN_BUDGET - written)
        dropped = len(gone) + len(old)
        purged, written = purged + dropped, written + wrote
        # WHY the rerun flag first: a post that collapsed onto this run (a
        # «Не запоминать» toggle) owes a purge pass even once the write budget
        # is spent — that pass purges and writes nothing (see the INVARIANT in
        # recall._post_reconcile). Stale chunks over the purge cap stay stale by design,
        # so the loop ends on a pass that did nothing, not on an empty plan.
        if await take_rerun(ctx):
            chat_id = None
        elif (not dropped and not wrote) or written >= CHAT_INDEX_RUN_BUDGET:
            work_left = written >= CHAT_INDEX_RUN_BUDGET or len(free) < len(pending)
            break
    else:
        # WHY: the last pass may have consumed the flag of a «Не запоминать» toggle
        # with no pass left to act on it — the purge it owes runs here.
        purged += await _purge_unindexable(db, user_id, project_id)
    if purged or written:
        logger.info("chat index user=%s project=%s: purged %d, wrote %d chunks",
                    user_id, project_id, purged, written)
    return work_left


async def _index_pairs(db) -> set[tuple[str, str]]:
    """Every (user, project) that has an AI chat or still holds chunks."""
    rows = (await db.query(
        "SELECT user_id, project_id FROM chat_sessions "
        "WHERE deleted_at IS NONE AND is_note = false GROUP BY user_id, project_id",
    ) or []) + (await db.query(
        "SELECT user_id, project_id FROM chat_chunks GROUP BY user_id, project_id",
    ) or [])
    return {(r["user_id"], r["project_id"]) for r in rows}


async def pairs_with_work(db, model: str) -> list[tuple[str, str, int, int]]:
    """`(user_id, project_id, pending messages, stale chunks)` for every pair
    whose plan has work — the population the sweep posts and the admin stats
    count, so a number shown is always one a pair task will drain."""
    out = []
    for user_id, project_id in sorted(await _index_pairs(db)):
        pending, stale = await plan_chat_index(db, user_id, project_id, model)
        if pending or stale:
            out.append((user_id, project_id, len(pending), len(stale)))
    return out


async def chat_index_sweep_task(ctx) -> None:
    """Hourly catch-up root: post the pair task for every pair whose plan has
    work (pending messages or stale chunks). While indexing is off it posts
    nothing and purges the unindexable chunks itself; the first sweep after
    re-enable catches up."""
    db = await get_db()
    model = await _indexing_model(db)
    posted = purged = 0
    if model is None:
        for user_id, project_id in sorted(await _index_pairs(db)):
            purged += await _purge_unindexable(db, user_id, project_id)
    else:
        for user_id, project_id, _, _ in await pairs_with_work(db, model):
            await schedule_chat_index(user_id, project_id)
            posted += 1
    if posted or purged:
        logger.info("chat index sweep: posted %d pairs, purged %d chunks", posted, purged)
