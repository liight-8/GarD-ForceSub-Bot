"""Channel picker setup, feature-specific permission checks and bot admin loss."""

from __future__ import annotations

import logging
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from random import randint

from aiogram import Router, F
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import ChatMemberUpdated, CallbackQuery, Message

import vault.db as db
from vault.common import answer, is_owner, notify_owner, safe_delete, safe_message_edit
from vault.keyboards import (
    channel_picker,
    confirm_keyboard,
    feature_add_offer,
    feature_back,
    remove_confirm_keyboard,
)
from vault.texts import channel_notification, owner_screen

log = logging.getLogger("pv.channels")
router = Router()
router.callback_query.filter(lambda cb: is_owner(cb.from_user.id))
router.message.filter(lambda msg: is_owner(msg.from_user.id) and msg.chat.type == "private")


class ChannelFlow(StatesGroup):
    waiting_for_picker = State()
    waiting_for_confirm = State()


# Only the rights needed by the chosen feature are checked.
REQUIRED_RIGHTS = {
    ("link_rotate", "source"): {"can_invite_users": "create invite links"},
    ("link_rotate", "destination"): {
        "can_post_messages": "post messages",
        "can_edit_messages": "edit messages",
        "can_delete_messages": "delete messages",
    },
    ("strict_entry", "backup"): {"can_invite_users": "create invite links"},
    ("strict_entry", "target"): {"can_invite_users": "create invite links"},
    ("request_approval", "default"): {"can_invite_users": "approve join requests"},
}


def rights_dict(member) -> dict:
    if member.status in ("creator", "administrator"):
        return {
            "is_admin": True,
            "can_invite_users": bool(getattr(member, "can_invite_users", True)),
            "can_post_messages": bool(getattr(member, "can_post_messages", True)),
            "can_edit_messages": bool(getattr(member, "can_edit_messages", True)),
            "can_delete_messages": bool(getattr(member, "can_delete_messages", True)),
            "can_manage_chat": bool(getattr(member, "can_manage_chat", True)),
        }
    return {"is_admin": False}


def missing_rights(feature: str, section: str, rights: dict) -> list[str]:
    required = REQUIRED_RIGHTS.get((feature, section), {})
    if not rights.get("is_admin"):
        return ["administrator status"]
    return [label for flag, label in required.items() if not rights.get(flag)]


async def check_channel(bot, chat_id: int, feature: str, section: str) -> tuple[dict, dict]:
    chat = await bot.get_chat(chat_id)
    member = await bot.get_chat_member(chat_id, bot.id)
    rights = rights_dict(member)
    public_link = f"https://t.me/{chat.username}" if chat.username else None
    info = {
        "chat_id": chat_id,
        "title": chat.title or chat.full_name or str(chat_id),
        "username": chat.username,
        "public_link": public_link,
        "chat_type": chat.type,
        "rights": rights,
    }
    return info, {"missing": missing_rights(feature, section, rights)}


@router.callback_query(F.data.startswith("pv:ch:add:"))
async def channel_add_start(callback: CallbackQuery, state: FSMContext) -> None:
    _, _, _, feature, section = callback.data.split(":", 4)
    await state.clear()
    await state.set_state(ChannelFlow.waiting_for_picker)
    await state.update_data(feature=feature, section=section)
    request_id = randint(1, 2_000_000_000)
    await state.update_data(request_id=request_id)
    with suppress(Exception):
        await callback.message.delete()
    sent = await callback.message.answer(
        owner_screen("Choose a channel", "Select the channel with Telegram's picker. Only rights required by this feature are checked."),
        parse_mode="HTML",
        reply_markup=channel_picker(request_id),
    )
    await state.update_data(picker_message_id=sent.message_id)
    await answer(callback)


@router.message(
    StateFilter(ChannelFlow.waiting_for_picker),
    F.text.in_(["⬅ Back", "Back", "Cancel", "/cancel"]),
)
async def channel_picker_cancel(message: Message, state: FSMContext, bot) -> None:
    """The picker is a reply keyboard, so it needs its own escape button."""
    data = await state.get_data()
    feature = data.get("feature", "link_rotate")
    await state.clear()
    with suppress(Exception):
        await message.delete()
    await safe_delete(bot, message.chat.id, data.get("picker_message_id"))
    await message.answer(
        owner_screen("Cancelled", "No channel was added."),
        parse_mode="HTML",
        reply_markup=feature_back(feature),
    )


@router.message(F.chat_shared, StateFilter(ChannelFlow.waiting_for_picker))
async def channel_shared(message: Message, state: FSMContext, bot) -> None:
    data = await state.get_data()
    feature, section = data.get("feature", "link_rotate"), data.get("section", "default")
    if message.chat_shared.request_id != data.get("request_id"):
        await state.clear()
        with suppress(Exception):
            await message.delete()
        await safe_delete(bot, message.chat.id, data.get("picker_message_id"))
        await message.answer(
            owner_screen("Picker expired", "That picker request expired. Press Add Channel again."),
            parse_mode="HTML",
            reply_markup=feature_back(feature),
        )
        return
    try:
        info, result = await check_channel(bot, message.chat_shared.chat_id, feature, section)
    except Exception as exc:
        log.warning("Channel picker verification failed: %s", exc)
        await state.clear()
        with suppress(Exception):
            await message.delete()
        await safe_delete(bot, message.chat.id, data.get("picker_message_id"))
        await message.answer(
            owner_screen("Channel check failed", "Telegram could not verify that channel. Try again.", "Only the owner sees this message."),
            parse_mode="HTML",
            reply_markup=feature_back(feature),
        )
        return
    if result["missing"]:
        await state.clear()
        with suppress(Exception):
            await message.delete()
        await safe_delete(bot, message.chat.id, data.get("picker_message_id"))
        await message.answer(
            owner_screen(
                "Channel not added",
                f"Missing permission(s): {', '.join(result['missing'])} in {info['title']} (<code>{info['chat_id']}</code>).",
                "Grant only the missing rights, then try again.",
            ),
            parse_mode="HTML",
            reply_markup=feature_back(feature),
        )
        return
    await state.set_state(ChannelFlow.waiting_for_confirm)
    await state.update_data(pending=info)
    with suppress(Exception):
        await message.delete()
    await safe_delete(bot, message.chat.id, data.get("picker_message_id"))
    await message.answer(
        owner_screen("Add channel?", f"<blockquote>{info['title']} (<code>{info['chat_id']}</code>)</blockquote>\nAdd to <b>{feature}</b> / {section}?", "Confirm to add it to this feature only."),
        parse_mode="HTML",
        reply_markup=confirm_keyboard("pv:ch:confirm", "pv:ch:cancel"),
    )


@router.callback_query(F.data == "pv:ch:confirm", StateFilter(ChannelFlow.waiting_for_confirm))
async def channel_confirm(callback: CallbackQuery, state: FSMContext, bot) -> None:
    data = await state.get_data()
    info = data.get("pending")
    feature = data.get("feature", "link_rotate")
    section = data.get("section", "default")
    if not info:
        await state.clear()
        await answer(callback, "Session expired.")
        return
    request_approval_link = None
    if feature == "request_approval":
        try:
            invite = await bot.create_chat_invite_link(
                chat_id=info["chat_id"],
                name="Private Vault Request Approval",
                creates_join_request=True,
            )
            request_approval_link = invite.invite_link
        except Exception as exc:
            log.exception("Could not create Request Approval link for %s", info["chat_id"])
            await answer(callback, f"Could not create the join-request link: {type(exc).__name__}", True)
            return

    await db.upsert_channel(
        info["chat_id"], info["title"], info["username"], info["public_link"],
        info["chat_type"], info["rights"]["is_admin"], info["rights"],
    )
    added = await db.add_feature_channel(feature, info["chat_id"], section)
    if feature == "link_rotate":
        await _link_rotate_mapping_setup(info["chat_id"], section)
    elif feature == "strict_entry":
        await _refresh_strict_entry_users(bot)
    await state.clear()
    with suppress(Exception):
        await callback.message.delete()
    text = "Channel added to this feature." if added else "Channel is already in this feature."
    if request_approval_link:
        text += (
            "\n\n<b>Request Channel Link</b>\n"
            f"<a href=\"{request_approval_link}\">Open Request Link</a>\n"
            f"<code>{request_approval_link}</code>\n\n"
            "Share this link with users. They will send a join request for approval."
        )
    await callback.message.answer(
        owner_screen("Done", text),
        parse_mode="HTML",
        reply_markup=feature_back(feature),
    )
    await answer(callback, "Channel added")


@router.callback_query(F.data == "pv:ch:cancel")
async def channel_cancel(callback: CallbackQuery, state: FSMContext, bot) -> None:
    data = await state.get_data()
    feature = data.get("feature", "link_rotate")
    await state.clear()
    with suppress(Exception):
        await callback.message.delete()
    await safe_delete(bot, callback.message.chat.id, data.get("picker_message_id"))
    await callback.message.answer(
        owner_screen("Cancelled", "Nothing was added."),
        parse_mode="HTML",
        reply_markup=feature_back(feature),
    )
    await answer(callback)


async def _refresh_strict_entry_users(bot) -> None:
    from vault.strict_entry import refresh_existing_user_screens

    await refresh_existing_user_screens(bot)


async def _link_rotate_mapping_setup(channel_id: int, section: str) -> None:
    """Explicitly map a new source to destinations (and vice versa)."""
    if section == "source":
        destinations = await db.list_feature_channels("link_rotate", "destination")
        try:
            interval = int(await db.get_text("link_rotate_interval_seconds") or 43200)
        except (TypeError, ValueError):
            interval = 43200
        for dest in destinations:
            await db.create_mapping(channel_id, dest["chat_id"], interval)
        await _ensure_source_link(channel_id)
    elif section == "destination":
        sources = await db.list_feature_channels("link_rotate", "source")
        try:
            interval = int(await db.get_text("link_rotate_interval_seconds") or 43200)
        except (TypeError, ValueError):
            interval = 43200
        for source in sources:
            await db.create_mapping(source["chat_id"], channel_id, interval)
            await _ensure_source_link(source["chat_id"])


async def _ensure_source_link(source_id: int) -> None:
    """Create a distinct initial invite for every mapping of this source.

    Mapping links rotate independently; sharing one invite between mappings
    would let one rotation revoke a link still used by another destination.
    """
    mappings = await db.list_mappings(source_id=source_id)
    if not mappings:
        return
    active_bot = current_bot()
    if active_bot is None:
        log.warning("Cannot create initial invite for source %s: bot is not ready", source_id)
        return
    for mapping in mappings:
        if mapping.get("current_active_invite_link"):
            continue
        try:
            link = await active_bot.create_chat_invite_link(
                chat_id=source_id, name=f"Private Vault mapping {mapping['id']}",
                creates_join_request=False,
            )
            await db.execute(
                "UPDATE pv_link_mappings SET current_active_invite_link = $2 "
                "WHERE id = $1 AND current_active_invite_link IS NULL",
                mapping["id"], link.invite_link,
            )
        except Exception as exc:
            log.warning(
                "Could not create initial invite for source %s mapping %s: %s",
                source_id, mapping["id"], exc,
            )


_current_bot = None


def set_bot(bot) -> None:
    global _current_bot
    _current_bot = bot


def current_bot():
    return _current_bot


@router.callback_query(F.data.startswith("pv:ch:remove:"))
async def channel_remove_ask(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    feature = parts[3]
    section = parts[4] if feature == "link_rotate" and len(parts) == 6 else None
    chat_id = int(parts[-1])
    scope = f" / {section}" if section else ""
    await safe_message_edit(callback.message,
        owner_screen("Remove channel?", f"<blockquote><code>{chat_id}</code> · {feature}{scope}</blockquote>\nRemove this channel from this feature only?"),
        parse_mode="HTML",
        reply_markup=remove_confirm_keyboard(feature, chat_id, section),
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:ch:remove_confirm:"))
async def channel_remove_confirm(callback: CallbackQuery, bot) -> None:
    parts = callback.data.split(":")
    feature = parts[3]
    section = parts[4] if feature == "link_rotate" and len(parts) == 6 else None
    chat_id = int(parts[-1])
    removed_channel = await db.get_channel(chat_id)
    await db.remove_feature_channel(feature, chat_id, section)
    channel_label = (removed_channel or {}).get("title") or str(chat_id)
    if feature == "strict_entry":
        await _refresh_strict_entry_users(bot)
    if feature == "link_rotate":
        # Preserve published posts and existing invite links. Pause every
        # affected route so it cannot rotate or publish against a detached
        # channel. The owner can still inspect the retained mapping history.
        if section == "source":
            affected = await db.list_mappings(source_id=chat_id)
        elif section == "destination":
            affected = await db.list_mappings(destination_id=chat_id)
        else:
            affected = (
                await db.list_mappings(source_id=chat_id)
                + await db.list_mappings(destination_id=chat_id)
            )
        seen_mapping_ids = set()
        for mapping in affected:
            if mapping["id"] not in seen_mapping_ids:
                seen_mapping_ids.add(mapping["id"])
                await db.set_mapping_paused(mapping["id"], True)
        detail = (
            f"<blockquote>{channel_label} (<code>{chat_id}</code>)\nThe {section} channel was removed. {len(seen_mapping_ids)} related mapping(s) "
            "were paused. Existing published posts and invite links were preserved.</blockquote>"
            if section else
            f"<blockquote>{channel_label} (<code>{chat_id}</code>)\nThe channel was removed. {len(seen_mapping_ids)} related mapping(s) were paused. "
            "Existing published posts and invite links were preserved.</blockquote>"
        )
    else:
        detail = f"<blockquote>{channel_label} (<code>{chat_id}</code>)\nThe channel was removed from this feature.</blockquote>"
    with suppress(Exception):
        await callback.message.delete()
    await callback.message.answer(
        owner_screen("Removed", detail),
        parse_mode="HTML",
        reply_markup=feature_back(feature),
    )
    await answer(callback, "Removed")


@router.callback_query(F.data.startswith("pv:ch:offer:"))
async def channel_offer_ask(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    feature = parts[3]
    section = parts[4] if len(parts) == 6 else None
    chat_id = parts[-1]
    section_line = f" / {section}" if section else ""
    confirm_data = (
        f"pv:ch:offer_confirm:{feature}:{section}:{chat_id}"
        if section else f"pv:ch:offer_confirm:{feature}:{chat_id}"
    )
    await safe_message_edit(callback.message,
        owner_screen("Add to feature?", f"<blockquote>Channel <code>{chat_id}</code></blockquote>\nAdd to <b>{feature}</b>{section_line}?"),
        parse_mode="HTML",
        reply_markup=confirm_keyboard(confirm_data, "pv:ch:ignore"),
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:ch:offer_confirm:"))
async def channel_offer_confirm(callback: CallbackQuery, bot) -> None:
    parts = callback.data.split(":")
    feature = parts[3]
    section = parts[4] if len(parts) == 6 else None
    chat_id = int(parts[-1])
    if not section:
        section = "source" if feature == "link_rotate" else ("backup" if feature == "strict_entry" else "default")
    try:
        info, result = await check_channel(bot, chat_id, feature, section)
        if result["missing"]:
            await safe_message_edit(callback.message,
                owner_screen(
                    "Not added",
                    f"Missing permission(s): {', '.join(result['missing'])} in {info['title']} (<code>{chat_id}</code>).",
                ),
                parse_mode="HTML",
                reply_markup=feature_back(feature),
            )
            await answer(callback, "Missing required permissions", True)
            return
        await db.upsert_channel(chat_id, info["title"], info["username"], info["public_link"],
                                info["chat_type"], info["rights"]["is_admin"], info["rights"])
        await db.add_feature_channel(feature, chat_id, section)
        if feature == "link_rotate":
            await _link_rotate_mapping_setup(chat_id, section)
        elif feature == "strict_entry":
            await _refresh_strict_entry_users(bot)
        await safe_message_edit(callback.message,
            owner_screen("Added", f"The channel was added to <b>{feature}</b> / {section}."),
            parse_mode="HTML",
            reply_markup=feature_back(feature),
        )
        await answer(callback, "Added")
    except Exception as exc:
        log.warning("Add-to-feature failed: %s", exc)
        await answer(callback, "Could not add the channel. Check permissions.", True)


@router.callback_query(F.data == "pv:ch:ignore")
async def channel_ignore(callback: CallbackQuery) -> None:
    with suppress(Exception):
        await callback.message.delete()
    await answer(callback, "Ignored")


@router.my_chat_member()
async def bot_membership_changed(update: ChatMemberUpdated, bot) -> None:
    """Bot was added, kicked, or lost admin rights; features never auto-add."""
    chat = update.chat
    member = update.new_chat_member
    status = member.status
    admined = status in ("administrator", "creator")
    in_chat = status not in ("left", "kicked")
    info = {
        "chat_id": chat.id,
        "title": chat.title or chat.full_name or str(chat.id),
        "username": chat.username,
        "public_link": f"https://t.me/{chat.username}" if chat.username else None,
        "chat_type": chat.type,
        "rights": rights_dict(member) if admined else {"is_admin": False},
    }
    await db.upsert_channel(chat.id, info["title"], info["username"], info["public_link"],
                            info["chat_type"], admined, info["rights"])

    if not in_chat:
        removed_features = await db.remove_channel_everywhere(chat.id)
        if any(item.startswith("strict_entry:") for item in removed_features):
            await _refresh_strict_entry_users(bot)
        from vault.rotation import neutralise_channel

        await neutralise_channel(bot, chat.id, source=True, full_removal=True)
        reason = "Bot was removed or kicked; channel removed from all features."
        markup = None
    elif not admined:
        # Admin rights lost: every feature association depending on admin rights
        # is disabled; other associations stay only if their rights still hold.
        affected: list[tuple[str, str]] = []
        for feature, section in [(r["feature"], r["section"]) for r in await db.fetch(
            "SELECT feature, section FROM pv_feature_channels WHERE channel_id = $1", chat.id
        )]:
            if missing_rights(feature, section, info["rights"]):
                await db.remove_feature_channel(feature, chat.id, section)
                affected.append((feature, section))
        if any(feature == "strict_entry" for feature, _ in affected):
            await _refresh_strict_entry_users(bot)
        reason = "Bot lost admin rights." + (f" Disabled: {', '.join(f'{f}/{s}' for f, s in affected)}." if affected else "")
        markup = feature_add_offer(affected[0][0], chat.id, affected[0][1]) if affected else None
    else:
        reason = "Bot was added or promoted. No feature was changed automatically."
        markup = feature_add_offer("link_rotate", chat.id, "source")

    link = None
    if admined and info["chat_type"] == "private":
        # Only createChatInviteLink is used: it cannot revoke a primary link.
        with suppress(Exception):
            link_obj = await bot.create_chat_invite_link(
                chat_id=chat.id, name="Private Vault notice",
                expire_date=datetime.now(timezone.utc) + timedelta(minutes=15),
            )
            link = link_obj.invite_link
    await notify_owner(bot, channel_notification(info["title"], chat.id, link, reason), markup)
