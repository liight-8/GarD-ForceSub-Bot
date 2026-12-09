"""Regression checks for owner navigation, text editing and channel setup.

These are source-level checks in the same style as test_spec_contract.py: they
do not require aiogram, a bot token or a database.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[1]


def source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_channel_picker_always_has_an_escape_route():
    keys = source("vault/keyboards.py")
    channels = source("vault/channel_setup.py")
    assert "⬅ Back" in keys
    assert "channel_picker_cancel" in channels
    assert "picker_message_id" in channels
    assert "feature_back(feature)" in channels


def test_channel_actions_return_to_their_feature():
    channels = source("vault/channel_setup.py")
    for title in ("Done", "Cancelled", "Removed", "Added"):
        assert f'owner_screen("{title}"' in channels
    assert channels.count("reply_markup=feature_back(feature)") >= 4


def test_text_menus_are_reachable_in_every_feature():
    owner = source("vault/owner.py")
    keys = source("vault/keyboards.py")
    assert '"pv:se:texts": "strict_entry"' in owner
    assert '"pv:lr:texts": "link_rotate"' in owner
    assert '"pv:ra:texts": "request_approval"' in owner
    assert "async def feature_texts" in owner
    assert "await state.clear()" in owner
    assert 'button("Texts", "pv:se:texts")' in keys
    assert 'button("Welcome Text", "pv:ra:texts")' in keys
    assert 'button("Button Text", "pv:txt:edit:link_rotate:join_button_label")' in keys


def test_mapping_screen_exposes_actions_and_a_real_back_target():
    link = source("vault/link_rotate.py")
    assert "reply_markup=mapping_keyboard(mapping)" in link
    assert "reply_markup=interval_grid(" not in link
    assert 'reply_markup=back("pv:lr:home")' in link


def test_statistics_user_list_is_reachable_and_returns_to_statistics():
    keys = source("vault/keyboards.py")
    assert '[button("View Users", "pv:st:users:1")]' in keys
    assert '[button("Back", "pv:st:home")]' in keys


def test_broadcast_buttons_keep_the_shape_used_by_delivery():
    broadcast = source("vault/broadcast.py")
    assert '{"label": label, "url": url}' in broadcast
    assert 'isinstance(item, dict)' in broadcast
    db = source("vault/db.py")
    assert "user_ids = list(recipients)" in db
    assert "len(list(recipients))" not in db


def test_link_rotate_has_source_destination_view_and_remove_controls():
    keys = source("vault/keyboards.py")
    link = source("vault/link_rotate.py")
    channels = source("vault/channel_setup.py")
    assert 'button("Channels", "pv:lr:channels")' in keys
    assert "link_rotate_channels_keyboard" in keys
    assert "link_rotate_channel_list_keyboard" in keys
    assert "pv:ch:remove:link_rotate:{section}:{channel['chat_id']}" in keys
    assert 'F.data.in_({"pv:lr:channels:source", "pv:lr:channels:destination"})' in link
    assert "db.remove_feature_channel(feature, chat_id, section)" in channels
    assert "Existing published posts and invite links were preserved." in channels


def test_destination_add_creates_mapping_and_independent_initial_links():
    channels = source("vault/channel_setup.py")
    db = source("vault/db.py")
    assert 'await _ensure_source_link(source["chat_id"])' in channels
    assert 'WHERE id = $1 AND current_active_invite_link IS NULL' in channels
    assert "($3::integer * INTERVAL '1 second')" in db



def test_mappings_screen_repairs_saved_source_destination_pairs():
    link = source("vault/link_rotate.py")
    assert "await _link_rotate_mapping_setup(source[\"chat_id\"], \"source\")" in link
    assert "repairs channels that were saved before a previous" in link



def test_private_upload_alert_job_uses_explicit_timestamptz_parameter():
    db = source("vault/db.py")
    assert "$2::timestamptz, $2::timestamptz, $2::timestamptz + INTERVAL '1 minute'" in db


def test_manual_link_rotate_posts_create_alert_and_keep_full_telegram_entities():
    link = source("vault/link_rotate.py")
    replacement = source("vault/replacement.py")
    alert = source("vault/alert.py")
    assert "alert_block = render_alert(" in link
    assert "alert_event_at=alert_event_at" in link or "alert_event_at" in link
    assert "e.model_dump(exclude_none=True)" in link
    assert "data.get(\"entities\") or []" in link
    assert "MessageEntity(**item)" in replacement
    assert "caption_entities=entities or None" in replacement
    assert "caption_entities=entities or None" in alert
    assert "parse_mode=None" in replacement and "parse_mode=None" in alert



def test_strict_entry_user_flow_has_join_buttons_and_no_check_or_channel_headings():
    keys = source("vault/keyboards.py")
    texts = source("vault/texts.py")
    strict = source("vault/strict_entry.py")
    assert 'button("JOIN", f"pv:se:backup:{chat_id}")' in keys
    assert 'button("✦", "pv:se:tick")' in keys
    assert 'url_button("JOIN", url)' in keys
    assert '"Access Unlocked ✦"' not in texts
    assert '"No Backup channels are configured."' not in texts
    assert '"Target channels:"' not in texts
    assert 'button("CHECK", "pv:se:check")' not in keys
    assert '"OPEN TARGET"' not in strict
    assert '"Your Target link' not in strict


def test_removed_link_rotate_channels_are_hidden_from_active_tracks():
    link = source("vault/link_rotate.py")
    channels = source("vault/channel_setup.py")
    assert 'db.is_feature_channel("link_rotate", m["source_chat_id"], "source")' in link
    assert 'db.is_feature_channel("link_rotate", m["destination_chat_id"], "destination")' in link
    assert 'await db.set_mapping_paused(mapping["id"], True)' in channels


def test_user_welcome_messages_use_telegram_blockquotes():
    strict = source("vault/strict_entry.py")
    approval = source("vault/request_approval.py")
    assert "strict_user_screen(context, target_context, backups, targets, done)" in strict
    assert 'f"<blockquote>{escape(text)}</blockquote>"' in approval



def test_strict_entry_screens_refresh_after_channel_configuration_changes():
    strict = source("vault/strict_entry.py")
    channels = source("vault/channel_setup.py")
    assert "async def refresh_existing_user_screens(bot)" in strict
    assert "SELECT user_id, chat_id FROM pv_user_screens WHERE kind = 'strict_entry'" in strict
    assert "await _refresh_strict_entry_users(bot)" in channels
    assert "reply_markup=None, parse_mode=\"HTML\"" in strict



def test_owner_status_and_identity_details_are_quoted_across_features():
    link = source("vault/link_rotate.py")
    stats = source("vault/statistics.py")
    broadcast = source("vault/broadcast.py")
    approval = source("vault/request_approval.py")
    strict = source("vault/strict_entry.py")
    assert "<blockquote>" in link
    assert "<blockquote>" in stats
    assert "<blockquote>" in broadcast
    assert "<blockquote>" in approval
    assert "<blockquote>" in strict



def test_target_only_strict_entry_hides_backup_instructions():
    texts = source("vault/texts.py")
    config = source("config.py")
    keys = source("vault/keyboards.py")
    assert "if not backups or backups_complete:" in texts
    assert 'return "\\\\u2063"' in texts or 'return "\\u2063"' in texts
    assert "Join every Backup channel to unlock the Target channels." in config
    assert '"strict_context": "Backup Instructions"' in keys


def test_strict_entry_join_callback_updates_the_existing_message():
    strict = source("vault/strict_entry.py")
    start = strict.index("async def _send_join_link")
    end = strict.index('@user_router.callback_query(F.data.startswith("pv:se:backup:"))')
    helper = strict[start:end]
    assert "callback.message.edit_reply_markup(" in helper
    assert 'InlineKeyboardButton(text="JOIN", url=url)' in helper
    assert "await bot.send_message(" not in helper
    assert "Join link sent" not in helper


def test_strict_entry_uses_editable_backup_instructions_and_has_escape_import():
    strict = source("vault/strict_entry.py")
    owner = source("vault/owner.py")
    assert "from html import escape" in strict
    assert '"strict_context"' in owner
    assert "Backup Instructions" in source("vault/keyboards.py")



def test_strict_entry_owner_can_customize_backup_and_target_instructions():
    config = source("config.py")
    owner = source("vault/owner.py")
    keys = source("vault/keyboards.py")
    strict = source("vault/strict_entry.py")
    assert "strict_target_context" in config
    assert '"strict_context", "strict_target_context"' in owner
    assert '"strict_context": "Backup Instructions"' in keys
    assert '"strict_target_context": "Target Instructions"' in keys
    assert 'await db.get_text("strict_context")' in strict
    assert 'await db.get_text("strict_target_context")' in strict
    assert 'button("Backup", "pv:ch:add:strict_entry:backup")' in keys
    assert 'button("Target", "pv:ch:add:strict_entry:target")' in keys



def test_strict_entry_target_instructions_are_loaded_and_rendered():
    config = source("config.py")
    texts = source("vault/texts.py")
    strict = source("vault/strict_entry.py")
    assert 'DEFAULT_TARGET_CONTEXT_TEXT = "Join the Target channel using the button below."' in config
    assert '"strict_target_context": DEFAULT_TARGET_CONTEXT_TEXT' in config
    assert "target_context: str" in texts
    assert 'await db.get_text("strict_target_context")' in strict
    assert "strict_user_screen(context, target_context, backups, targets, done)" in strict
    assert "DEFAULT_TARGET_CONTEXT_TEXT" in texts


def test_strict_entry_target_text_uses_target_phase_for_target_only_and_after_backup():
    texts = source("vault/texts.py")
    assert "selected = target_context or DEFAULT_TARGET_CONTEXT_TEXT" in texts
    assert "selected = context or DEFAULT_CONTEXT_TEXT" in texts


def test_strict_entry_backup_link_mode_is_owner_configurable_without_schema_change():
    config = source("config.py")
    keys = source("vault/keyboards.py")
    strict = source("vault/strict_entry.py")
    assert '"strict_backup_link_mode": "direct"' in config
    assert 'button("Backup Link Type", "pv:se:linkmode")' in keys
    assert 'button("Join Request ✓"' in keys and 'button("Direct Invite ✓"' in keys
    assert 'await db.set_text("strict_backup_link_mode", mode)' in strict
    assert 'creates_join_request=(backup_link_mode == "request")' in strict
    assert 'backup_link_mode = await db.get_text("strict_backup_link_mode") or "direct"' in strict


def test_strict_entry_completed_backup_buttons_do_not_create_a_separate_unlock_message():
    keys = source("vault/keyboards.py")
    texts = source("vault/texts.py")
    assert "if len(backups) > 1 or backup_link_mode == \"request\":" in keys
    assert 'rows.append([button("✦", "pv:se:tick")])' in keys
    assert 'lines.append("Access Unlocked ✦")' not in texts
    assert "backups_complete = bool(backups) and all(" in keys
    strict = source("vault/strict_entry.py")
    assert "keyboard = strict_user_keyboard(" in strict
    assert "backup_request_links=backup_request_links" in strict
    assert "target_links=target_links" in strict


def test_manual_reupload_uses_existing_database_operation_type():
    link = source("vault/link_rotate.py")
    schema = source("supabase/migrations/001_initial.sql")
    assert 'start_replacement(bot, post_id, "SAFETY_REFRESH")' in link
    assert "MANUAL_REUPLOAD" not in link
    assert "('ALERT_REPOST', 'SAFETY_REFRESH')" in schema


def test_duplicate_message_edits_are_handled_across_owner_features():
    common = source("vault/common.py")
    assert "async def safe_message_edit(" in common
    for path in (
        "vault/link_rotate.py", "vault/strict_entry.py",
        "vault/request_approval.py", "vault/channel_setup.py",
        "vault/statistics.py", "vault/broadcast.py", "vault/owner.py",
    ):
        code = source(path)
        assert "await safe_message_edit(callback.message," in code
        assert "await callback.message.edit_text(" not in code


def test_reupload_picker_uses_content_not_telegram_message_id_as_label():
    keys = source("vault/keyboards.py")
    link = source("vault/link_rotate.py")
    assert "def _reupload_post_label(" in keys
    assert "owner_caption" in keys and "media_type" in keys
    assert "Only include routes that are still fully configured" in link



def test_manual_content_replacement_preserves_source_upload_alert_timestamp():
    link = source("vault/link_rotate.py")
    start = link.index("async def _finish_replace_existing")
    end = link.index("async def _finish_publish", start)
    replacement = link[start:end]
    assert 'source_alert_block = latest.get("alert_block")' in replacement
    assert 'source_uploaded_at = latest.get("alert_uploaded_at")' in replacement
    assert 'source_alert_block, source_uploaded_at,' in replacement
    assert 'data.get("alert_event_at") or as_utc(sent.date)' not in replacement
