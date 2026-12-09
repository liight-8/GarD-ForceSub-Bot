"""Shared owner-only safety helpers: guards, REST retries, notifications."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import CallbackQuery, Message

from config import ERROR_DEDUP_WINDOW, OWNER_IDS
import vault.db as db

log = logging.getLogger("pv.common")


def is_owner(user_id: int | None) -> bool:
    return user_id is not None and int(user_id) in OWNER_IDS


async def answer(callback: CallbackQuery, text: str | None = None, alert: bool = False) -> None:
    with suppress(Exception):
        await callback.answer(text=text, show_alert=alert)


async def safe_message_edit(message: Message, text: str, **kwargs) -> bool:
    """Treat Telegram's identical-message edit response as a harmless no-op."""
    try:
        await message.edit_text(text, **kwargs)
        return True
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return True
        raise


async def safe_delete(bot, chat_id: int, message_id: int | None) -> bool:
    if not message_id:
        return False
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
        return True
    except TelegramRetryAfter as exc:
        await asyncio.sleep(max(1, float(exc.retry_after) + 1))
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
            return True
        except Exception as retry_exc:
            log.info("safe_delete retry failed (%s): %s", chat_id, retry_exc)
            return False
    except TelegramBadRequest as exc:
        text = str(exc).lower()
        if "message is not modified" in text:
            return True
        log.info("safe_delete failed (%s): %s", chat_id, exc)
        return False
    except Exception as exc:
        log.info("safe_delete failed (%s): %s", chat_id, exc)
        return False


async def safe_edit(bot, chat_id: int, message_id: int | None, text: str, markup=None) -> bool:
    if not message_id:
        return False
    try:
        await bot.edit_message_text(
            chat_id=chat_id, message_id=message_id, text=text,
            reply_markup=markup, parse_mode="HTML", disable_web_page_preview=True,
        )
        return True
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return True
        log.info("safe_edit failed (%s): %s", chat_id, exc)
        return False
    except Exception as exc:
        log.info("safe_edit failed (%s): %s", chat_id, exc)
        return False


async def notify_owner(bot, text: str, markup=None, fingerprint: str | None = None) -> bool:
    """Owner-only notifications, deduplicated by fingerprint for one hour."""
    if fingerprint and not await db.should_notify(fingerprint, int(ERROR_DEDUP_WINDOW.total_seconds())):
        return False
    for owner_id in sorted(OWNER_IDS):
        with suppress(Exception):
            await bot.send_message(owner_id, text, parse_mode="HTML", reply_markup=markup)
    return True


async def handle_retry_after(exc: Exception, attempt: int, cap: float = 65) -> float:
    """Bounded backoff that honours Telegram RetryAfter."""
    delay = float(getattr(exc, "retry_after", 0) or 0)
    if not delay:
        delay = min(2 ** max(0, attempt), cap)
    await asyncio.sleep(min(max(delay, 1), cap))
    return delay


def telegram_error_code(exc: Exception) -> str:
    if isinstance(exc, TelegramRetryAfter):
        return "RETRY_AFTER"
    if isinstance(exc, TelegramForbiddenError):
        return "FORBIDDEN"
    if isinstance(exc, TelegramBadRequest):
        return "BAD_REQUEST"
    return type(exc).__name__.upper()


async def touch(message: Message) -> None:
    """Meaningful interactions update last_activity_at; passive events do not."""
    if message and message.from_user:
        with suppress(Exception):
            await db.touch_activity(message.from_user.id)
