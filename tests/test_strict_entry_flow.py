import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from keyboards import (
    main_channel_keyboard, strict_entry_keyboard, intro_options_keyboard,
    channel_instructions_keyboard
)


def source(name):
    return (ROOT / name).read_text(encoding="utf-8")


def labels(markup):
    return [
        button.text
        for row in markup.inline_keyboard
        for button in row
    ]


def test_target_channels_support_add_edit_remove_and_view():
    assert labels(main_channel_keyboard()) == [
        "Add Channel", "Edit Channel", "Remove Channel", "View Channels", "Back"
    ]


def test_backup_channels_are_optional_and_target_only_flow_exists():
    main = source("main.py")
    assert "backup_pending = []" in main
    assert "target_channels = await db.get_target_channels()" in main
    assert "if not target_channels:" in main
    assert 'intro or " "' in main
    assert "create_chat_invite_link(" in main
    assert "creates_join_request=True" in main


def test_separate_no_channel_intro_and_channel_instructions_are_rendered():
    main = source("main.py")
    assert 'await db.get_instructions()' in main
    assert 'await db.get_channel_instructions()' in main
    assert 'if not target_channels:' in main
    assert 'intro or " "' in main
    assert 'parts.append(channel_instructions or (' in main
    assert "if target_channels and not target_pending and not backup_pending:" in main
    assert "await db.save_instructions(value)" in main
    assert "await db.save_ending_text(value)" in main


def test_target_approval_helper_is_not_registered_as_a_join_request_handler():
    main = source("main.py")
    helper = main[main.index("async def approve_pending_target_requests"):main.index("@dp.chat_join_request()\nasync def join_request_handler")]
    assert "@dp.chat_join_request()" not in helper
    assert "await approve_pending_target_requests(user.id)" in main


def test_strict_entry_join_requests_take_priority_over_request_approval():
    main = source("main.py")
    strict_pos = main.index("if any(ch[\"channel_id\"] == channel_id for ch in backup_channels)")
    approval_pos = main.index("if await process_request_approval_join")
    assert strict_pos < approval_pos


def test_target_channels_are_persisted_with_four_channel_limit():
    database = source("database.py")
    assert "CREATE TABLE IF NOT EXISTS gard_target_channels" in database
    assert "CREATE TABLE IF NOT EXISTS gard_target_invites" in database
    assert "CREATE TABLE IF NOT EXISTS gard_target_requests" in database
    assert "if count >= 4:" in database


def test_broadcast_jobs_are_persistent_and_worker_is_started():
    database = source("database.py")
    main = source("main.py")
    features = source("management_features.py")
    assert "CREATE TABLE IF NOT EXISTS gard_broadcast_jobs" in database
    assert "CREATE TABLE IF NOT EXISTS gard_broadcast_recipients" in database
    assert "persistent_broadcast_worker" in main
    assert "persistent_broadcast_worker" in features
    assert "create_broadcast_job(" in main
    assert "gard_scheduled_post_recipients" in database
    assert "claim_scheduled_post_recipients" in features


def test_hourly_delivery_uses_atomic_claim_and_message_receipts():
    database = source("database.py")
    worker = source("hourly_post.py")
    assert "async def claim_due_hourly_posts" in database
    assert "FOR UPDATE OF p SKIP LOCKED" in database
    assert "gard_hourly_delivery_log" in database
    assert "mark_hourly_message_delivered" in worker


def test_render_health_checks_dependencies():
    main = source("main.py")
    assert 'await bot.get_me()' in main
    assert 'await conn.fetchval("SELECT 1")' in main


def test_user_start_is_private_chat_only():
    main = source("main.py")
    assert 'if message.chat.type != "private":' in main


def test_strict_entry_panel_keeps_intro_and_outro_controls():
    assert "Intro" in labels(strict_entry_keyboard())
    assert "Outro" in labels(strict_entry_keyboard())


def test_intro_outro_require_explicit_confirmation():
    main = source("main.py")
    assert 'callback_data="instructions_confirm"' in main
    assert 'callback_data="instructions_cancel"' in main
    assert 'callback_data="ending_confirm"' in main
    assert 'callback_data="ending_cancel"' in main
    assert "Flow.instructions_confirm" in main
    assert "Flow.ending_confirm" in main


def test_no_target_channels_show_only_intro():
    main = source("main.py")
    assert "if not target_channels:" in main
    assert 'intro or " "' in main
    render_start = main.index("async def render_user_post")
    render_end = main.index("@dp.message(CommandStart())")
    render_source = main[render_start:render_end]
    assert "TARGET CHANNEL NOT CONFIGURED" not in render_source
    assert "channel_instructions" in render_source



def test_intro_options_separate_no_channel_intro_from_channel_instructions():
    assert labels(intro_options_keyboard()) == [
        "No Channel Intro", "Channel Instructions", "Back"
    ]
    assert labels(channel_instructions_keyboard()) == ["Set Text", "View Text", "Back"]
    main = source("main.py")
    assert "owner_text_input_router" in main
    assert "set_owner_text_input" in main
    assert "text_confirm:" in main


def test_request_approval_has_a_separate_custom_outro():
    request_approval = source("request_approval.py")
    database = source("database.py")
    assert 'button("Outro Message", "ra:outro")' in request_approval
    assert "get_request_approval_outro" in request_approval
    assert "save_request_approval_outro" in database
    assert "custom_outro or" in request_approval
