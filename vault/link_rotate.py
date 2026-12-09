"""Link Rotate owner screens: mappings, intervals, pause/start, publishing."""

from __future__ import annotations

import json
import logging
import uuid
from html import escape
from contextlib import suppress

from aiogram import Router, F
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from config import DEFAULT_ALERT_TEMPLATE, DEFAULT_JOIN_BUTTON_LABEL, INTERVAL_SECONDS, MAX_TRACKED_POSTS
import vault.db as db
from domain import as_utc, caption_too_long, compose_caption, is_album_event, render_alert, utcnow
from vault.common import answer, is_owner, notify_owner, safe_delete, safe_message_edit, touch
from vault.keyboards import (
    alert_keyboard,
    back,
    cap_decision_keyboard,
    confirm_keyboard,
    destination_choice_keyboard,
    link_rotate_home_keyboard,
    link_rotate_channels_keyboard,
    link_rotate_channel_list_keyboard,
    mapping_keyboard,
    mappings_keyboard,
    global_interval_keyboard,
    new_post_select_keyboard,
    publish_mapping_choice_keyboard,
    publish_action_keyboard,
    delete_posts_keyboard,
    reupload_channel_keyboard,
    reupload_posts_keyboard,
    retire_list_keyboard,
)
from vault.replacement import send_copy, start_replacement
from vault.rotation import rotate_mapping
from vault.texts import (
    alert_settings_text,
    cap_warning,
    confirm_screen,
    interval_label,
    mapping_details,
    mapping_title,
    new_post_instructions,
    owner_screen,
    retire_confirm,
)

log = logging.getLogger("pv.link_rotate")
router = Router()
router.message.filter(lambda msg: is_owner(msg.from_user.id))
router.callback_query.filter(lambda cb: is_owner(cb.from_user.id))


class PublishFlow(StatesGroup):
    content = State()
    preview = State()
    retires = State()


def _channel_label(chat_id: int) -> str:
    return str(chat_id)


@router.callback_query(F.data == "pv:lr:mappings")
async def show_mappings(callback: CallbackQuery) -> None:
    # Reconcile configured Source/Destination pairs whenever the owner opens
    # Mappings. This also repairs channels that were saved before a previous
    # mapping insert failed, without touching detached or removed channels.
    from vault.channel_setup import _link_rotate_mapping_setup

    for source in await db.list_feature_channels("link_rotate", "source"):
        await _link_rotate_mapping_setup(source["chat_id"], "source")
    all_mappings = await db.list_mappings()
    mappings = [
        m for m in all_mappings
        if await db.is_feature_channel("link_rotate", m["source_chat_id"], "source")
        and await db.is_feature_channel("link_rotate", m["destination_chat_id"], "destination")
    ]
    lines = []
    for m in mappings:
        source = await db.get_channel(m["source_chat_id"])
        destination = await db.get_channel(m["destination_chat_id"])
        source_name = escape(str(source.get("title") if source else m["source_chat_id"]))
        destination_name = escape(str(destination.get("title") if destination else m["destination_chat_id"]))
        lines.append(
            f"<blockquote>Track {m['id']}\nSource: {source_name} (<code>{m['source_chat_id']}</code>)\n"
            f"Destination: {destination_name} (<code>{m['destination_chat_id']}</code>)</blockquote>"
        )
    body = "\n".join(lines) or "No active mappings. Add a Source and a Destination first."
    await safe_message_edit(callback.message,
        owner_screen("Mappings", body, "Each route keeps its own invite link; one shared interval controls all routes."),
        reply_markup=mappings_keyboard(mappings), parse_mode="HTML",
    )
    await answer(callback)


@router.callback_query(F.data == "pv:lr:channels")
async def show_link_rotate_channels(callback: CallbackQuery) -> None:
    sources = await db.list_feature_channels("link_rotate", "source")
    destinations = await db.list_feature_channels("link_rotate", "destination")
    await safe_message_edit(callback.message,
        owner_screen(
            "Link Rotate Channels",
            f"Sources: <b>{len(sources)}</b>\nDestinations: <b>{len(destinations)}</b>",
            "Open either list to view channel names and IDs, or remove a channel.",
        ),
        reply_markup=link_rotate_channels_keyboard(len(sources), len(destinations)),
        parse_mode="HTML",
    )
    await answer(callback)


@router.callback_query(F.data.in_({"pv:lr:channels:source", "pv:lr:channels:destination"}))
async def show_link_rotate_channel_list(callback: CallbackQuery) -> None:
    section = callback.data.rsplit(":", 1)[1]
    channels = await db.list_feature_channels("link_rotate", section)
    title = "Source Channels" if section == "source" else "Destination Channels"
    lines = [
        f"• {escape(str(channel.get('title') or channel['chat_id']))} — <code>{channel['chat_id']}</code>"
        for channel in channels
    ]
    body = "<blockquote>" + ("\n".join(lines) if lines else "No channels added yet.") + "</blockquote>"
    await safe_message_edit(callback.message,
        owner_screen(title, body, "Use Remove beside a channel to detach it safely."),
        reply_markup=link_rotate_channel_list_keyboard(channels, section),
        parse_mode="HTML",
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:lr:channel:"))
async def show_link_rotate_channel_detail(callback: CallbackQuery) -> None:
    _, _, _, section, raw_id = callback.data.split(":")
    channel_id = int(raw_id)
    channel = await db.get_channel(channel_id)
    if not channel or not await db.is_feature_channel("link_rotate", channel_id, section):
        await answer(callback, "Channel is no longer in this list.")
        return
    rights = channel.get("rights") or {}
    right_lines = [f"{key.replace('_', ' ').title()}: {'Yes' if value else 'No'}"
                   for key, value in rights.items() if key != "is_admin"]
    channel_title = escape(str(channel.get("title") or channel_id))
    body = (
        "<blockquote>"
        f"Name: {channel_title}\n"
        f"ID: <code>{channel_id}</code>\n"
        f"Type: {channel.get('chat_type') or 'channel'}"
        "</blockquote>"
    )
    if channel.get("username"):
        body += f"\nUsername: @{escape(str(channel['username']))}"
    if right_lines:
        body += "\n\n" + "\n".join(right_lines)
    await safe_message_edit(callback.message,
        owner_screen("Channel Details", body),
        parse_mode="HTML",
        reply_markup=link_rotate_channel_list_keyboard([channel], section),
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:lr:map:"))
async def show_mapping(callback: CallbackQuery) -> None:
    mapping_id = int(callback.data.split(":")[3])
    mapping = await db.get_mapping(mapping_id)
    if not mapping:
        await answer(callback, "Mapping not found.")
        return
    source = await db.get_channel(mapping["source_chat_id"])
    destination = await db.get_channel(mapping["destination_chat_id"])
    source_active = await db.is_feature_channel("link_rotate", mapping["source_chat_id"], "source")
    destination_active = await db.is_feature_channel("link_rotate", mapping["destination_chat_id"], "destination")
    if not source_active or not destination_active:
        await answer(callback, "This track is detached because a channel was removed.", True)
        return
    link_state = "Active" if mapping.get("current_active_invite_link") else "Unavailable"
    details = mapping_details(
        mapping,
        source.get("title") if source else None,
        destination.get("title") if destination else None,
    )
    await safe_message_edit(callback.message,
        owner_screen(
            mapping_title(mapping),
            f"{details}\n<blockquote>Link: {link_state}\nRoute: every {interval_label(mapping['interval_seconds'])}.</blockquote>",
            "Changing the interval resets the next run to now + interval.",
        ),
        reply_markup=mapping_keyboard(mapping), parse_mode="HTML",
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:lr:int:"))
async def change_interval(callback: CallbackQuery) -> None:
    _, _, _, mapping_id, hours = callback.data.split(":")
    hours = int(hours)
    if hours not in INTERVAL_SECONDS:
        await answer(callback)
        return
    await db.set_link_rotate_interval(hours)
    await answer(callback, f"Shared interval set to {interval_label(hours)}", True)
    await show_global_interval(callback)


@router.callback_query(F.data.startswith("pv:lr:pause:"))
async def toggle_pause(callback: CallbackQuery) -> None:
    _, _, _, mapping_id, value = callback.data.split(":")
    paused = bool(int(value))
    if not paused:
        mapping = await db.get_mapping(int(mapping_id))
        if not mapping or not await db.is_feature_channel("link_rotate", mapping["source_chat_id"], "source") or not await db.is_feature_channel("link_rotate", mapping["destination_chat_id"], "destination"):
            await answer(callback, "Re-add the missing Source and Destination before starting this mapping.", True)
            await show_mapping(callback)
            return
    await db.set_mapping_paused(int(mapping_id), paused, restart=not paused)
    await answer(callback, "Paused" if paused else "Started (full interval from now)")
    await show_mapping(callback)


@router.callback_query(F.data.startswith("pv:lr:rotate:"))
async def rotate_ask(callback: CallbackQuery) -> None:
    mapping_id = int(callback.data.split(":")[3])
    mapping = await db.get_mapping(mapping_id)
    if not mapping:
        await answer(callback, "Mapping not found.")
        return
    await safe_message_edit(callback.message,
        confirm_screen("Rotate now?", f"{mapping_details(mapping)}\n\nA new invite link will be created, all tracked buttons updated, then the old link revoked."),
        reply_markup=confirm_keyboard(f"pv:lr:rotate_confirm:{mapping_id}", f"pv:lr:map:{mapping_id}"),
        parse_mode="HTML",
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:lr:rotate_confirm:"))
async def rotate_confirm(callback: CallbackQuery, bot) -> None:
    mapping_id = int(callback.data.split(":")[3])
    result = await rotate_mapping(bot, mapping_id)
    await answer(callback, "Rotation started" if result == "done" else f"Rotation {result}")
    await show_mapping(callback)


@router.callback_query(F.data == "pv:lr:reupload")
async def reupload_start(callback: CallbackQuery) -> None:
    """Choose a configured Destination channel before selecting a tracked post."""
    channels = await db.list_feature_channels("link_rotate", "destination")
    if not channels:
        await answer(callback, "No Destination channels are configured.", True)
        return
    await safe_message_edit(callback.message,
        owner_screen("Re-upload", "Choose the Destination channel whose existing post you want to re-upload."),
        reply_markup=reupload_channel_keyboard(channels),
        parse_mode="HTML",
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:lr:reupload:channel:"))
async def reupload_channel_posts(callback: CallbackQuery) -> None:
    channel_id = int(callback.data.rsplit(":", 1)[1])
    if not await db.is_feature_channel("link_rotate", channel_id, "destination"):
        await answer(callback, "This Destination channel is no longer configured.", True)
        return

    channel = await db.get_channel(channel_id)
    mappings = await db.list_mappings(destination_id=channel_id)
    posts = []
    for mapping in mappings:
        # Only include routes that are still fully configured for Link Rotate.
        if not await db.is_feature_channel("link_rotate", mapping["source_chat_id"], "source"):
            continue
        posts.extend(await db.list_posts(mapping["id"], ("active", "legacy")))
    posts.sort(key=lambda item: int(item["id"]))

    title = escape(str((channel or {}).get("title") or channel_id))
    if not posts:
        await safe_message_edit(callback.message,
            owner_screen("Re-upload", f"No tracked posts were found in <b>{title}</b>."),
            reply_markup=reupload_channel_keyboard(await db.list_feature_channels("link_rotate", "destination")),
            parse_mode="HTML",
        )
        await answer(callback)
        return

    await safe_message_edit(callback.message,
        owner_screen(
            "Select Post",
            f"Destination: <b>{title}</b>\n\nChoose the post to re-upload. Existing tracked posts are supported, including posts published before this update.",
            "The old copy is kept until the new copy and its alert/button are saved.",
        ),
        reply_markup=reupload_posts_keyboard(posts, channel_id),
        parse_mode="HTML",
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:lr:reupload:post:"))
async def reupload_post_confirm(callback: CallbackQuery) -> None:
    post_id = int(callback.data.rsplit(":", 1)[1])
    post = await db.get_post(post_id)
    if not post or post.get("status") not in ("active", "legacy"):
        await answer(callback, "This tracked post is no longer available.", True)
        return
    mapping = await db.get_mapping(post["mapping_id"])
    if (
        not mapping
        or not mapping.get("current_active_invite_link")
        or not await db.is_feature_channel("link_rotate", mapping["source_chat_id"], "source")
        or not await db.is_feature_channel("link_rotate", post["destination_chat_id"], "destination")
    ):
        await answer(callback, "The route or active invite link is unavailable. Recheck its Source and Destination.", True)
        return

    channel = await db.get_channel(post["destination_chat_id"])
    channel_title = escape(str((channel or {}).get("title") or post["destination_chat_id"]))
    await safe_message_edit(callback.message,
        confirm_screen(
            "Confirm Re-upload",
            f"Destination: <b>{channel_title}</b>\nPost: <b>#{post_id}</b>\n\n"
            "A fresh copy will be published with the current JOIN link and saved alert text. "
            "The previous copy will be deleted only after the new copy is committed.",
        ),
        reply_markup=confirm_keyboard(
            f"pv:lr:reupload:confirm:{post_id}",
            f"pv:lr:reupload:channel:{post['destination_chat_id']}",
        ),
        parse_mode="HTML",
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:lr:reupload:confirm:"))
async def reupload_post_confirmed(callback: CallbackQuery, bot) -> None:
    post_id = int(callback.data.rsplit(":", 1)[1])
    post = await db.get_post(post_id)
    if not post or post.get("status") not in ("active", "legacy"):
        await answer(callback, "This post is no longer available.", True)
        return
    mapping = await db.get_mapping(post["mapping_id"])
    if (
        not mapping
        or not mapping.get("current_active_invite_link")
        or not await db.is_feature_channel("link_rotate", mapping["source_chat_id"], "source")
        or not await db.is_feature_channel("link_rotate", post["destination_chat_id"], "destination")
    ):
        await answer(callback, "The route is unavailable. The existing post was not changed.", True)
        return

    await answer(callback, "Preparing a fresh invite link and updating tracked posts…")
    # Rotate the mapping first: every tracked post receives the new link before
    # the previous invite is revoked. Never publish a replacement with a stale
    # or primary-channel invite URL if rotation did not complete.
    rotation_result = await rotate_mapping(bot, mapping["id"])
    if rotation_result != "done":
        await safe_message_edit(callback.message,
            owner_screen(
                "Re-upload paused",
                f"Fresh invite rotation could not be completed ({rotation_result}). "
                "The previous invite remains active and the selected post was not replaced. "
                "Both owners are notified when a rotation step fails.",
            ),
            reply_markup=back("pv:lr:reupload"),
            parse_mode="HTML",
        )
        return

    result = await start_replacement(bot, post_id, "SAFETY_REFRESH")
    if result == "done":
        title, body = "Re-upload complete", (
            f"Post #{post_id} was re-uploaded. The new copy has the current JOIN button and saved alert text. "
            "The previous copy was deleted where Telegram allowed it."
        )
    elif result == "deferred":
        title, body = "Already processing", (
            f"Post #{post_id} already has an active replacement or another operation holds its lock. "
            "No duplicate re-upload was started. Please reopen the post list and try again later."
        )
    elif result == "superseded":
        title, body = "Post changed", (
            f"Post #{post_id} changed during this request. No stale copy was allowed to replace the current post. "
            "Reopen the list to refresh its status."
        )
    elif result == "skipped":
        title, body = "Post unavailable", f"Post #{post_id} is no longer tracked as an active post."
    else:
        title, body = "Re-upload failed", (
            f"Post #{post_id} could not be re-uploaded. The existing working copy was kept. "
            "Both owners receive an error notification when an operation fails."
        )
    await safe_message_edit(callback.message,
        owner_screen(title, body),
        reply_markup=back("pv:lr:reupload"),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "pv:lr:interval")
async def show_global_interval(callback: CallbackQuery) -> None:
    raw = await db.get_text("link_rotate_interval_seconds")
    try:
        current = int(raw)
    except (TypeError, ValueError):
        current = 43200
    await safe_message_edit(callback.message,
        owner_screen("Rotation Interval", f"One interval applies to every Source → Destination route.\n\nCurrent interval: <b>{interval_label(current)}</b>"),
        reply_markup=global_interval_keyboard(current), parse_mode="HTML",
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:lr:global_int:"))
async def set_global_interval(callback: CallbackQuery) -> None:
    hours = int(callback.data.rsplit(":", 1)[1])
    if hours not in INTERVAL_SECONDS:
        await answer(callback)
        return
    await db.set_link_rotate_interval(hours)
    await answer(callback, f"Shared interval set to {interval_label(hours)}", True)
    await show_global_interval(callback)


@router.callback_query(F.data == "pv:lr:alert")
async def alert_menu(callback: CallbackQuery) -> None:
    template = await db.get_text("alert_template")
    await safe_message_edit(callback.message,
        alert_settings_text(template),
        reply_markup=alert_keyboard(), parse_mode="HTML",
    )
    await answer(callback)


@router.callback_query(F.data == "pv:lr:newpost")
async def new_post_start(callback: CallbackQuery, state: FSMContext) -> None:
    mappings = []
    for mapping in await db.list_mappings():
        if not mapping.get("current_active_invite_link") or mapping.get("paused"):
            continue
        source_ready = await db.is_feature_channel("link_rotate", mapping["source_chat_id"], "source")
        destination_ready = await db.is_feature_channel("link_rotate", mapping["destination_chat_id"], "destination")
        if source_ready and destination_ready:
            mappings.append(mapping)
    if not mappings:
        await answer(callback, "Add a Source and Destination first, with an active invite link.", True)
        return
    await state.clear()
    await state.update_data(available_mapping_ids=[m["id"] for m in mappings])
    await safe_message_edit(callback.message,
        owner_screen("Select Channel", "Choose the Destination channel where this post will be published."),
        reply_markup=new_post_select_keyboard(), parse_mode="HTML",
    )
    await answer(callback)


@router.callback_query(F.data == "pv:lr:selectdest")
async def select_publish_destination(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    allowed = set(data.get("available_mapping_ids") or [])
    mappings = [m for m in await db.list_mappings() if m["id"] in allowed]
    channel_ids = {m["source_chat_id"] for m in mappings} | {m["destination_chat_id"] for m in mappings}
    channels = {c["chat_id"]: c for c in await db.list_channels(channel_ids)}
    if not mappings:
        await answer(callback, "No active routes available. Add or start a route first.", True)
        return
    await safe_message_edit(callback.message,
        owner_screen("Select Destination", "Choose one Destination channel. The matching Source route will supply its active invite link."),
        reply_markup=publish_mapping_choice_keyboard(mappings, channels), parse_mode="HTML",
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:lr:destmap:"))
async def choose_publish_mapping(callback: CallbackQuery, state: FSMContext) -> None:
    mapping_id = int(callback.data.rsplit(":", 1)[1])
    mapping = await db.get_mapping(mapping_id)
    if not mapping or mapping.get("paused") or not mapping.get("current_active_invite_link"):
        await answer(callback, "This route is no longer active. Open New Post again.", True)
        return
    if not await db.is_feature_channel("link_rotate", mapping["source_chat_id"], "source") or not await db.is_feature_channel("link_rotate", mapping["destination_chat_id"], "destination"):
        await answer(callback, "The Source or Destination was removed. Re-add it first.", True)
        return
    await state.update_data(mapping_id=mapping_id, destination_id=mapping["destination_chat_id"])
    destination = await db.get_channel(mapping["destination_chat_id"])
    await safe_message_edit(callback.message,
        owner_screen("Post", f"Destination: <b>{escape(str((destination or {}).get('title') or mapping['destination_chat_id']))}</b>\n\nChoose an action: publish a New Post or delete a previously released post. The Delete action will not remove channel mappings or invite-link settings."),
        parse_mode="HTML",
        reply_markup=publish_action_keyboard(mapping_id),
    )
    await answer(callback, "Destination selected")


@router.callback_query(F.data.startswith("pv:lr:postnew:"))
async def start_new_post_content(callback: CallbackQuery, state: FSMContext) -> None:
    mapping_id = int(callback.data.rsplit(":", 1)[1])
    await state.update_data(mapping_id=mapping_id, replace_post_id=None)
    await state.set_state(PublishFlow.content)
    await safe_message_edit(callback.message,
        owner_screen("Post", "Send one text, photo, video or document with an optional caption."),
        parse_mode="HTML", reply_markup=back("pv:lr:home"),
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:lr:postdelete:"))
async def choose_post_to_delete(callback: CallbackQuery) -> None:
    mapping_id = int(callback.data.rsplit(":", 1)[1])
    mapping = await db.get_mapping(mapping_id)
    if not mapping:
        await answer(callback, "This route no longer exists.", True)
        return
    posts = await db.list_posts(mapping_id, ("active", "legacy"))
    if not posts:
        await answer(callback, "There are no released posts in this Destination.", True)
        return
    await safe_message_edit(callback.message,
        owner_screen(
            "Delete Post",
            "Choose the released post to delete. This removes only that Destination post and its Link Rotate tracking data. Source/Destination channels, mappings, interval and active invite link will remain.",
        ),
        parse_mode="HTML",
        reply_markup=delete_posts_keyboard(posts, mapping_id),
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:lr:deletepick:"))
async def ask_delete_post(callback: CallbackQuery) -> None:
    post_id = int(callback.data.rsplit(":", 1)[1])
    post = await db.get_post(post_id)
    if not post or post["status"] not in ("active", "legacy"):
        await answer(callback, "This post is no longer available.", True)
        return
    await safe_message_edit(callback.message,
        owner_screen(
            "Confirm Delete",
            f"Delete released Post #{post_id} from its Destination channel? The Telegram message and this post's server tracking/replacement records will be permanently deleted. Channel mappings, interval and active invite link will not be changed.",
        ),
        parse_mode="HTML",
        reply_markup=confirm_keyboard(
            f"pv:lr:deleteconfirm:{post['mapping_id']}:{post_id}",
            f"pv:lr:postdelete:{post['mapping_id']}",
        ),
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:lr:deleteconfirm:"))
async def confirm_delete_post(callback: CallbackQuery, bot) -> None:
    _, _, _, mapping_raw, post_raw = callback.data.split(":")
    mapping_id, post_id = int(mapping_raw), int(post_raw)
    post = await db.get_post(post_id)
    if not post or post["mapping_id"] != mapping_id or post["status"] not in ("active", "legacy"):
        await answer(callback, "This post is already deleted or no longer available.", True)
        return
    # Telegram deletion must succeed before the server record is removed.
    deleted = await safe_delete(bot, post["destination_chat_id"], post["active_message_id"])
    if not deleted:
        await answer(callback, "Telegram could not delete this post. Server data was kept safely.", True)
        return
    removed = await db.delete_post_record(post_id, mapping_id)
    if not removed:
        await answer(callback, "Telegram post deleted, but its tracking row was already changed. Please reopen Post to refresh.", True)
        return
    await answer(callback, "Post and its Link Rotate data deleted.")
    await safe_message_edit(callback.message,
        owner_screen(
            "Deleted",
            f"Post #{post_id} and its released-post tracking data were deleted. Your channels, mappings, interval and active invite link remain unchanged. You can publish a fresh post now.",
        ),
        parse_mode="HTML",
        reply_markup=link_rotate_home_keyboard(),
    )


@router.message(StateFilter(PublishFlow.content), F.text | F.photo | F.video | F.document)
async def receive_content(message: Message, state: FSMContext) -> None:
    await touch(message)
    if message.text and message.text.startswith("/"):
        await state.clear()
        await message.answer(
            owner_screen("Cancelled", "No post was published."),
            parse_mode="HTML", reply_markup=link_rotate_home_keyboard(),
        )
        return
    if is_album_event(getattr(message, "media_group_id", None)):
        await answer_for_album(message)
        return
    data = await state.get_data()
    mapping_id = data.get("mapping_id")
    destination_id = data.get("destination_id")
    if not destination_id:
        mapping = await db.get_mapping(mapping_id)
        destination_id = mapping["destination_chat_id"]
        await state.update_data(destination_id=destination_id)
    content = _extract_content(message)
    caption = message.caption or message.text or ""
    entities = [
        e.model_dump(exclude_none=True)
        for e in (message.caption_entities or message.entities or [])
    ]
    mapping = await db.get_mapping(mapping_id)
    source_channel = await db.get_channel(mapping["source_chat_id"])
    alert_event_at = utcnow()
    alert_template = await db.get_text("alert_template") or DEFAULT_ALERT_TEMPLATE
    alert_block = render_alert(
        alert_template,
        alert_event_at,
        (source_channel or {}).get("title") or str(mapping["source_chat_id"]),
    )
    final_caption = compose_caption(caption, alert_block)
    label = await db.get_text("join_button_label") or DEFAULT_JOIN_BUTTON_LABEL
    too_long = caption_too_long(final_caption, content["type"])
    await state.set_state(PublishFlow.preview)
    await state.update_data(
        content=content, caption=caption, entities=entities,
        alert_block=alert_block, alert_event_at=alert_event_at,
    )
    with suppress(Exception):
        await message.delete()
    warning = "\n\n⚠ Final caption exceeds Telegram's limit; shorten it before confirming." if too_long else ""
    await message.answer(
        owner_screen(
            "Preview",
            f"Type: <b>{content['type']}</b>\n\n{final_caption or '(no caption)'}{warning}\n\n"
            f"Button: <b>{label}</b> → current active invite link",
            "Preview matches the public copy. Confirm to publish.",
        ),
        parse_mode="HTML",
        reply_markup=confirm_keyboard("pv:lr:publish_confirm", "pv:lr:home"),
    )


async def answer_for_album(message: Message) -> None:
    await message.answer(
        owner_screen("Albums are not supported", "Send exactly one text, photo, video or document item with an optional caption."),
        parse_mode="HTML",
        reply_markup=back("pv:lr:home"),
    )


def _extract_content(message: Message) -> dict:
    if message.photo:
        return {"type": "photo", "file_id": message.photo[-1].file_id}
    if message.video:
        return {"type": "video", "file_id": message.video.file_id}
    if message.document:
        return {"type": "document", "file_id": message.document.file_id}
    if message.text:
        return {"type": "text", "text": message.text}
    return {}


async def _active_alert_block(mapping_id: int) -> str | None:
    row = await db.fetchrow(
        """
        SELECT alert_block FROM pv_link_posts
        WHERE mapping_id = $1 AND alert_block IS NOT NULL
        ORDER BY alert_uploaded_at DESC NULLS LAST LIMIT 1
        """,
        mapping_id,
    )
    return row["alert_block"] if row else None


@router.callback_query(F.data == "pv:lr:publish_confirm", StateFilter(PublishFlow.preview))
async def publish_confirm(callback: CallbackQuery, state: FSMContext, bot) -> None:
    data = await state.get_data()
    mapping_id, destination_id = data["mapping_id"], data["destination_id"]
    if data.get("replace_post_id"):
        if not await _finish_replace_existing(bot, state, data):
            await state.clear()
            await answer(callback, "Replacement failed; the existing post was kept.", True)
            await safe_message_edit(callback.message,
                owner_screen("Replacement failed", "The existing post was kept. Check the bot's channel permissions and try again."),
                parse_mode="HTML", reply_markup=link_rotate_home_keyboard(),
            )
            return
        await answer(callback, "Post replaced")
        await safe_message_edit(callback.message,
            owner_screen("Post replaced", "The new post is live. The previous copy was removed where Telegram allowed deletion."),
            parse_mode="HTML", reply_markup=link_rotate_home_keyboard(),
        )
        return
    count = await db.count_tracked(destination_id)
    if count >= MAX_TRACKED_POSTS:
        await state.set_state(PublishFlow.retires)
        await safe_message_edit(callback.message,
            cap_warning(count),
            reply_markup=cap_decision_keyboard(mapping_id), parse_mode="HTML",
        )
        await answer(callback)
        return
    if not await _finish_publish(bot, state, data, retire_id=None):
        await state.clear()
        await answer(callback, "Publish failed", True)
        await safe_message_edit(callback.message,
            owner_screen("Publish failed", "The post could not be published. The existing posts were not changed."),
            parse_mode="HTML", reply_markup=link_rotate_home_keyboard(),
        )
        return
    await answer(callback, "Published")
    await safe_message_edit(callback.message,
        owner_screen("Published", "The post is live and tracked. Its JOIN CHANNEL button will be updated on every rotation."),
        parse_mode="HTML", reply_markup=link_rotate_home_keyboard(),
    )


@router.callback_query(F.data.startswith("pv:lr:caplist:"))
async def list_retire(callback: CallbackQuery, state: FSMContext) -> None:
    mapping_id = int(callback.data.split(":")[3])
    posts = await db.list_posts(mapping_id, ("active", "legacy"))
    await safe_message_edit(callback.message,
        owner_screen("Retire one", "Choose the tracked post to retire before publishing the new one."),
        reply_markup=retire_list_keyboard(posts, mapping_id), parse_mode="HTML",
    )
    await state.set_state(PublishFlow.retires)
    await answer(callback)


@router.callback_query(F.data.startswith("pv:lr:retire:"), StateFilter(PublishFlow.retires))
async def retire_ask(callback: CallbackQuery, state: FSMContext) -> None:
    _, _, _, mapping_id, post_id = callback.data.split(":")
    await state.update_data(retire_id=int(post_id))
    await safe_message_edit(callback.message,
        retire_confirm(int(post_id)),
        reply_markup=confirm_keyboard(f"pv:lr:retire_confirm:{mapping_id}:{post_id}", "pv:lr:home"),
        parse_mode="HTML",
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:lr:retire_confirm:"), StateFilter(PublishFlow.retires))
async def retire_confirm_publish(callback: CallbackQuery, state: FSMContext, bot) -> None:
    _, _, _, mapping_id, post_id = callback.data.split(":")
    data = await state.get_data()
    old = await db.get_post(int(post_id))
    if not old:
        await answer(callback, "That post is no longer tracked.")
        return
    deleted = await safe_delete(bot, old["destination_chat_id"], old["active_message_id"])
    if not deleted:
        await answer(callback, "Removal could not be confirmed. Publication aborted; all 20 entries remain.", True)
        await safe_message_edit(callback.message,
            owner_screen("Publication aborted", "The selected old post could not be safely removed or neutralised. Nothing changed."),
            parse_mode="HTML", reply_markup=link_rotate_home_keyboard(),
        )
        return
    await db.mark_post_status(old["id"], old["version"], "retired")
    data["retire_id"] = None
    if not await _finish_publish(bot, state, data, retire_id=old["id"]):
        await state.clear()
        await answer(callback, "Publish failed", True)
        await safe_message_edit(callback.message,
            owner_screen("Publish failed", "The old post was retired, but the new post could not be published."),
            parse_mode="HTML", reply_markup=link_rotate_home_keyboard(),
        )
        return
    await state.clear()
    await answer(callback, "Old post retired; new post published")
    await safe_message_edit(callback.message,
        owner_screen("Published", "The old post was retired and the new post is tracked."),
        parse_mode="HTML", reply_markup=link_rotate_home_keyboard(),
    )


async def _finish_replace_existing(bot, state: FSMContext, data: dict) -> bool:
    post = await db.get_post(int(data["replace_post_id"]))
    if not post or post["status"] not in ("active", "legacy"):
        return False
    mapping = await db.get_mapping(post["mapping_id"])
    if not mapping or mapping.get("paused") or not mapping.get("current_active_invite_link"):
        return False
    if not await db.is_feature_channel("link_rotate", mapping["source_chat_id"], "source") or not await db.is_feature_channel("link_rotate", post["destination_chat_id"], "destination"):
        return False

    lease = "manual-replace:" + uuid.uuid4().hex
    lock_key = f"post:{post['id']}"
    if not await db.try_lock(lock_key, lease, 900):
        return False
    try:
        latest = await db.get_post(post["id"])
        if not latest or latest["version"] != post["version"] or latest["status"] not in ("active", "legacy"):
            return False
        label = await db.get_text("join_button_label") or DEFAULT_JOIN_BUTTON_LABEL
        # The alert timestamp belongs to the latest Source-channel upload.
        # Replacing/re-uploading the Destination copy must never reset it to
        # the time this replacement was sent.
        source_alert_block = latest.get("alert_block")
        source_uploaded_at = latest.get("alert_uploaded_at")
        caption = compose_caption(data["caption"], source_alert_block)
        sent = await send_copy(
            bot, latest["destination_chat_id"], data["content"], caption,
            mapping["current_active_invite_link"], label, data.get("entities") or [],
            data.get("caption") or "", source_alert_block,
        )
        try:
            committed = await db.replace_post_content(
                latest["id"], latest["version"], sent.message_id, data["content"],
                data["content"]["type"], data.get("entities") or [],
                source_alert_block, source_uploaded_at,
                as_utc(sent.date),
            )
        except Exception as exc:
            with suppress(Exception):
                await safe_delete(bot, latest["destination_chat_id"], sent.message_id)
            log.exception("Manual replacement commit failed for post %s", latest["id"])
            await notify_owner(
                bot,
                f"<b>Replace failed</b>\n\nPost #{latest['id']}: database commit failed ({type(exc).__name__}). "
                "The newly sent copy was removed; the previous post remains active.",
                fingerprint=f"postreplace|commit|{latest['id']}|{type(exc).__name__}",
            )
            return False
        if not committed:
            with suppress(Exception):
                await safe_delete(bot, latest["destination_chat_id"], sent.message_id)
            return False
        await db.supersede_alert_jobs(latest["id"])
        deleted = await safe_delete(bot, latest["destination_chat_id"], latest["active_message_id"])
        if not deleted:
            await notify_owner(
                bot,
                "<b>Previous post could not be deleted</b>\n\n"
                f"Post #{latest['id']} was replaced successfully, but Telegram did not allow deletion of the previous message. Please remove the old copy manually.",
                fingerprint=f"postreplace|delete|{latest['id']}|{latest['active_message_id']}",
            )
        await state.clear()
        return True
    finally:
        await db.release_lock(lock_key, lease)


async def _finish_publish(bot, state: FSMContext, data: dict, retire_id: int | None) -> bool:
    mapping = await db.get_mapping(data["mapping_id"])
    if not mapping:
        await notify_owner(
            bot,
            "<b>Publish failed</b>\n\nThe mapping no longer exists.",
            fingerprint=f"publish|mapping|{data['mapping_id']}",
        )
        return False
    if mapping.get("paused") or not await db.is_feature_channel("link_rotate", mapping["source_chat_id"], "source") or not await db.is_feature_channel("link_rotate", mapping["destination_chat_id"], "destination"):
        await notify_owner(
            bot,
            "<b>Publish blocked</b>\\n\\nThis mapping is paused or one of its channels was removed. Re-add both channels and start the mapping before publishing.",
            fingerprint=f"publish|detached|{mapping['id']}",
        )
        return False
    if not mapping.get("current_active_invite_link"):
        # Recreate a link when the source was configured before the bot was set.
        from vault.channel_setup import current_bot

        active_bot = current_bot() or bot
        try:
            created = await active_bot.create_chat_invite_link(
                chat_id=mapping["source_chat_id"], name="Private Vault active"
            )
            await db.execute(
                "UPDATE pv_link_mappings SET current_active_invite_link = $2 WHERE id = $1",
                mapping["id"], created.invite_link,
            )
            mapping["current_active_invite_link"] = created.invite_link
        except Exception as exc:
            await notify_owner(
                bot,
                f"<b>Publish failed</b>\n\nNo invite link for source <code>{mapping['source_chat_id']}</code>: {type(exc).__name__}",
                fingerprint=f"publish|link|{mapping['id']}",
            )
            return False
    label = await db.get_text("join_button_label") or DEFAULT_JOIN_BUTTON_LABEL
    caption = compose_caption(data["caption"], data["alert_block"])
    sent = await send_copy(
        bot, data["destination_id"], data["content"], caption,
        mapping["current_active_invite_link"], label, data.get("entities") or [],
        data.get("caption") or "", data.get("alert_block"),
    )
    await db.create_post(
        mapping["id"], data["destination_id"], sent.message_id,
        json.dumps(data["content"]), data["content"]["type"],
        data["caption"], data["entities"], data["alert_block"],
        alert_uploaded_at=data.get("alert_event_at") or as_utc(sent.date),
        published_at=as_utc(sent.date),
    )
    await state.clear()
    return True
