"""Private - Vault runtime configuration.

Every secret comes from the environment.  The legacy GarD second owner ID is
kept as an equal owner by default (explicit owner decision, 2026-12-08), but
``OWNER_IDS`` can replace it.  No credentials are hard-coded here.
"""

from __future__ import annotations

import os
from datetime import timedelta
from zoneinfo import ZoneInfo

try:  # Optional locally; always installed on Render via requirements.txt.
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover - deployment-only path
    pass


IST = ZoneInfo("Asia/Kolkata")

SECOND_PERSONAL_OWNER_ID = 1705252001


def parse_owner_ids(primary: int, raw: str | None = None, fallback=()) -> frozenset[int]:
    """Return all equal owner IDs.  A malformed value is a startup error."""
    ids = {int(primary)}
    raw = (raw or "").strip()
    if raw:
        for value in raw.replace(",", " ").split():
            if not value.isdigit():
                raise ValueError(f"Invalid owner ID in OWNER_IDS: {value}")
            ids.add(int(value))
    else:
        ids.update(int(value) for value in fallback)
    return frozenset(ids)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    return int(raw) if raw.isdigit() else default


BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID_RAW = os.getenv("OWNER_ID", "").strip()

# Validation happens in main.py at startup so pure modules can be imported in
# tests and migration tooling without a fully configured deployment.
OWNER_ID = int(OWNER_ID_RAW) if OWNER_ID_RAW.isdigit() else 0
try:
    OWNER_IDS = parse_owner_ids(
        OWNER_ID or 0,
        os.getenv("OWNER_IDS", ""),
        (SECOND_PERSONAL_OWNER_ID,) if OWNER_ID else (),
    )
except ValueError:
    OWNER_IDS = frozenset({OWNER_ID})

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
DATABASE_SSL = os.getenv("DATABASE_SSL", "require").strip()
WEBHOOK_BASE_URL = os.getenv("WEBHOOK_BASE_URL", "").strip().rstrip("/")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
WEBHOOK_PATH = os.getenv("WEBHOOK_PATH", "/webhook").strip() or "/webhook"
PORT = _env_int("PORT", 10000)

# Spec v2.2 §4, §5, §10.  These are product rules, not tunable per deployment.
INTERVAL_HOURS = (2, 4, 6, 8, 10, 12, 24)  # legacy display compatibility
INTERVAL_SECONDS = (60, 7200, 14400, 21600, 28800, 36000, 43200, 86400)
DEFAULT_INTERVAL_HOURS = 12  # legacy setting retained for migration compatibility
DEFAULT_INTERVAL_SECONDS = 43200
MAX_TRACKED_POSTS = 20
ALERT_WINDOW = timedelta(minutes=10)
REFRESH_LEAD = timedelta(hours=47)
INVITE_TTL = timedelta(minutes=10)
APPROVAL_DELAY_SECONDS = 2.5
BROADCAST_BATCH_SIZE = 20
BROADCAST_THROTTLE_SECONDS = 0.1
MAX_SEND_ATTEMPTS = 5
LOCK_TTL_SECONDS = 900
SCHEDULER_TICK_SECONDS = 10
ERROR_DEDUP_WINDOW = timedelta(hours=1)

DEFAULT_ALERT_TEMPLATE = (
    "✦ New Post Alert 🔔\n"
    "◷ {time} · {channel}\n"
    "↗ Join Now - Stay Updated"
)
DEFAULT_JOIN_BUTTON_LABEL = "JOIN CHANNEL"
DEFAULT_CONTEXT_TEXT = (
    "Join every Backup channel to unlock the Target channels."
)
DEFAULT_TARGET_CONTEXT_TEXT = "Join the Target channel using the button below."
DEFAULT_NO_CHANNEL_TEXT = "Nothing is configured yet. Please try again later."

TEXT_KEYS = {
    "alert_template": DEFAULT_ALERT_TEMPLATE,
    "join_button_label": DEFAULT_JOIN_BUTTON_LABEL,
    "link_rotate_interval_hours": str(DEFAULT_INTERVAL_HOURS),
    "link_rotate_interval_seconds": str(DEFAULT_INTERVAL_SECONDS),
    "strict_context": DEFAULT_CONTEXT_TEXT,
    "strict_target_context": DEFAULT_TARGET_CONTEXT_TEXT,
    "strict_backup_link_mode": "direct",
    "strict_no_channel": DEFAULT_NO_CHANNEL_TEXT,
    "approval_welcome": "Welcome {channel} — your request was approved.",
    "request_no_channel": DEFAULT_NO_CHANNEL_TEXT,
}


def webhook_url() -> str:
    return f"{WEBHOOK_BASE_URL}{WEBHOOK_PATH}" if WEBHOOK_BASE_URL else ""
