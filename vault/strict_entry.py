"""Strict Entry: Backup/Target setup and the single-message user flow."""

from __future__ import annotations

import logging
from contextlib import suppress
from html import escape

from aiogram import Router, F
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, ChatMemberUpdated, Message, InlineKeyboardMarkup, InlineKeyboardButton

from config import INVITE_TTL
import vault.db as db
from domain import utcnow
from vault.common import answer, is_owner, notify_owner, safe_delete, touch
from vault.keyboards import back, strict_user_keyboard, strict_backup_link_mode_keyboard
from vault.texts import owner_screen, strict_user_screen

log = logging.getLogger("pv.strict")
setup_router = Router()
setup_router.callback_query.filter(lambda cb: is_owner(cb.from_user.id))
user_router = Router()
user_router.message.filter(lambda msg: not is_owner(msg.from_user.id))
user_router.callback_query.filter(lambda cb: not is_owner(cb.from_user.id))


def member_is_present(member) -> bool:
    if member.status in ("member", "administrator", "creator"):
        return True
    return member.status == "restricted" and bool(getattr(member, "is_member", False))


@setup_router.callback_query(F.data.in_(["pv:se:view", "pv:se:remove"]))
async def strict_manage(callback: CallbackQuery) -> None:
    channels = await db.list_feature_channels("strict_entry")
    if callback.data.endswith("view"):
        lines = [f"<b>{c['section']}</b>: {c['title']} (<code>{c['chat_id']}</code>)" for c in channels]
        body = "<blockquote>" + ("\n".join(lines) or "No channels configured.") + "</blockquote>"
        await callback.message.edit_text(
            owner_screen("Strict Entry channels", body),
            parse_mode="HTML", reply_markup=back("pv:se:home"),
        )
    else:
        from vault.keyboards import channel_remove_keyboard

        await callback.message.edit_text(
            owner_screen("Remove channel", "Select a channel. Other features keep their own lists."),
            reply_markup=channel_remove_keyboard("strict_entry", channels), parse_mode="HTML",
        )
    await answer(callback)


@setup_router.callback_query(F.data == "pv:se:linkmode")
async def show_backup_link_mode(callback: CallbackQuery) -> None:
    mode = await db.get_text("strict_backup_link_mode") or "direct"
    label = "Direct Invite" if mode == "direct" else "Join Request"
    await callback.message.edit_text(
        owner_screen("Backup Link Type", f"<blockquote>Current mode: <b>{label}</b>\n\nChoose how Backup channel links open for users.</blockquote>"),
        parse_mode="HTML", reply_markup=strict_backup_link_mode_keyboard(mode),
    )
    await answer(callback)


@setup_router.callback_query(F.data.startswith("pv:se:linkmode:set:"))
async def set_backup_link_mode(callback: CallbackQuery, bot) -> None:
    mode = callback.data.rsplit(":", 1)[-1]
    if mode not in ("direct", "request"):
        await answer(callback, "Invalid link type.", True)
        return
    await db.set_text("strict_backup_link_mode", mode)
    label = "Direct Invite" if mode == "direct" else "Join Request"
    await callback.message.edit_text(
        owner_screen("Backup Link Type", f"<blockquote>Current mode: <b>{label}</b>\n\nChoose how Backup channel links open for users.</blockquote>"),
        parse_mode="HTML", reply_markup=strict_backup_link_mode_keyboard(mode),
    )
    with suppress(Exception):
        await refresh_existing_user_screens(bot)
    await answer(callback, "Backup link type updated.")

@user_router.message(CommandStart())
async def strict_start(message: Message, bot) -> None:
    await db.save_user(message.from_user.id, message.from_user.first_name or "", message.from_user.username)
    previous = await db.get_user_screen(message.from_user.id)
    if previous:
        await safe_delete(bot, previous["chat_id"], previous["message_id"])
    await render_user_screen(bot, message.from_user.id, message.chat.id, new=True)
    # Incoming updates also give Render Free a chance to run overdue DB jobs.
    from vault.scheduler import check_due_on_update

    await check_due_on_update(bot)


async def live_done(bot, user_id: int, backups: list[dict]) -> tuple[dict[int, bool], bool]:
    """Live membership check; temporary API errors never permanently block."""
    done: dict[int, bool] = {}
    temporary = False
    for channel in backups:
        chat_id = channel["chat_id"]
        pending = await db.get_pending_request(user_id, chat_id)
        if pending and pending["status"] == "pending":
            done[chat_id] = True  # pending join request counts as Done for join-request backups
            continue
        try:
            member = await bot.get_chat_member(chat_id, user_id)
            done[chat_id] = member_is_present(member)
            if done[chat_id] and pending:
                await db.delete_pending_request(user_id, chat_id)
        except Exception as exc:
            log.info("Membership check failed for %s in %s: %s", user_id, chat_id, exc)
            temporary = True
            done[chat_id] = False
    return done, temporary


async def render_user_screen(bot, user_id: int, chat_id: int, new: bool = False) -> None:
    backups = await db.list_feature_channels("strict_entry", "backup")
    targets = await db.list_feature_channels("strict_entry", "target")
    if not backups and not targets:
        text = await db.get_text("strict_no_channel")
        previous = await db.get_user_screen(user_id)
        quoted = f"<blockquote>{escape(text)}</blockquote>"
        if previous and not new:
            with suppress(Exception):
                await bot.edit_message_text(
                    chat_id=previous["chat_id"], message_id=previous["message_id"],
                    text=quoted, reply_markup=None, parse_mode="HTML",
                )
            return
        if new:
            sent = await bot.send_message(chat_id, quoted, parse_mode="HTML")
            await db.save_user_screen(user_id, chat_id, sent.message_id)
        return
    done, temporary = await live_done(bot, user_id, backups)
    backups_complete = bool(backups) and all(done.get(c["chat_id"], False) for c in backups)
    if targets and not backups:
        await _grant_targets(bot, user_id, chat_id, backups)
    elif backups_complete and not temporary:
        await _grant_targets(bot, user_id, chat_id, backups)
    context = await db.get_text("strict_context") or "Join every Backup channel to unlock the Target channels."
    target_context = await db.get_text("strict_target_context") or "Join the Target channel using the button below."
    text = strict_user_screen(context, target_context, backups, targets, done)
    backup_link_mode = await db.get_text("strict_backup_link_mode") or "direct"
    backup_request_links: dict[int, str] = {}
    if backup_link_mode == "request":
        # Put a real join-request URL on each JOIN button before the user taps it.
        # Reuse the per-user/channel invite while it remains active.
        for channel in backups:
            channel_id = channel["chat_id"]
            if done.get(channel_id):
                continue
            existing = await db.get_user_invite(user_id, channel_id)
            active = (
                existing and existing["status"] == "active"
                and (not existing.get("expires_at") or existing["expires_at"] > utcnow())
            )
            if not active:
                try:
                    invite = await bot.create_chat_invite_link(
                        chat_id=channel_id,
                        expire_date=utcnow() + INVITE_TTL,
                        creates_join_request=True,
                        name=f"PV backup request {user_id}",
                    )
                    await db.save_user_invite(
                        user_id, channel_id, invite.invite_link, utcnow() + INVITE_TTL
                    )
                    existing = await db.get_user_invite(user_id, channel_id)
                except Exception as exc:
                    log.warning("Could not prepare backup request link for %s: %s", channel_id, exc)
                    existing = None
            if existing and existing.get("status") == "active":
                backup_request_links[channel_id] = existing["invite_link"]
    target_links: dict[int, str] = {}
    if targets and (not backups or backups_complete):
        # _grant_targets prepares/reuses each user's private invite before the
        # unlocked keyboard is built. Put that URL directly on the JOIN button.
        for target in targets:
            channel_id = target["chat_id"]
            if target.get("public_link"):
                target_links[channel_id] = target["public_link"]
                continue
            existing = await db.get_user_invite(user_id, channel_id)
            active = (
                existing and existing["status"] == "active"
                and (not existing.get("expires_at") or existing["expires_at"] > utcnow())
            )
            if active:
                target_links[channel_id] = existing["invite_link"]

    keyboard = strict_user_keyboard(
        backups, targets, done, backup_link_mode,
        backup_request_links=backup_request_links,
        target_links=target_links,
    )
    previous = await db.get_user_screen(user_id)
    if previous and not new:
        with suppress(Exception):
            await bot.edit_message_text(
                chat_id=previous["chat_id"], message_id=previous["message_id"],
                text=text, reply_markup=keyboard, disable_web_page_preview=True, parse_mode="HTML",
            )
        return
    if previous:
        await safe_delete(bot, previous["chat_id"], previous["message_id"])
    sent = await bot.send_message(chat_id, text, reply_markup=keyboard, disable_web_page_preview=True, parse_mode="HTML")
    await db.save_user_screen(user_id, chat_id, sent.message_id)





async def refresh_existing_user_screens(bot) -> None:
    """Re-render saved Strict Entry screens after Backup/Target configuration changes."""
    screens = await db.fetch(
        "SELECT user_id, chat_id FROM pv_user_screens WHERE kind = 'strict_entry' ORDER BY user_id"
    )
    for screen in screens:
        with suppress(Exception):
            await render_user_screen(
                bot, int(screen["user_id"]), int(screen["chat_id"]), new=False
            )


@user_router.callback_query(F.data == "pv:se:check")
async def check_callback(callback: CallbackQuery, bot) -> None:
    await touch(callback.message)
    backups = await db.list_feature_channels("strict_entry", "backup")
    done, temporary = await live_done(bot, callback.from_user.id, backups)
    if all(done.values()) and not temporary and backups:
        await _grant_targets(bot, callback.from_user.id, callback.message.chat.id, backups)
    await render_user_screen(bot, callback.from_user.id, callback.message.chat.id)
    await answer(callback, "Checked" if not temporary else "Please retry in a moment")


async def _grant_targets(bot, user_id: int, chat_id: int, backups: list[dict]) -> None:
    targets = await db.list_feature_channels("strict_entry", "target")
    for target in targets:
        if target.get("public_link"):
            continue  # Public Target uses its public link; no invite creation.
        try:
            existing = await db.get_user_invite(user_id, target["chat_id"])
            if existing and existing["status"] == "failed":
                # A previous revocation failed after a confirmed join: retry it.
                with suppress(Exception):
                    await bot.revoke_chat_invite_link(
                        chat_id=target["chat_id"], invite_link=existing["invite_link"]
                    )
                    await db.set_invite_status(user_id, target["chat_id"], "used")
                existing = await db.get_user_invite(user_id, target["chat_id"])
            active = (
                existing and existing["status"] == "active"
                and (not existing.get("expires_at") or existing["expires_at"] > utcnow())
            )
            if active:
                continue
            link = await bot.create_chat_invite_link(
                chat_id=target["chat_id"],
                member_limit=1,
                expire_date=utcnow() + INVITE_TTL,
                name=f"PV {user_id}",
            )
            await db.save_user_invite(user_id, target["chat_id"], link.invite_link, utcnow() + INVITE_TTL)
        except Exception as exc:
            log.warning("Private target invite failed for %s: %s", user_id, exc)
    if not await db.welcome_sent(user_id):
        await db.mark_welcome_sent(user_id)
        with suppress(Exception):
            welcome = await db.get_text("strict_welcome")
            await bot.send_message(user_id, f"<blockquote>{escape(welcome)}</blockquote>", parse_mode="HTML")


async def _send_join_link(callback: CallbackQuery, bot, channel_id: int, section: str) -> None:
    channel = await db.get_channel(channel_id)
    configured = await db.is_feature_channel("strict_entry", channel_id, section)
    if not channel or not configured:
        await answer(callback, "Channel is no longer configured.", True)
        return

    backup_link_mode = await db.get_text("strict_backup_link_mode") or "direct"
    url = channel.get("public_link") if section != "backup" or backup_link_mode != "request" else None
    if not url:
        if section == "target":
            existing = await db.get_user_invite(callback.from_user.id, channel_id)
            active = (
                existing and existing["status"] == "active"
                and (not existing.get("expires_at") or existing["expires_at"] > utcnow())
            )
            if active:
                url = existing["invite_link"]
            else:
                try:
                    invite = await bot.create_chat_invite_link(
                        chat_id=channel_id, member_limit=1, expire_date=utcnow() + INVITE_TTL,
                        name=f"PV {callback.from_user.id}",
                    )
                    saved = await db.save_user_invite(
                        callback.from_user.id, channel_id, invite.invite_link, utcnow() + INVITE_TTL
                    )
                    url = saved["invite_link"] if saved else invite.invite_link
                except Exception as exc:
                    log.warning("Could not create target join link for %s: %s", channel_id, exc)
                    await answer(callback, "Join link is temporarily unavailable.", True)
                    return
        else:
            try:
                invite = await bot.create_chat_invite_link(
                    chat_id=channel_id,
                    expire_date=utcnow() + INVITE_TTL,
                    creates_join_request=(backup_link_mode == "request"),
                    name=f"PV backup {callback.from_user.id}",
                )
                url = invite.invite_link
            except Exception as exc:
                log.warning("Could not create backup join link for %s: %s", channel_id, exc)
                await answer(callback, "Join link is temporarily unavailable.", True)
                return

    # Replace the pressed callback button in-place. Never send a second DM.
    markup = callback.message.reply_markup
    if markup:
        rows = []
        replaced = False
        for row in markup.inline_keyboard:
            new_row = []
            for item in row:
                if item.callback_data == callback.data:
                    new_row.append(InlineKeyboardButton(text="JOIN", url=url))
                    replaced = True
                else:
                    new_row.append(item)
            rows.append(new_row)
        if replaced:
            await callback.message.edit_reply_markup(
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
            )
        else:
            await answer(callback, "This JOIN button is already updated.")
            return
    await answer(callback, "JOIN link is ready. Tap JOIN.")


@user_router.callback_query(F.data.startswith("pv:se:backup:"))
async def backup_link(callback: CallbackQuery, bot) -> None:
    channel_id = int(callback.data.split(":")[3])
    await _send_join_link(callback, bot, channel_id, "backup")


@user_router.callback_query(F.data.startswith("pv:se:target:"))
async def target_link(callback: CallbackQuery, bot) -> None:
    backups = await db.list_feature_channels("strict_entry", "backup")
    done, temporary = await live_done(bot, callback.from_user.id, backups)
    if temporary or any(not done.get(c["chat_id"], False) for c in backups):
        await answer(callback, "Complete the required Backup joins first.", True)
        return
    channel_id = int(callback.data.split(":")[3])
    await _send_join_link(callback, bot, channel_id, "target")


@user_router.callback_query(F.data.startswith("pv:se:info:"))
async def backup_info(callback: CallbackQuery) -> None:
    channel = await db.get_channel(int(callback.data.split(":")[3]))
    await answer(callback, channel["title"] if channel else "Channel is no longer configured.")


@user_router.callback_query(F.data == "pv:se:tick")
async def backup_done(callback: CallbackQuery) -> None:
    await answer(callback, "Already completed.")


@user_router.chat_join_request()
async def join_request(update, bot) -> None:
    """Temporary pending state only; no permanent join history is stored."""
    request = update
    if await db.is_feature_channel("strict_entry", request.chat.id, "backup"):
        await db.save_pending_request(
            request.from_user.id, request.chat.id, "pending",
            utcnow() + __import__("datetime").timedelta(hours=24),
        )
        try:
            # A submitted join request satisfies this Backup condition immediately.
            # Refresh the user's existing Strict Entry message in place.
            await render_user_screen(bot, request.from_user.id, request.from_user.id)
            log.info(
                "Strict Entry request recorded and screen refreshed: user=%s channel=%s",
                request.from_user.id, request.chat.id,
            )
        except Exception:
            log.exception(
                "Could not refresh Strict Entry screen after join request: user=%s channel=%s",
                request.from_user.id, request.chat.id,
            )
    # Request Approval handles its own channels separately.
    from vault.request_approval import handle_join_request

    if await db.is_feature_channel("request_approval", request.chat.id):
        await handle_join_request(bot, request)
        from vault.scheduler import check_due_on_update

        await check_due_on_update(bot)


@user_router.chat_member()
async def user_membership_changed(update: ChatMemberUpdated, bot) -> None:
    user_id = update.from_user.id
    chat_id = update.chat.id
    if not member_is_present(update.new_chat_member):
        return
    pending = await db.get_pending_request(user_id, chat_id)
    if pending:
        await db.delete_pending_request(user_id, chat_id)
    invite = await db.get_user_invite(user_id, chat_id)
    if invite and invite["status"] == "active":
        try:
            await bot.revoke_chat_invite_link(chat_id=chat_id, invite_link=invite["invite_link"])
            await db.set_invite_status(user_id, chat_id, "used")
        except Exception as exc:
            # Never report a revocation that did not happen; retry safely later.
            await db.set_invite_status(user_id, chat_id, "failed")
            await notify_owner(
                bot,
                "<b>Invite revocation failed</b>\n\n"
                f"User <code>{user_id}</code> joined target <code>{chat_id}</code> but "
                f"{type(exc).__name__} prevented revocation. Retrying on next CHECK.",
                fingerprint=f"invite|revoke|{user_id}|{chat_id}",
            )
    with suppress(Exception):
        await render_user_screen(bot, user_id, user_id)
