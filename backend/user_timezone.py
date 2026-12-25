"""The user's profile timezone, read from their `users` row."""
import logging
from datetime import timezone, tzinfo
from zoneinfo import ZoneInfo

from db import fetch_one

logger = logging.getLogger(__name__)


async def resolve_user_timezone(user: dict) -> tzinfo:
    """The user's timezone (users.timezone, IANA) — UTC on any failure.

    # WHY: a convenience must never 500 a turn — NULL/garbage/fetch failure
    # degrades to UTC with ONE warning, never raises. (The JWT does not
    # carry the timezone, so the row is read once per turn; a second read of
    # the same row behind _token_version_cache is the accepted cost.)
    """
    user_id = user.get("user_id") if isinstance(user, dict) else None
    tz_name: str | None = None
    try:
        row = await fetch_one("users", user_id) if user_id else None
        tz_name = (row or {}).get("timezone")
        if not tz_name:
            logger.warning("user timezone: none set for user %s; using UTC", user_id)
            return timezone.utc
        return ZoneInfo(tz_name)
    except Exception:  # noqa: BLE001 — garbage tz name or fetch failure
        logger.warning(
            "user timezone: resolve failed for user %s (%r); using UTC",
            user_id, tz_name,
        )
        return timezone.utc
