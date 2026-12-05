"""Chat topics — a branch's toc seeded from its source's, the toc upsert both paths share, and the one-topic open and close.

# WHY a module of its own: seeding is the one chat-topics step with no model
# call; save_toc lives here so chat_topics imports it without a cycle, and
# close_stored_topic beside it because it is the toc's only other writer. The
# agent-opened topics (`chat_sessions.opened_topics`) are read and written here
# too: they are the other half of what «Left open» and close_topic address.
"""
from __future__ import annotations

import logging

from chat_sessions.conversation import origin_of

from jobs.tasks.chat_topics_answer import THREAD_OUTCOMES, carry_closes

logger = logging.getLogger("jobs.tasks.chat_topics")


async def save_toc(db, chat: dict, user_id: str, project_id: str, model: str,
                   toc: dict, exchanges: list[dict]) -> None:
    """Upsert the toc; labelled_hashes = exchange_hash of each labelled id, aligned.

    A close (`close_topic`) that landed on the stored row while this toc was
    built is carried onto the topic that replaces it (carry_closes)."""
    hashes = {e["id"]: e["hash"] for e in exchanges}
    topics = toc["topics"]
    if topics:
        rows = await db.query(
            "SELECT topics FROM type::record('chat_tocs', $cid)", {"cid": chat["sid"]}) or []
        # INVARIANT(data-loss): a topic closed during a labeller run (minutes) keeps its close through
        # this write when re-created over the same exchanges; one this run CONTINUED takes its fresh outcome.
        # Why: the UPSERT below replaces the whole row — without the carry the topic would come
        # back as it was labelled, open, in every later chat, and the user's words would be lost.
        topics = carry_closes(topics, (rows[0] if rows else {}).get("topics") or [])
    await db.query(
        "UPSERT type::record('chat_tocs', $cid) CONTENT $row",
        {"cid": chat["sid"], "row": {
            "user_id": user_id, "project_id": project_id, "chat_id": chat["sid"],
            "model": model,
            "frozen_ids": toc["frozen_ids"], "labelled_ids": toc["labelled_ids"],
            "labelled_hashes": [hashes[m] for m in toc["labelled_ids"]],
            "topics": topics,
            "version": toc.get("version") or 1,
        }},
    )


async def close_stored_topic(db, chat_id: str, first_id: str, title: str, outcome: str,
                             closed_in: str, closed_at: str) -> bool:
    """Close one OPEN stored topic in place — the one at `first_id` titled `title`,
    the two a toc holds one topic by — with `outcome`, `closed_at` (ISO) and
    `closed_in`; True when this call is what closed it.

    False: the row is gone, or the topic no longer matches — already closed,
    re-titled or re-labelled since the caller read it.

    # INVARIANT(data-loss): the close is ONE conditional statement on the stored row, never
    # a read-modify-write of `topics`.
    # Why: the labeller UPSERTs the whole row; a close writing back an array it had read
    # a moment earlier would erase a toc saved in between while `labelled_ids` still
    # claimed those exchanges labelled — they would never be labelled again.
    """
    # WHY `++` (object union) and not `.merge()` / `object::merge` / `{ ...$t }`: none of
    # those parse or run on the deployed SurrealDB — probed, not assumed.
    rows = await db.query(
        "UPDATE type::record('chat_tocs', $cid) SET topics = topics.map(|$t| "
        "IF $t.message_ids[0] = $mid AND $t.title = $title AND $t.outcome INSIDE $open "
        "AND $t.closed_at IS NONE AND $t.outcome_quote IS NOT NONE "
        "THEN $t ++ {outcome: $outcome, closed_at: $at, closed_in: $by} ELSE $t END) "
        "RETURN AFTER",
        {"cid": chat_id, "mid": first_id, "title": title, "open": list(THREAD_OUTCOMES),
         "outcome": outcome, "at": closed_at, "by": closed_in},
    ) or []
    topics = (rows[0].get("topics") or []) if rows else []
    return any(t.get("closed_in") == closed_in and t.get("closed_at") == closed_at for t in topics)


async def topics_with_opened(db, chat_ids: list[str]) -> dict[str, list[dict]]:
    """Per chat id, its labelled topics followed by the topics the agent opened in it
    (`opened_topics`, each shaped as a topic: `message_ids` = `[message_id]`,
    `opened: true`). Callers pass ids already admitted by `visible_sessions`."""
    if not chat_ids:
        return {}
    ids = sorted(set(chat_ids))
    tocs = await db.query(
        "SELECT meta::id(id) AS cid, topics FROM $ids.map(|$x| type::record('chat_tocs', $x))",
        {"ids": ids}) or []
    sessions = await db.query(
        "SELECT meta::id(id) AS cid, opened_topics FROM $ids.map(|$x| type::record('chat_sessions', $x))",
        {"ids": ids}) or []
    out: dict[str, list[dict]] = {cid: [] for cid in ids}
    for r in tocs:
        if r.get("cid") in out:
            out[r["cid"]].extend(r.get("topics") or [])
    for r in sessions:
        if r.get("cid") in out:
            out[r["cid"]].extend({**o, "message_ids": [o["message_id"]], "opened": True}
                                 for o in r.get("opened_topics") or [] if o.get("message_id"))
    return out


async def store_opened_topic(db, session_id: str, entry: dict) -> bool:
    """Append `entry` (`{message_id, title, outcome, outcome_quote, opened_by,
    opened_at}`) to the session's `opened_topics` unless an open entry with the
    same message and title is already there; True when this call added it.
    One conditional statement, as close_stored_topic."""
    rows = await db.query(
        "UPDATE type::record('chat_sessions', $sid) SET opened_topics = "
        "IF (opened_topics ?? []).any(|$t| $t.message_id = $e.message_id AND $t.title = $e.title "
        "AND $t.closed_at IS NONE) THEN opened_topics ELSE (opened_topics ?? []).append($e) END "
        "RETURN AFTER",
        {"sid": session_id, "e": entry}) or []
    kept = (rows[0].get("opened_topics") or []) if rows else []
    return any(t.get("opened_at") == entry["opened_at"] and t.get("message_id") == entry["message_id"]
               for t in kept)


async def close_opened_topic(db, chat_id: str, first_id: str, title: str, outcome: str,
                             closed_in: str, closed_at: str) -> bool:
    """close_stored_topic over the session's `opened_topics` entry at `first_id`
    titled `title`; True when this call is what closed it."""
    rows = await db.query(
        "UPDATE type::record('chat_sessions', $cid) SET opened_topics = (opened_topics ?? []).map(|$t| "
        "IF $t.message_id = $mid AND $t.title = $title AND $t.closed_at IS NONE "
        "THEN $t ++ {outcome: $outcome, closed_at: $at, closed_in: $by} ELSE $t END) "
        "RETURN AFTER",
        {"cid": chat_id, "mid": first_id, "title": title,
         "outcome": outcome, "at": closed_at, "by": closed_in}) or []
    kept = (rows[0].get("opened_topics") or []) if rows else []
    return any(t.get("closed_in") == closed_in and t.get("closed_at") == closed_at for t in kept)


def seed_toc(source: dict, origins: dict[str, str], exchanges: list[dict]) -> dict | None:
    """A branch's toc from its source's stored toc, or None when nothing maps.

    A source labelled id maps to the branch exchange whose user row has the
    same origin (`origins` = source id → origin_of) AND whose exchange_hash
    equals the source's STORED hash for it; a topic with an unmapped id is
    dropped (prune_toc's rule). `exchanges` = the branch's light exchanges.

    WHY the stored hash and not the source's verify: the source is not
    labelled once the branch is its thread's newest, so an edit made to it
    before the fork may not be pruned yet — hashes recomputed from the branch
    would bless a copied synopsis of edited-away text (see the
    INVARIANT(security) in verify_tocs)."""
    by_origin = {origin_of(e["user"]): e for e in exchanges}
    labelled = source.get("labelled_ids") or []
    stored = dict(zip(labelled, source.get("labelled_hashes") or []))
    mapped: dict[str, dict] = {}
    for m in labelled:
        ex = by_origin.get(origins.get(m, ""))
        if ex is not None and m in stored and ex["hash"] == stored[m]:
            mapped[m] = ex

    def copied(t: dict) -> dict:
        # WHY the same map covers the facts: a fact's message_id is always one of its
        # topic's message_ids (parse_topics), and the topic is kept only when all of
        # them map.
        facts = t.get("facts") or []
        return {**t, "message_ids": [mapped[m]["id"] for m in t["message_ids"]],
                **({"facts": [{**f, "message_id": mapped[f["message_id"]]["id"]} for f in facts]}
                   if facts else {})}

    topics = [copied(t) for t in source.get("topics") or [] if all(m in mapped for m in t["message_ids"])]
    if not topics:
        return None
    kept = {m for t in topics for m in t["message_ids"]}
    by_id = {e["id"]: e for e in exchanges}
    ids = [e["id"] for e in exchanges if e["id"] in kept]
    frozen = {mapped[m]["id"] for m in source.get("frozen_ids") or [] if m in mapped}
    return {"topics": topics, "labelled_ids": ids,
            "labelled_hashes": [by_id[m]["hash"] for m in ids],
            "frozen_ids": [m for m in ids if m in frozen], "model": source.get("model"),
            "version": source.get("version") or 1}


async def seed_branch_tocs(db, user_id: str, project_id: str, chats: list[dict]) -> int:
    """Seed every labelled branch with no toc whose source has one (seed_toc);
    returns how many were seeded. No model call."""
    forks = {c["sid"]: c for c in chats if c.get("forked_from")}
    if not forks:
        return 0
    params = {"uid": user_id, "pid": project_id}
    have = await db.query(
        "SELECT chat_id FROM chat_tocs WHERE user_id = $uid AND project_id = $pid "
        "AND chat_id IN $ids", {**params, "ids": sorted(forks)},
    ) or []
    for r in have:
        forks.pop(r["chat_id"], None)
    if not forks:
        return 0
    # WHY the user filter on the source too: a toc is its owner's labelling;
    # a branch is only ever seeded from a toc of the same user.
    sources = {t["chat_id"]: t for t in await db.query(
        "SELECT chat_id, labelled_ids, labelled_hashes, frozen_ids, topics, model, version FROM chat_tocs "
        "WHERE user_id = $uid AND project_id = $pid AND chat_id IN $ids",
        {**params, "ids": sorted({c["forked_from"] for c in forks.values()})},
    ) or []}
    if not sources:
        return 0
    rows = await db.query(
        "SELECT meta::id(id) AS id, origin_id FROM $ids.map(|$x| type::record('messages', $x))",
        {"ids": sorted({m for t in sources.values() for m in t.get("labelled_ids") or []})},
    ) or []
    origins = {r["id"]: origin_of(r) for r in rows if r.get("id")}
    seeded = 0
    for chat in forks.values():
        source = sources.get(chat["forked_from"])
        toc = seed_toc(source, origins, chat["exchanges"]) if source else None
        if toc is None:
            continue
        await save_toc(db, chat, user_id, project_id, toc["model"], toc, chat["exchanges"])
        seeded += 1
        logger.info("chat topics: toc of branch %s seeded from %s — %d topics, no model call",
                    chat["sid"], chat["forked_from"], len(toc["topics"]))
    return seeded
