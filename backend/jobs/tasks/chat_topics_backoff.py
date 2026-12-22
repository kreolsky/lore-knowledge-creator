"""Chat topics backoff — a chat whose labelling keeps failing is skipped until it changes.

Redis key `chat_topics:fail:<chat sid>` = `{count, last_message_id}` (7-day TTL),
`last_message_id` the chat's newest exchange id when the label last failed.

WHY Redis and no schema field: the state is a cost guard, not data — losing it
(TTL, flush, Redis down) costs only the retries it was saving.
"""
from __future__ import annotations

import json
import logging

logger = logging.getLogger(__name__)

FAIL_LIMIT = 3
FAIL_TTL_S = 7 * 24 * 3600


def _key(sid: str) -> str:
    return f"chat_topics:fail:{sid}"


def _tail_id(chat: dict) -> str | None:
    return chat["exchanges"][-1]["id"] if chat["exchanges"] else None


async def backed_off(redis, chat: dict) -> bool:
    """True when the chat failed FAIL_LIMIT labels in a row and gained no exchange since;
    False outside arq or on a Redis error (no backoff, logged)."""
    if redis is None:
        return False
    try:
        raw = await redis.get(_key(chat["sid"]))
    except Exception:
        logger.warning("chat topics: backoff read failed chat=%s — no backoff",
                       chat["sid"], exc_info=True)
        return False
    state = json.loads(raw) if raw else {}
    if state.get("count", 0) < FAIL_LIMIT or state.get("last_message_id") != _tail_id(chat):
        return False
    logger.info("chat topics: skipped chat=%s after %d failures", chat["sid"], state["count"])
    return True


async def note_outcome(redis, chat: dict, failed: bool) -> None:
    """Count a failed label, or forget the chat's failures after a saved one."""
    if redis is None:
        return
    key = _key(chat["sid"])
    try:
        if not failed:
            await redis.delete(key)
            return
        raw = await redis.get(key)
        state = json.loads(raw) if raw else {}
        tail = _tail_id(chat)
        # WHY restart on a new tail: a new exchange is new input — it earns the full
        # FAIL_LIMIT tries, not one.
        count = state.get("count", 0) + 1 if state.get("last_message_id") == tail else 1
        await redis.set(key, json.dumps({"count": count, "last_message_id": tail}), ex=FAIL_TTL_S)
    except Exception:
        logger.warning("chat topics: backoff write failed chat=%s", chat["sid"], exc_info=True)
