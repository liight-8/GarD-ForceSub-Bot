"""Request Approval: fast, idempotent join-request approval with welcome DM."""

from __future__ import annotations

import logging
from datetime import timedelta

from aiogram import Router, F
from aiogram.types import CallbackQuery

from config import APPROVAL_DELAY_SECONDS
import vault.db as db
from domain import retry_after_seconds, send_attempts_exhausted, utcnow
from vault.common import answer, is_owner, notify_owner, telegram_error_code, safe_message_edit
from vault.keyboards import back, channel_remove_keyboard
from vault.texts import owner_screen

log = logging.getLogger("pv.approval")
setup_router = Router()
setup_router.callback_query.filter(lambda cb: is_owner(cb.from_user.id))


@setup_router.callback_query(F.data.in_(["pv:ra:view", "pv:ra:remove"]))
async def approval_manage(callback: CallbackQuery) -> None:
    channels = await db.list_feature_channels("request_approval")
    if callback.data.endswith("view"):
        body = "<blockquote>" + ("\n".join(f"{c['title']} (<code>{c['chat_id']}</code>)" for c in channels) or "No channels configured here.") + "</blockquote>"
        await safe_message_edit(callback.message,
            owner_screen("Request Approval channels", body),
            parse_mode="HTML", reply_markup=back("pv:ra:home"),
        )
    else:
        await safe_message_edit(callback.message,
            owner_screen("Remove channel", "Only this feature's list is changed."),
            reply_markup=channel_remove_keyboard("request_approval", channels), parse_mode="HTML",
        )
    await answer(callback)


async def handle_join_request(bot, request) -> None:
    """Queue the request; never create a Statistics/Broadcast user record."""
    created = await db.record_approval_request(request.chat.id, request.from_user.id)
    if not created:
        existing = await db.fetchrow(
            "SELECT status FROM pv_approval_requests WHERE channel_id = $1 AND user_id = $2",
            request.chat.id, request.from_user.id,
        )
        if existing and existing["status"] == "approved":
            return  # Duplicate Telegram update: no second approval or DM.
    # Approve immediately for a normal trickle; only slow down a burst so
    # Telegram's join-request API limits are respected.
    recent = int(await db.value(
        """
        SELECT COUNT(*) FROM pv_approval_requests
        WHERE status = 'approved' AND updated_at >= NOW() - INTERVAL '2 seconds'
        """
    ) or 0)
    delay = APPROVAL_DELAY_SECONDS if recent >= 2 else 0
    await db.set_approval_status(
        request.chat.id, request.from_user.id, "pending",
        next_attempt_at=utcnow() + timedelta(seconds=delay),
    )


async def process_due_approval(bot, request: dict) -> None:
    channel_id, user_id = request["channel_id"], request["user_id"]
    lock_key = f"approval:{channel_id}:{user_id}"
    if not await db.try_lock(lock_key, "approval", 120):
        return
    try:
        latest = await db.fetchrow(
            "SELECT * FROM pv_approval_requests WHERE channel_id = $1 AND user_id = $2",
            channel_id, user_id,
        )
        if not latest or latest["status"] != "pending":
            return
        attempts = int(latest["attempts"] or 0) + 1
        try:
            await bot.approve_chat_join_request(chat_id=channel_id, user_id=user_id)
        except Exception as exc:
            code = telegram_error_code(exc)
            if send_attempts_exhausted(attempts):
                await db.set_approval_status(channel_id, user_id, "failed", attempts, None, code)
                await notify_owner(
                    bot,
                    f"<b>Join request not approved</b>\n\nChannel <code>{channel_id}</code>, user "
                    f"<code>{user_id}</code>: {code} after {attempts} attempts.",
                    fingerprint=f"approval|fail|{channel_id}|{user_id}|{code}",
                )
            else:
                delay = max(3, int(retry_after_seconds(exc) or 2 ** attempts))
                await db.set_approval_status(
                    channel_id, user_id, "pending", attempts,
                    utcnow() + timedelta(seconds=delay), code,
                )
            return

        await db.set_approval_status(channel_id, user_id, "approved", attempts, None, None)
        channel = await db.get_channel(channel_id)
        template = await db.get_text("approval_welcome")
        text = template.replace("{channel}", channel["title"] if channel else str(channel_id))
        try:
            await bot.send_message(user_id, f"<blockquote>{escape(text)}</blockquote>", parse_mode="HTML")
        except Exception as exc:
            # Approval remains successful; DM failure never reverses it.
            await notify_owner(
                bot,
                "<b>Welcome DM not delivered</b>\n\n"
                f"Approval for user <code>{user_id}</code> in <code>{channel_id}</code> succeeded. "
                f"Reason: {telegram_error_code(exc)}. No retry or reversal was performed.",
                fingerprint=f"approval|dm|{user_id}|{channel_id}",
            )
    finally:
        await db.release_lock(lock_key, "approval")
