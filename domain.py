"""Pure domain rules for Private - Vault.

No Telegram or database imports live here so the critical rules can be unit
tested without network access or third-party packages.
"""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import datetime, timezone
from typing import Iterable

from config import (
    DEFAULT_ALERT_TEMPLATE,
    IST,
    MAX_SEND_ATTEMPTS,
    MAX_TRACKED_POSTS,
    REFRESH_LEAD,
)

# Telegram API limits (§4.2).
MEDIA_CAPTION_LIMIT = 1024
TEXT_MESSAGE_LIMIT = 4096
BUTTON_LABEL_LIMIT = 40


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def ist_string(value: datetime) -> str:
    """12-hour IST display, e.g. 12:40 PM."""
    return as_utc(value).astimezone(IST).strftime("%I:%M %p").lstrip("0")


def ist_date_string(value: datetime) -> str:
    return as_utc(value).astimezone(IST).strftime("%Y-%m-%d")


def day_start_ist(value: datetime | None = None) -> datetime:
    local = as_utc(value or utcnow()).astimezone(IST)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(timezone.utc)


def render_alert(template: str, uploaded_at: datetime, channel_title: str) -> str:
    """Fill {time}/{channel} while leaving unrelated braces untouched."""
    return (
        template.replace("{time}", ist_string(uploaded_at))
        .replace("{channel}", channel_title)
    )


def compose_caption(owner_caption: str, alert_block: str | None) -> str:
    """Append the alert without changing any character or entity offset in the owner's caption."""
    owner_caption = owner_caption or ""
    if not alert_block:
        return owner_caption
    alert_block = alert_block.strip()
    if not owner_caption:
        return alert_block
    separator = "" if owner_caption.endswith("\n") else "\n\n"
    return owner_caption + separator + alert_block


def caption_entities_with_alert(owner_caption: str, alert_block: str | None, raw_entities=None) -> list[dict]:
    """Normalize stored Telegram entities and quote only the appended alert.

    Some older rows contain a JSONB array of JSON-encoded entity strings
    instead of objects. Decode those entries so every send/edit path receives
    dictionaries suitable for aiogram MessageEntity(**item).
    """
    entities = []
    for item in raw_entities or []:
        if isinstance(item, str):
            try:
                item = json.loads(item)
            except (TypeError, ValueError):
                continue
        if isinstance(item, dict):
            entities.append(item)
    if not alert_block:
        return entities
    owner_caption = owner_caption or ""
    alert_block = alert_block.strip()
    separator = "" if not owner_caption or owner_caption.endswith("\n") else "\n\n"
    offset_text = owner_caption + separator
    offset = len(offset_text.encode("utf-16-le")) // 2
    length = len(alert_block.encode("utf-16-le")) // 2
    entities.append({"type": "blockquote", "offset": offset, "length": length})
    return entities


def caption_too_long(caption: str, media_type: str) -> bool:
    limit = MEDIA_CAPTION_LIMIT if media_type != "text" else TEXT_MESSAGE_LIMIT
    return len(caption or "") > limit


def validate_button_label(label: str) -> str | None:
    label = (label or "").strip()
    if not label:
        return "Button label cannot be empty."
    if len(label) > BUTTON_LABEL_LIMIT:
        return f"Button label must be {BUTTON_LABEL_LIMIT} characters or fewer."
    return None


def parse_button_lines(raw: str) -> tuple[list[tuple[str, str]], str | None]:
    """Parse ``Label | https://url`` lines for broadcast/button composition."""
    buttons: list[tuple[str, str]] = []
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if "|" not in line:
            return [], f"Invalid button line: {line}. Use 'Label | https://url'."
        label, url = (part.strip() for part in line.split("|", 1))
        if not label or len(label) > BUTTON_LABEL_LIMIT:
            return [], f"Invalid button label in: {line}"
        if not valid_url(url):
            return [], f"Invalid URL in: {line}"
        buttons.append((label, url))
    return buttons, None


def valid_url(url: str) -> bool:
    return bool(re.match(r"^https://[^\s]+$", (url or "").strip()))


TELEGRAM_NOT_FOUND_MESSAGES = (
    "message to edit not found",
    "message_id_invalid",
    "message not found",
    "chat not found",
    "message can't be edited",
    "message cannot be edited",
)
TEMPORARY_ERROR_MESSAGES = (
    "retry after",
    "flood",
    "timeout",
    "temporarily unavailable",
    "internal server error",
    "bad gateway",
    "service unavailable",
    "database is locked",
    "connection",
)


def is_confirmed_deleted(exc_or_text) -> bool:
    """Only an explicit not-found/inaccessible reply allows stale marking (§4.3)."""
    text = str(exc_or_text).lower()
    return any(marker in text for marker in TELEGRAM_NOT_FOUND_MESSAGES)


def is_temporary(exc_or_text) -> bool:
    """Ambiguous/server/rate-limit failures must be retried, not classified as deletion."""
    text = str(exc_or_text).lower()
    if is_confirmed_deleted(text):
        return False
    return any(marker in text for marker in TEMPORARY_ERROR_MESSAGES)


def retry_after_seconds(exc_or_text) -> float | None:
    match = re.search(r"retry\s+after\s*:?\s*(\d+(?:\.\d+)?)", str(exc_or_text), re.I)
    return float(match.group(1)) if match else None


def backoff_seconds(retry_count: int, retry_after: float | None = None) -> float:
    """Bounded exponential backoff, capped, with Telegram RetryAfter honoured."""
    attempt = max(0, int(retry_count))
    base = min(2 ** attempt, 60)
    return max(base, retry_after or 0)


def send_attempts_exhausted(retry_count: int) -> bool:
    return int(retry_count) >= MAX_SEND_ATTEMPTS


def next_refresh_at(published_at: datetime) -> datetime:
    """47 hours after the *actual* successful publication (§5.3 / §5.4)."""
    return as_utc(published_at) + REFRESH_LEAD


def tracking_is_full(active_rows: int) -> bool:
    return int(active_rows) >= MAX_TRACKED_POSTS


def deployment_obsolete(current_active_message_id: int, op_old_message_id: int) -> bool:
    """A stale worker must never repost a copy that is no longer active."""
    return int(current_active_message_id) != int(op_old_message_id)


def may_commit_replacement(expected_version: int, current_version: int) -> bool:
    """Compare-and-set guard against overwriting a newer post pointer (§11)."""
    return int(expected_version) == int(current_version)


def may_revoke_link(pending_edits: Iterable[bool], permanently_stale: Iterable[bool]) -> bool:
    """No dead-link gap: revoke only after all still-required edits succeed."""
    edits = list(pending_edits)
    stale = list(permanently_stale)
    if len(edits) != len(stale):
        return False
    return all(done or stale_flag for done, stale_flag in zip(edits, stale))


def alert_block_is_default(template: str) -> bool:
    return (template or "").strip() == DEFAULT_ALERT_TEMPLATE.strip()


def is_album_event(media_group_id: str | None) -> bool:
    return bool(media_group_id)


def csv_export(rows: Iterable[dict]) -> str:
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", "name", "username", "join date", "status"])
    for row in rows:
        writer.writerow([
            row.get("user_id", ""),
            row.get("first_name", ""),
            row.get("username", ""),
            row.get("join_date", ""),
            row.get("status", ""),
        ])
    return output.getvalue()


def fingerprint(kind: str, *parts) -> str:
    return "|".join([kind, *(str(p) for p in parts)])
