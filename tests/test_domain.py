"""Pure rule tests: no Telegram, asyncpg or database required."""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import DEFAULT_ALERT_TEMPLATE, REFRESH_LEAD, parse_owner_ids
from domain import (
    backoff_seconds,
    caption_too_long,
    compose_caption,
    caption_entities_with_alert,
    csv_export,
    deployment_obsolete,
    fingerprint,
    is_album_event,
    is_confirmed_deleted,
    is_temporary,
    may_commit_replacement,
    may_revoke_link,
    next_refresh_at,
    parse_button_lines,
    render_alert,
    retry_after_seconds,
    send_attempts_exhausted,
    tracking_is_full,
    valid_url,
)


def test_owner_ids_keep_equal_owners_and_reject_bad_values():
    assert parse_owner_ids(123, "", (456,)) == {123, 456}
    assert parse_owner_ids(123, "777, 888", (456,)) == {123, 777, 888}
    try:
        parse_owner_ids(123, "bad")
    except ValueError:
        pass
    else:
        raise AssertionError("malformed OWNER_IDS accepted")


def test_alert_block_renders_safe_symbols_and_ist_time():
    uploaded = datetime(2026, 12, 9, 7, 10, tzinfo=timezone.utc)  # 12:40 PM IST
    block = render_alert(DEFAULT_ALERT_TEMPLATE, uploaded, "Private Source")
    assert "✦ New Post Alert 🔔" in block
    assert "◷ 12:40 PM · Private Source" in block
    assert "↗ Join Now - Stay Updated" in block
    assert "black square" not in block


def test_owner_caption_stays_above_alert_block_without_mutating_original_text():
    caption = compose_caption("My caption", "✦ NEW POST ALERT\n◷ 1:00 PM")
    assert caption == "My caption\n\n✦ NEW POST ALERT\n◷ 1:00 PM"
    assert compose_caption("  > quoted\n", "ALERT") == "  > quoted\nALERT"
    assert compose_caption("Only caption", None) == "Only caption"
    assert compose_caption("", "ALERT") == "ALERT"


def test_alert_quote_entity_uses_utf16_offsets_and_keeps_original_entities():
    original = [{"type": "bold", "offset": 0, "length": 4}]
    entities = caption_entities_with_alert("Hi 😀", "✦ Alert 🔔", original)
    assert entities[0] == original[0]
    assert entities[1] == {
        "type": "blockquote",
        "offset": len(("Hi 😀" + chr(10) + chr(10)).encode("utf-16-le")) // 2,
        "length": len("✦ Alert 🔔".encode("utf-16-le")) // 2,
    }


def test_caption_limits():
    assert caption_too_long("x" * 1025, "photo")
    assert not caption_too_long("x" * 1024, "photo")
    assert caption_too_long("x" * 4097, "text")
    assert not caption_too_long("x" * 4096, "text")


def test_link_revocation_requires_all_required_edits():
    assert may_revoke_link([True, False, True], [False, True, False])
    assert not may_revoke_link([True, False], [False, False])  # still-required edit failed
    assert not may_revoke_link([True], [False, False])  # malformed state


def test_refresh_uses_actual_publication_time():
    published = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    assert next_refresh_at(published) - published == REFRESH_LEAD
    assert next_refresh_at(published.replace(tzinfo=None)) - published == REFRESH_LEAD


def test_cas_and_stale_worker_guards():
    assert may_commit_replacement(7, 7)
    assert not may_commit_replacement(7, 8)
    assert deployment_obsolete(100, 100) is False
    assert deployment_obsolete(101, 100) is True


def test_error_classification_is_conservative():
    assert is_confirmed_deleted("TelegramBadRequest: message to edit not found")
    assert not is_confirmed_deleted("TelegramBadRequest: flood control exceeded")
    assert is_temporary("Retry After: 30")
    assert is_temporary("502 Bad Gateway")
    assert not is_temporary("message can't be edited")
    assert retry_after_seconds("Retry After: 42 seconds") == 42.0
    assert backoff_seconds(3, retry_after=10) == 10
    assert send_attempts_exhausted(5)


def test_20_post_cap_and_album_handling():
    assert tracking_is_full(20)
    assert not tracking_is_full(19)
    assert is_album_event("group-123")
    assert not is_album_event(None)


def test_broadcast_button_validation():
    buttons, error = parse_button_lines("Open | https://example.com\nJoin | https://t.me/c")
    assert error is None and buttons == [
        ("Open", "https://example.com"), ("Join", "https://t.me/c")
    ]
    _, error = parse_button_lines("Open | javascript:alert(1)")
    assert error
    assert valid_url("https://t.me/+abc") and not valid_url("http://t.me/abc")


def test_csv_columns_and_fingerprint():
    csv_text = csv_export([{"user_id": 1, "first_name": "A", "username": "a",
                            "join_date": "2026-12-09", "status": "active"}])
    assert csv_text.splitlines()[0] == "id,name,username,join date,status"
    assert "1,A,a,2026-12-09,active" in csv_text
    assert fingerprint("rotate", 5) == "rotate|5"
