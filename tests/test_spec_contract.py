"""Static contract checks for the v2.2 acceptance checklist (no network deps)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[1]


def source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_owner_menu_text_and_exact_button_layout():
    texts = source("vault/texts.py")
    keys = source("vault/keyboards.py")
    assert 'OWNER_MENU = "Hello Light\\nNobody is coming to save your condition. ✦"' in texts
    assert '[button("Link Rotate", "pv:lr:home"), button("Strict Entry", "pv:se:home")]' in keys
    assert '[button("Request Approval", "pv:ra:home")]' in keys
    assert '[button("Statistics", "pv:st:home")]' in keys
    assert '[button("Broadcast", "pv:bc:home")]' in keys
    assert "Hourly Post" not in keys
    assert '"link_rotate": "pv:lr:home"' in keys
    assert '"strict_entry": "pv:se:home"' in keys
    assert '"request_approval": "pv:ra:home"' in keys
    assert 'back("pv:se:home")' in source("vault/strict_entry.py")
    assert 'back("pv:ra:home")' in source("vault/request_approval.py")


def test_both_owner_ids_are_equal_owners():
    config = source("config.py")
    assert "SECOND_PERSONAL_OWNER_ID = 1705252001" in config
    assert "parse_owner_ids(" in config
    assert "OWNER_IDS" in config


def test_feature_channel_lists_are_isolated():
    db = source("vault/db.py")
    assert "PRIMARY KEY (feature, channel_id, section)" in source("supabase/migrations/001_initial.sql")
    assert "ON CONFLICT (feature, channel_id, section) DO NOTHING" in db


def test_channel_picker_and_permission_checks():
    keys = source("vault/keyboards.py")
    ch = source("vault/channel_setup.py")
    assert "KeyboardButtonRequestChat" in keys
    assert "REQUIRED_RIGHTS" in ch
    assert "can_delete_messages" in ch
    assert "can_edit_messages" in ch
    assert "my_chat_member" in ch
    assert "exportChatInviteLink" not in ch


def test_rotation_is_staged_and_database_locked():
    rotation = source("vault/rotation.py")
    assert "create_chat_invite_link" in rotation
    assert "set_pending_link" in rotation
    assert "edit_message_reply_markup" in rotation
    assert "revoke_chat_invite_link" in rotation
    assert rotation.index("set_pending_link") < rotation.index("revoke_chat_invite_link")
    assert "try_lock" in rotation
    assert "may_revoke_link" in source("domain.py")


def test_twenty_post_cap_and_retire_flow():
    cfg = source("config.py")
    assert "MAX_TRACKED_POSTS = 20" in cfg
    lr = source("vault/link_rotate.py")
    assert "cap_warning" in lr
    assert "retire_confirm" in lr
    assert "Publication aborted" in lr


def test_alert_batching_and_47_hour_refresh():
    sql = source("supabase/migrations/001_initial.sql")
    alert = source("vault/alert.py")
    keys = source("vault/keyboards.py")
    sched = source("vault/scheduler.py")
    assert "INTERVAL '10 minutes'" in source("vault/db.py")
    assert "REFRESH_LEAD = timedelta(hours=47)" in source("config.py")
    assert "47 * INTERVAL '1 hour'" in source("vault/db.py")
    assert "status IN ('pending', 'running')" in sql
    assert "channel_post" in alert
    assert "media_group_id" in alert
    assert "pv:txt:edit:link_rotate:alert_template" in keys
    assert 'F.data == "pv:lr:alert"' in source("vault/link_rotate.py")
    assert "SAFETY_REFRESH" in sched
    assert "ALERT_REPOST" in sched
    assert "supersede_alert_jobs" in source("vault/db.py")


def test_replacement_operations_and_recovery():
    db = source("vault/db.py")
    repl = source("vault/replacement.py")
    assert "pv_replacement_operations" in source("supabase/migrations/001_initial.sql")
    assert "expected_post_version" in source("supabase/migrations/001_initial.sql")
    assert "invite_link_version" in source("supabase/migrations/001_initial.sql")
    assert "reconcile_after_restart" in repl
    assert "has_active_replacement" in db
    assert "superseded" in repl


def test_link_rotate_manual_reupload_controls_and_owner_flow():
    keys = source("vault/keyboards.py")
    link_rotate = source("vault/link_rotate.py")
    replacement = source("vault/replacement.py")
    assert '[button("Select Channel", "pv:lr:newpost"), button("Re-upload", "pv:lr:reupload")]' in keys
    assert 'button("Select Channel", "pv:lr:selectdest")' in keys
    assert 'F.data == "pv:lr:reupload"' in link_rotate
    assert 'F.data.startswith("pv:lr:reupload:channel:")' in link_rotate
    assert 'F.data.startswith("pv:lr:reupload:post:")' in link_rotate
    assert 'F.data.startswith("pv:lr:reupload:confirm:")' in link_rotate
    assert 'start_replacement(bot, post_id, "MANUAL_REUPLOAD")' in link_rotate
    assert "status = 'active'" in replacement


def test_strict_entry_request_approval_stats_broadcast():
    strict = source("vault/strict_entry.py")
    ra = source("vault/request_approval.py")
    stats = source("vault/statistics.py")
    bc = source("vault/broadcast.py")
    assert "member_limit=1" in strict.replace(" ", "")
    assert "pv:se:check" in strict
    assert "APPROVAL_DELAY_SECONDS" in ra
    assert "started = TRUE" in source("vault/db.py")
    assert "page_size=10" in stats
    assert "csv_export" in stats
    assert "pv_broadcast_recipients" in source("supabase/migrations/001_initial.sql")
    assert "pending_recipients" in bc
    assert "cancelled" in bc


def test_webhook_health_and_deployment_files():
    main = source("main.py")
    assert "SimpleRequestHandler" in main
    assert "secret_token=config.WEBHOOK_SECRET" in main
    assert 'add_get("/health", health)' in main
    assert "WEBHOOK_BASE_URL" in source(".env.example")
    assert "WEBHOOK_SECRET" in source("render.yaml") or "WEBHOOK_SECRET" in source(".env.example")
    assert "apscheduler" in source("requirements.txt")
    assert "supabase/migrations" in source("README.md")


def test_unicode_glyphs_are_real_characters():
    texts = source("vault/texts.py")
    for glyph in ("✦", "◷", "↗", "🔔"):
        assert glyph in source("config.py") or glyph in texts
        assert "\ufffd" not in texts
