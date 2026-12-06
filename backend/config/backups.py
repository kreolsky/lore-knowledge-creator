"""Auto-backup thresholds and the checkpoint thinning/retention settings."""
from settings_registry import _section, setting

# ─── Auto-backup thresholds ─────────────────────────────────────────────────

BACKUP_MIN_CONTENT = 200  # Don't backup documents shorter than this
BACKUP_DANGEROUS_RATIO = 0.30  # 30% of baseline content lost
BACKUP_DANGEROUS_ABSOLUTE = 500  # OR 500+ chars lost
HANDOFF_MIN_CONTENT = 50  # Minimum content length for editor-handoff backup
BACKUP_DIFF_CAP = (
    50_000  # Max chars for difflib; above this, fall back to span heuristic
)
# WHY: difflib is O(n*m) and runs inline on the web event loop
# via the REST PATCH path — blocking the loop for seconds is
# unacceptable on large docs. 50K covers typical prose documents.

_section("storage", "Auto-backup thresholds")
THIN_RECENT_HOURS = setting(
    "THIN_RECENT_HOURS", int, default=48, min=1,
    label="Thinning: recent hours",
    help="Checkpoints younger than this are never thinned.",
)
THIN_DAILY_KEEP_DAYS = setting(
    "THIN_DAILY_KEEP_DAYS", int, default=30, min=0,
    label="Thinning: daily keep, days",
    help="Daily-granularity retention window after the recent hours.",
)
THIN_WEEKLY_KEEP_WEEKS = setting(
    "THIN_WEEKLY_KEEP_WEEKS", int, default=12, min=0,
    label="Thinning: weekly keep, weeks",
    help="Weekly-granularity retention window after the daily one.",
)
# Hour (UTC) at which the daily GFS thinning cron runs. Low-traffic window by default.
THIN_CRON_HOUR = setting(
    "THIN_CRON_HOUR", int, default=3, min=0, max=23, effect="restart",
    label="Thinning cron hour (UTC)",
    help="Hour of the daily thinning/retention cron. Set in .env — the cron "
         "schedule is frozen at worker boot.",
)
