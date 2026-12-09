"""Broadcast: preview/confirm, throttled ledger-based delivery and resume."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from contextlib import suppress
from html import escape

from aiogram import Router, F
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, Message

from config import BROADCAST_BATCH_SIZE, BROADCAST_THROTTLE_SECONDS, MAX_SEND_ATTEMPTS, OWNER_IDS
import vault.db as db
from domain import parse_button_lines, retry_after_seconds
from vault.common import answer, is_owner, notify_owner, touch, safe_message_edit
from vault.keyboards import broadcast_confirm_keyboard, broadcast_home_keyboard, cancel_keyboard
from vault.texts import broadcast_report, owner_screen

log = logging.getLogger("pv.broadcast")
router = Router()
router.callback_query.filter(lambda cb: is_owner(cb.from_user.id))
router.message.filter(lambda msg: is_owner(msg.from_user.id))


class ComposeFlow(StatesGroup):
    content = State()
    buttons = State()


@router.callback_query(F.data == "pv:bc:new")
async def compose_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(ComposeFlow.content)
    await safe_message_edit(callback.message,
        owner_screen("New Broadcast", "Send one item: text/photo/video/sticker/document, or a link.", "Inline buttons are added next."),
        parse_mode="HTML", reply_markup=cancel_keyboard(),
    )
    await answer(callback)


@router.message(StateFilter(ComposeFlow.content), F.text | F.photo | F.video | F.sticker | F.document)
async def compose_content(message: Message, state: FSMContext) -> None:
    await touch(message)
    if message.text and message.text.startswith("/"):
        await state.clear()
        await message.answer(
            owner_screen("Cancelled", "Nothing was sent."),
            parse_mode="HTML", reply_markup=broadcast_home_keyboard(),
        )
        return
    payload = _payload(message)
    if not payload:
        await message.answer("Unsupported item. Send text, photo, video, sticker or document.")
        return
    await state.set_state(ComposeFlow.buttons)
    await state.update_data(payload=payload)
    with suppress(Exception):
        await message.delete()
    await message.answer(
        owner_screen("Inline buttons", "Send one 'Label | https://url' per line, or 'none'.", "Only inline buttons are supported."),
        parse_mode="HTML", reply_markup=cancel_keyboard(),
    )


def _payload(message: Message) -> dict | None:
    if message.text:
        return {"type": "text", "text": message.text}
    if message.photo:
        return {"type": "photo", "file_id": message.photo[-1].file_id, "caption": message.caption or ""}
    if message.video:
        return {"type": "video", "file_id": message.video.file_id, "caption": message.caption or ""}
    if message.sticker:
        return {"type": "sticker", "file_id": message.sticker.file_id}
    if message.document:
        return {"type": "document", "file_id": message.document.file_id, "caption": message.caption or ""}
    return None


@router.message(StateFilter(ComposeFlow.buttons), F.text)
async def compose_buttons(message: Message, state: FSMContext) -> None:
    await touch(message)
    if message.text and message.text.startswith("/"):
        await state.clear()
        return
    if message.text.strip().lower() == "none":
        buttons = []
    else:
        parsed, error = parse_button_lines(message.text)
        if error:
            await message.answer(error)
            return
        # Stored as JSON, so normalize the (label, url) pairs to dictionaries.
        buttons = [{"label": label, "url": url} for label, url in parsed]
    data = await state.get_data()
    with suppress(Exception):
        await message.delete()
    preview_text = json.dumps(data["payload"], ensure_ascii=False)[:900]
    await message.answer(
        owner_screen("Broadcast preview", f"<pre>{escape(preview_text)}</pre>\nButtons: {len(buttons)}",
                     "Confirm sends to started, non-blocked users only."),
        parse_mode="HTML", reply_markup=broadcast_confirm_keyboard(),
    )
    await state.update_data(buttons=buttons)


@router.callback_query(F.data == "pv:bc:cancel")
async def compose_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    with suppress(Exception):
        await callback.message.delete()
    await callback.message.answer(owner_screen("Cancelled", "Nothing was sent."), parse_mode="HTML", reply_markup=broadcast_home_keyboard())
    await answer(callback)


@router.callback_query(F.data == "pv:bc:confirm")
async def broadcast_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if "payload" not in data:
        await answer(callback, "Compose a broadcast first.")
        return
    operation_id = uuid.uuid4().hex
    user_ids = await db.recipients(OWNER_IDS)
    await db.create_broadcast(operation_id, data["payload"], data.get("buttons", []), user_ids)
    await state.clear()
    with suppress(Exception):
        await callback.message.delete()
    await callback.message.answer(
        owner_screen("Broadcast queued", f"Recipients: {len(user_ids)}", "Delivery is resumable and every recipient is recorded once."),
        parse_mode="HTML", reply_markup=broadcast_home_keyboard(),
    )
    await answer(callback, "Queued")


@router.callback_query(F.data == "pv:bc:status")
async def broadcast_status(callback: CallbackQuery) -> None:
    rows = await db.active_broadcasts()
    lines = [
        f"<code>{op['operation_id'][:8]}</code>: {op['status']} · "
        f"sent {op['sent']}/{op['total']} · failed {op['failed']} · blocked {op['blocked']}"
        for op in rows
    ]
    markup = broadcast_home_keyboard()
    if rows:
        markup.inline_keyboard.insert(0, [InlineKeyboardButton(
            text="Cancel Active", callback_data=f"pv:bc:cancelop:{rows[-1]['operation_id']}"
        )])
    await safe_message_edit(callback.message,
        owner_screen("Broadcast status", "<blockquote>" + ("\n".join(lines) or "No active broadcast.") + "</blockquote>"),
        parse_mode="HTML", reply_markup=markup,
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:bc:cancelop:"))
async def cancel_operation(callback: CallbackQuery) -> None:
    operation_id = callback.data.split(":")[3]
    await db.set_broadcast_status(operation_id, "cancelled", completed=True)
    await answer(callback, "Cancel requested", True)
    await broadcast_status(callback)


@router.callback_query(F.data == "pv:bc:history")
async def broadcast_history(callback: CallbackQuery) -> None:
    rows = await db.broadcast_history(10)
    lines = [
        f"{ist_short(op['created_at'])} · sent {op['sent']}/{op['total']} · failed {op['failed']} · {op['status']}"
        for op in rows
    ]
    await safe_message_edit(callback.message,
        owner_screen("Broadcast history", "<blockquote>" + ("\n".join(lines) or "No broadcasts yet.") + "</blockquote>"),
        parse_mode="HTML", reply_markup=broadcast_home_keyboard(),
    )
    await answer(callback)


def ist_short(value) -> str:
    from domain import ist_string

    return ist_string(value)


def _buttons_markup(buttons: list) -> InlineKeyboardMarkup | None:
    if not buttons:
        return None
    rows: list[list[InlineKeyboardButton]] = []
    for item in buttons:
        if isinstance(item, dict):
            label, url = item.get("label"), item.get("url")
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            # Older queued operations stored [label, url] pairs.
            label, url = item[0], item[1]
        else:
            continue
        if label and url:
            rows.append([InlineKeyboardButton(text=str(label), url=str(url))])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


async def send_broadcast_item(bot, user_id: int, content: dict, buttons: list):
    markup = _buttons_markup(buttons)
    kind = content.get("type", "text")
    if kind == "text":
        return await bot.send_message(user_id, content.get("text", ""), reply_markup=markup, disable_web_page_preview=True)
    if kind == "photo":
        return await bot.send_photo(user_id, content["file_id"], caption=content.get("caption") or None, reply_markup=markup)
    if kind == "video":
        return await bot.send_video(user_id, content["file_id"], caption=content.get("caption") or None, reply_markup=markup)
    if kind == "document":
        return await bot.send_document(user_id, content["file_id"], caption=content.get("caption") or None, reply_markup=markup)
    if kind == "sticker":
        return await bot.send_sticker(user_id, content["file_id"], reply_markup=markup)
    raise ValueError(f"Unsupported broadcast type: {kind}")


async def run_broadcast_batch(bot, operation: dict) -> None:
    """Send only Pending recipients; Sent recipients are never intentionally resent."""
    op_id = operation["operation_id"]
    if operation["status"] in ("cancelled", "done"):
        return
    lock_key = f"broadcast:{op_id}"
    if not await db.try_lock(lock_key, "broadcast", 120):
        return
    try:
        current = await db.get_broadcast(op_id)
        if not current or current["status"] in ("cancelled", "done"):
            return
        await db.set_broadcast_status(op_id, "sending")
        pending = await db.pending_recipients(op_id, BROADCAST_BATCH_SIZE)
        if not pending:
            await db.set_broadcast_status(op_id, "done", completed=True)
            summary = await db.refresh_broadcast_counts(op_id)
            await notify_owner(
                bot,
                broadcast_report(current["total"], summary["sent"], summary["failed"],
                                 summary["blocked"], False),
            )
            await db.cleanup_broadcast(op_id)
            return
        raw_content = current.get("content") or {}
        raw_buttons = current.get("buttons") or []
        content = json.loads(raw_content) if isinstance(raw_content, str) else raw_content
        buttons = json.loads(raw_buttons) if isinstance(raw_buttons, str) else raw_buttons
        for recipient in pending:
            latest = await db.get_broadcast(op_id)
            if not latest or latest["status"] == "cancelled":
                # Cancel stops scheduling new recipients as soon as safely possible.
                await db.set_broadcast_status(op_id, "cancelled", True)
                return
            user_id = recipient["user_id"]
            attempts = int(recipient["attempts"] or 0)
            try:
                await send_broadcast_item(bot, user_id, content, buttons)
                await db.mark_recipient(op_id, user_id, "sent", attempts + 1)
            except Exception as exc:
                delay = retry_after_seconds(exc)
                if delay is not None:
                    await asyncio.sleep(min(65, max(1, delay + 1)))
                from aiogram.exceptions import TelegramForbiddenError

                status = "blocked" if isinstance(exc, TelegramForbiddenError) else "failed"
                if status == "blocked":
                    await db.mark_blocked(user_id, True)
                attempts += 1
                if status == "failed" and delay is not None and attempts < MAX_SEND_ATTEMPTS:
                    # Keep this recipient Pending by not recording a terminal state;
                    # attempts and error are kept in the ledger.
                    await db.execute(
                        """
                        UPDATE pv_broadcast_recipients SET attempts = $3, last_error_code = $4,
                            updated_at = NOW() WHERE operation_id = $1 AND user_id = $2
                        """,
                        op_id, user_id, attempts, type(exc).__name__,
                    )
                    continue
                await db.mark_recipient(op_id, user_id, status, attempts, type(exc).__name__)
            await asyncio.sleep(BROADCAST_THROTTLE_SECONDS)
        summary = await db.refresh_broadcast_counts(op_id)
        remaining = await db.value(
            "SELECT COUNT(*) FROM pv_broadcast_recipients WHERE operation_id = $1 AND status = 'pending'",
            op_id,
        )
        if not remaining:
            await db.set_broadcast_status(op_id, "done", completed=True)
            await notify_owner(
                bot,
                broadcast_report(current["total"], summary["sent"], summary["failed"], summary["blocked"], False),
            )
            await db.cleanup_broadcast(op_id)
    finally:
        await db.release_lock(lock_key, "broadcast")
