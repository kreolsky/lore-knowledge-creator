"""Memory candidates — the facts a person's chats established, listed for them to approve into shared memory.

# ARCH: a VIEW over `chat_tocs`, computed per request, never a second store of the facts. The
# labeller (jobs/tasks/chat_topics.py) records facts per chat; chat_memory.persona_chats picks the
# chats a viewer may draw from; here their facts are checked against the live messages, given a
# stable id, compared with each other and with the stored memory, and the top is served. What the
# person deleted, edited or hid leaves the list at the next request with nothing to clean up. The
# server never merges candidates: a repeat is a hint, the person decides. Only that decision is
# stored (memory_candidate_decisions: the id, never the text); the facts themselves are saved by
# memory.apply.apply_chat_verdicts, which takes each candidate's chat as the source from here.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time

import settings
from agent_config_load import memory_personas
from chat_memory import persona_chats
from chat_sessions.conversation import origin_of
from chat_sessions.recall_search import live_rows
from content_hash import hash_content
from fastapi import HTTPException
from persona_settings import parse_persona

import embeddings
from db import iso_str
from jobs.tasks.chat_topics import clip, light_exchanges, prune_toc
from jobs.tasks.chat_topics_answer import fold, without_quoted

logger = logging.getLogger(__name__)

#: How many of the newest candidates are embedded and compared per request.
COMPARED_MAX = 300
SERVED_MAX = 20
#: With the row's own id this makes the 20 ids one saved verdict may carry.
SIMILAR_MAX = 19
USER_MESSAGE_CHARS = 500


def candidate_id(origin: str, text: str) -> str:
    """The candidate's id: its message's origin and its folded text — the same in every
    branch copy of the message (origin_of), with nothing stored."""
    return hash_content(f"{origin}\x1f{fold(text)}")[:16]


async def _personal_allowed(db, persona_ids: set[str]) -> set[str]:
    """The personas among `persona_ids` whose header lets personal facts be offered."""
    ids = sorted(persona_ids - {""})  # Default has no document, so no header
    if not ids:
        return set()
    rows = await db.query(
        "SELECT meta::id(id) AS id, content FROM $ids.map(|$x| type::record('documents', $x)) "
        "WHERE deleted_at IS NONE", {"ids": ids},
    ) or []
    return {r["id"] for r in rows if parse_persona(r.get("content") or "").memory_candidates_personal}


def _chat_facts(chat: dict, exchanges: list[dict]) -> list[dict]:
    """One row per fact of the chat's topics that still match its live messages."""
    # INVARIANT(security): the stored toc is pruned against the live messages on every read.
    # Why: only the worker prunes the stored one, so between its runs a fact of an edited or
    # deleted message is still there — and it must not be offered for shared memory.
    toc = prune_toc(chat, exchanges)
    users = {e["id"]: e["user"] for e in exchanges}
    return [
        {"candidate_id": candidate_id(origin_of(users[f["message_id"]]), f["text"]),
         "text": f["text"], "personal": topic.get("kind") == "personal",
         "created_at": users[f["message_id"]].get("created_at"),
         "message_id": f["message_id"], "chat_id": chat["sid"], "chat_title": chat["title"],
         "roots": {chat["root"]}}
        for topic in (toc or {}).get("topics") or [] if topic.get("kind") != "smalltalk"
        for f in topic.get("facts") or []
    ]


async def _decided(db, user_id: str, project_id: str) -> set[str]:
    """The candidate ids this person already accepted or rejected in the project."""
    return set(await db.query(
        "SELECT VALUE candidate_id FROM memory_candidate_decisions "
        "WHERE user_id = $uid AND project_id = $pid", {"uid": user_id, "pid": project_id}) or [])


async def gather_candidates(
    db, *, session_id: str, session: dict, user_id: str, project_id: str,
) -> list[dict]:
    """Every candidate the person may still decide on from this chat, newest first, one per
    id; `roots` = the conversations that hold it."""
    personas = await memory_personas(db, user_id, project_id)
    # see INVARIANT in chat_memory.persona_chats
    picked, _, visible = await persona_chats(
        db, session_id=session_id, session=session, user_id=user_id,
        project_id=project_id, persona_ids=personas)
    holding = [c for c in picked if any(t.get("facts") for t in c["topics"])]
    exchanges = await light_exchanges(db, sorted(c["sid"] for c in holding))
    allowed = await _personal_allowed(db, {c["origin_persona_id"] for c in holding})
    rows: dict[str, dict] = {}
    withheld: set[str] = set()
    for chat in holding:
        for row in _chat_facts(chat, exchanges.get(chat["sid"], ([], ""))[0]):
            # INVARIANT(security): a fact is withheld when ANY of its copies is personal and
            # that chat's persona does not allow it. Why: one message can hold the same text
            # under two topics, and the other topic's kind must not carry it into shared memory.
            if row.pop("personal") and chat["origin_persona_id"] not in allowed:
                withheld.add(row["candidate_id"])
            held = rows.setdefault(row["candidate_id"], row)
            held["roots"] |= row["roots"]
    decided = await _decided(db, user_id, project_id) if rows else set()
    found = [r for cid, r in rows.items() if cid not in withheld and cid not in decided]
    logger.info("memory candidates session=%s personas=%d visible=%d picked=%d holding=%d "
                "found=%d personal_withheld=%d decided=%d", session_id, len(personas), visible,
                len(picked), len(holding), len(found), len(withheld), len(decided & rows.keys()))
    return sorted(found, key=lambda r: str(r["created_at"] or ""), reverse=True)


def _similar_pairs(vectors: list[list[float]], threshold: float) -> list[list[tuple[float, int]]]:
    """Per vector, `(cosine, index)` of the others at or above `threshold`, closest first."""
    # WHY normalised once and sumprod: memory.dedup._cosine recomputes both norms per pair in a
    # Python loop, and 300 rows are ~45 000 pairs. A zero vector stays zero: similar to nothing.
    unit = []
    for v in vectors:
        norm = math.sqrt(math.sumprod(v, v))
        unit.append([x / norm for x in v] if norm else v)
    near: list[list[tuple[float, int]]] = [[] for _ in unit]
    for i, a in enumerate(unit):
        for j in range(i):
            score = math.sumprod(a, unit[j])
            if score >= threshold:
                near[i].append((score, j))
                near[j].append((score, i))
    return [sorted(pairs, reverse=True) for pairs in near]


async def _compare(rows: list[dict]) -> list[list[float]] | None:
    """Set `similar` and `chats` on `rows` (newest first) and order them by `chats`;
    returns the vectors in the new order, None when the embedding call failed."""
    try:
        vectors = await embeddings.embed_texts([r["text"] for r in rows])
    except Exception:  # noqa: BLE001 — the embedding service; the answer says `unavailable`
        logger.exception("memory candidates: embedding failed — served without comparison")
        return None
    threshold = await settings.get("MEMORY_DUPLICATE_FACT_THRESHOLD")
    near = await asyncio.to_thread(_similar_pairs, vectors, threshold)
    for row, pairs in zip(rows, near):
        row["similar"] = [
            {"candidate_id": o["candidate_id"], "text": o["text"], "date": _date(o), "chat_id": o["chat_id"]}
            for o in (rows[j] for _, j in pairs[:SIMILAR_MAX])]
        row["chats"] = len(row["roots"].union(*(rows[j]["roots"] for _, j in pairs)))
    order = sorted(range(len(rows)), key=lambda i: -rows[i]["chats"])  # stable: newest first within a count
    rows[:] = [rows[i] for i in order]
    return [vectors[i] for i in order]


def _date(row: dict) -> str:
    return iso_str(row["created_at"], default="", passthrough_str=True)[:10]


async def _served(db, rows: list[dict], vectors: list[list[float]] | None, project_id: str) -> list[dict]:
    """The answer's rows: the person's live message and the nearest stored fact added."""
    live = await live_rows(db, {r["message_id"] for r in rows}, {r["chat_id"]: r for r in rows})
    near = await asyncio.gather(*(
        embeddings.nearest_memory_facts(project_id=project_id, query_vec=v, limit=1)
        for v in vectors or []))
    served = []
    for i, r in enumerate(rows):
        if r["message_id"] not in live:  # deleted since the gather read it
            continue
        row = {k: r[k] for k in ("candidate_id", "text", "message_id", "chat_id", "chat_title")}
        row["user_message"] = clip(without_quoted(live[r["message_id"]].get("content") or ""), USER_MESSAGE_CHARS)
        row["date"] = _date(r)
        if vectors is not None:
            row |= {"chats": r["chats"], "similar": r["similar"]}
            if near[i]:
                fact = near[i][0]
                row["near_fact"] = {"fact_id": fact["id"], "title": fact["title"], "score": fact["score"]}
        served.append(row)
    return served


async def list_candidates(
    db, *, session_id: str, session: dict, user_id: str, project_id: str,
) -> dict:
    """The answer of `list_memory_candidates`: the top SERVED_MAX candidates, `total`, how
    many older ones were `not_compared`, and `similarity`: `compared`, or `unavailable` —
    then the rows are ordered by date and carry no `chats`, `similar` or `near_fact`, so a
    missing comparison never reads as «no repeats»."""
    started = time.monotonic()
    found = await gather_candidates(
        db, session_id=session_id, session=session, user_id=user_id, project_id=project_id)
    gathered = time.monotonic()
    rows = found[:COMPARED_MAX]
    vectors = await _compare(rows)
    compared = time.monotonic()
    served = await _served(db, rows[:SERVED_MAX], vectors and vectors[:SERVED_MAX], project_id)
    logger.info("memory candidates served session=%s total=%d compared=%d served=%d "
                "gather_ms=%d compare_ms=%d serve_ms=%d", session_id, len(found),
                len(rows) if vectors is not None else 0, len(served), (gathered - started) * 1000,
                (compared - gathered) * 1000, (time.monotonic() - compared) * 1000)
    return {"candidates": served, "total": len(found), "not_compared": len(found) - len(rows),
            "similarity": "compared" if vectors is not None else "unavailable"}


async def resolve_candidate_chats(
    db, id_lists: list[list[str]], *, session_id: str, session: dict, user_id: str, project_id: str,
) -> list[list[str]]:
    """Per verdict, the chats its candidate ids came from — the sources of the saved fact.
    400 when an id is not among the candidates open to this person now, or stands in two
    verdicts (one candidate gets one decision)."""
    listed = [cid for ids in id_lists for cid in dict.fromkeys(ids)]
    twice = sorted({cid for cid in listed if listed.count(cid) > 1})
    if twice:
        raise HTTPException(400, detail=(
            f"candidate_ids {', '.join(twice)} stand in more than one verdict — "
            "one candidate gets one decision"))
    # INVARIANT(security): an id is resolved only against the caller's own open candidates,
    # recomputed now. Why: the id is caller input; looked up any other way it would name another
    # member's chat, or one deleted, edited or hidden since the list was shown.
    chats = {r["candidate_id"]: r["chat_id"] for r in await gather_candidates(
        db, session_id=session_id, session=session, user_id=user_id, project_id=project_id)}
    gone = [cid for cid in listed if cid not in chats]
    if gone:
        raise HTTPException(400, detail=(
            f"candidate_ids {', '.join(gone)} are not open candidates — unknown, already decided, "
            "or their chat or message changed. Nothing was saved; list again with "
            "list_memory_candidates"))
    return [list(dict.fromkeys(chats[cid] for cid in ids)) for ids in id_lists]


async def record_decisions(
    db, verdicts: list[tuple[str, list[str]]], *, user_id: str, project_id: str,
) -> None:
    """Remember the person's decision on the candidates of the APPLIED verdicts, given as
    `(action, candidate ids)`: a `skip` rejects them, any other action accepts them."""
    rows = [
        {"user_id": user_id, "project_id": project_id, "candidate_id": cid,
         "decision": "rejected" if action == "skip" else "accepted"}
        for action, ids in verdicts for cid in dict.fromkeys(ids)]
    if not rows:
        return
    await db.query(
        "INSERT INTO memory_candidate_decisions $rows "
        "ON DUPLICATE KEY UPDATE decision = $input.decision", {"rows": rows})
    logger.info("memory candidates decided user=%s project=%s accepted=%d rejected=%d", user_id,
                project_id, *(sum(r["decision"] == d for r in rows) for d in ("accepted", "rejected")))
