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
from vault.common import answer, is_owner, notify_owner
from vault.keyboards import (
    channel_picker,
    confirm_keyboard,
    feature_add_offer,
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
    await state.set_state(ChannelFlow.waiting_for_picker)
    await state.update_data(feature=feature, section=section)
    request_id = randint(1, 2_000_000_000)
    await state.update_data(request_id=request_id)
    with suppress(Exception):
        await callback.message.delete()
    await callback.message.answer(
        owner_screen("Choose a channel", "Select the channel with Telegram's picker. Only rights required by this feature are checked."),
        parse_mode="HTML",
        reply_markup=channel_picker(request_id),
    )
    await answer(callback)


@router.message(F.chat_shared, StateFilter(ChannelFlow.waiting_for_picker))
async def channel_shared(message: Message, state: FSMContext, bot) -> None:
    from contextlib import suppress

    data = await state.get_data()
    if message.chat_shared.request_id != data.get("request_id"):
        await message.answer("That picker request expired. Press Add Channel again.")
        return
    feature, section = data["feature"], data["section"]
    try:
        info, result = await check_channel(bot, message.chat_shared.chat_id, feature, section)
    except Exception as exc:
        log.warning("Channel picker verification failed: %s", exc)
        await message.answer(owner_screen("Channel check failed", "Telegram could not verify that channel. Try again.", "Only the owner sees this message."), parse_mode="HTML")
        await state.clear()
        return
    if result["missing"]:
        await state.clear()
        await notify_owner(
            bot,
            owner_screen(
                "Channel not added",
                f"Missing permission(s): {', '.join(result['missing'])} in {info['title']} (<code>{info['chat_id']}</code>).",
                "Grant only the missing rights, then try again.",
            ),
        )
        return
    await state.set_state(ChannelFlow.waiting_for_confirm)
    await state.update_data(pending=info)
    with suppress(Exception):
        await message.delete()
    await message.answer(
        owner_screen("Add channel?", f"{info['title']} (<code>{info['chat_id']}</code>) → <b>{feature}</b> / {section}.", "Confirm to add it to this feature only."),
        parse_mode="HTML",
        reply_markup=confirm_keyboard("pv:ch:confirm", "pv:ch:cancel"),
    )


@router.callback_query(F.data == "pv:ch:confirm", StateFilter(ChannelFlow.waiting_for_confirm))
async def channel_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    from contextlib import suppress

    data = await state.get_data()
    info = data.get("pending")
    feature, section = data["feature"], data["section"]
    if not info:
        await state.clear()
        await answer(callback, "Session expired.")
        return
    await db.upsert_channel(
        info["chat_id"], info["title"], info["username"], info["public_link"],
        info["chat_type"], info["rights"]["is_admin"], info["rights"],
    )
    added = await db.add_feature_channel(feature, info["chat_id"], section)
    if feature == "link_rotate":
        await _link_rotate_mapping_setup(info["chat_id"], section)
    await state.clear()
    with suppress(Exception):
        await callback.message.delete()
    text = "Channel added to this feature." if added else "Channel is already in this feature."
    await callback.message.answer(owner_screen("Done", text), parse_mode="HTML")
    await answer(callback, "Channel added")


@router.callback_query(F.data == "pv:ch:cancel", StateFilter(ChannelFlow.waiting_for_confirm))
async def channel_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    with suppress(Exception):
        await callback.message.delete()
    await callback.message.answer(owner_screen("Cancelled", "Nothing was added."), parse_mode="HTML")
    await answer(callback)


async def _link_rotate_mapping_setup(channel_id: int, section: str) -> None:
    """Explicitly map a new source to destinations (and vice versa)."""
    if section == "source":
        destinations = await db.list_feature_channels("link_rotate", "destination")
        for dest in destinations:
            await db.create_mapping(channel_id, dest["chat_id"], 12)
        await _ensure_source_link(channel_id)
    elif section == "destination":
        sources = await db.list_feature_channels("link_rotate", "source")
        for source in sources:
            await db.create_mapping(source["chat_id"], channel_id, 12)


async def _ensure_source_link(source_id: int) -> None:
    mappings = await db.list_mappings(source_id=source_id)
    if not mappings:
        return
    if any(m.get("current_active_invite_link") for m in mappings):
        return
    try:
        link = await current_bot().create_chat_invite_link(
            chat_id=source_id, name="Private Vault active", creates_join_request=False
        )
    except Exception as exc:
        log.warning("Could not create initial source invite: %s", exc)
        return
    for mapping in mappings:
        await db.execute(
            "UPDATE pv_link_mappings SET current_active_invite_link = $2 WHERE id = $1",
            mapping["id"], link.invite_link,
        )


_current_bot = None


def set_bot(bot) -> None:
    global _current_bot
    _current_bot = bot


def current_bot():
    return _current_bot


@router.callback_query(F.data.startswith("pv:ch:remove:"))
async def channel_remove_ask(callback: CallbackQuery) -> None:
    _, _, _, feature, chat_id = callback.data.split(":", 4)
    await callback.message.edit_text(
        owner_screen("Remove channel?", f"Remove <code>{chat_id}</code> from <b>{feature}</b> only? Other features keep their own lists."),
        parse_mode="HTML",
        reply_markup=remove_confirm_keyboard(feature, int(chat_id)),
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:ch:remove_confirm:"))
async def channel_remove_confirm(callback: CallbackQuery, bot) -> None:
    from contextlib import suppress

    _, _, _, feature, chat_id = callback.data.split(":", 4)
    chat_id = int(chat_id)
    await db.remove_feature_channel(feature, chat_id)
    if feature == "link_rotate":
        from vault.rotation import neutralise_channel

        await neutralise_channel(bot, chat_id, source=(chat_id in {
            m["source_chat_id"] for m in await db.list_mappings()
        }))
    with suppress(Exception):
        await callback.message.delete()
    await callback.message.answer(owner_screen("Removed", "The channel was removed from this feature."), parse_mode="HTML")
    await answer(callback, "Removed")


@router.callback_query(F.data.startswith("pv:ch:offer:"))
async def channel_offer_ask(callback: CallbackQuery) -> None:
    _, _, _, feature, chat_id = callback.data.split(":", 4)
    await callback.message.edit_text(
        owner_screen("Add to feature?", f"Add channel <code>{chat_id}</code> to <b>{feature}</b>?"),
        parse_mode="HTML",
        reply_markup=confirm_keyboard(f"pv:ch:offer_confirm:{feature}:{chat_id}", "pv:ch:ignore"),
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:ch:offer_confirm:"))
async def channel_offer_confirm(callback: CallbackQuery, bot) -> None:
    _, _, _, feature, chat_id = callback.data.split(":", 4)
    chat_id = int(chat_id)
    section = "source" if feature == "link_rotate" else ("backup" if feature == "strict_entry" else "default")
    try:
        info, result = await check_channel(bot, chat_id, feature, section)
        if result["missing"]:
            await answer(callback, "Missing required permissions: " + ", ".join(result["missing"]), True)
            return
        await db.upsert_channel(chat_id, info["title"], info["username"], info["public_link"],
                                info["chat_type"], info["rights"]["is_admin"], info["rights"])
        await db.add_feature_channel(feature, chat_id, section)
        if feature == "link_rotate":
            await _link_rotate_mapping_setup(chat_id, section)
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
        await db.remove_channel_everywhere(chat.id)
        from vault.rotation import neutralise_channel

        await neutralise_channel(bot, chat.id, source=True, full_removal=True)
        reason = "Bot was removed or kicked; channel removed from all features."
        markup = None
    elif not admined:
        # Admin rights lost: every feature association depending on admin rights
        # is disabled; other associations stay only if their rights still hold.
        affected = []
        for feature, section in [(r["feature"], r["section"]) for r in await db.fetch(
            "SELECT feature, section FROM pv_feature_channels WHERE channel_id = $1", chat.id
        )]:
            if missing_rights(feature, section, info["rights"]):
                await db.remove_feature_channel(feature, chat.id, section)
                affected.append(f"{feature}/{section}")
        reason = "Bot lost admin rights." + (f" Disabled: {', '.join(affected)}." if affected else "")
        markup = feature_add_offer("link_rotate", chat.id) if affected else None
    else:
        reason = "Bot was added or promoted. No feature was changed automatically."
        markup = feature_add_offer("link_rotate", chat.id)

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
