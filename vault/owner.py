"""Owner panel: exact approved menu, navigation and editable text library."""

from __future__ import annotations

import logging
from contextlib import suppress
from html import escape

from aiogram import Router, F
from aiogram.filters import CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from config import TEXT_KEYS
import vault.db as db
from vault.common import answer, is_owner, safe_delete, safe_message_edit
from vault.keyboards import (
    back,
    owner_main_keyboard,
    text_editor_keyboard,
    texts_keyboard,
)
from vault.texts import OWNER_HINT, OWNER_MENU, owner_screen

log = logging.getLogger("pv.owner")
router = Router()
router.message.filter(lambda message: is_owner(message.from_user.id))
router.callback_query.filter(lambda cb: is_owner(cb.from_user.id))

HOMES = {
    "lr": ("link_rotate_home_keyboard", "<b>Link Rotate</b>\n\nMappings, publishing and invite-link rotation.", OWNER_HINT),
    "se": ("strict_entry_home_keyboard", "<b>Strict Entry</b>\n\nBackup and Target channels are separate lists.", OWNER_HINT),
    "ra": ("request_approval_home_keyboard", "<b>Request Approval</b>\n\nOnly channels added here are auto-approved.", OWNER_HINT),
    "st": ("back", "<b>Statistics</b>\n\nCounts only users who pressed /start.", OWNER_HINT),
    "bc": ("broadcast_home_keyboard", "<b>Broadcast</b>\n\nOnly started, non-blocked users receive broadcasts.", OWNER_HINT),
}
TEXT_FEATURES = {
    "link_rotate": ("lr", ["alert_template", "join_button_label"]),
    "strict_entry": ("se", ["strict_context", "strict_target_context", "strict_no_channel"]),
    "request_approval": ("ra", ["approval_welcome", "request_no_channel"]),
}
TEXT_MENUS = {
    "pv:lr:texts": "link_rotate",
    "pv:se:texts": "strict_entry",
    "pv:ra:texts": "request_approval",
}


class TextFlow(StatesGroup):
    value = State()


def _home_keyboard(key: str):
    from vault import keyboards

    if key == "back":
        return back()
    return getattr(keyboards, key)()


async def _show_texts(callback: CallbackQuery, feature: str) -> None:
    _, keys = TEXT_FEATURES[feature]
    await safe_message_edit(callback.message,
        owner_screen("Texts", "Edit, preview or reset the approved texts."),
        parse_mode="HTML",
        reply_markup=texts_keyboard(feature, keys),
    )


@router.message(CommandStart())
async def owner_start(message: Message, bot, state: FSMContext) -> None:
    await state.clear()
    previous = await db.get_owner_screen(message.from_user.id)
    if previous:
        await safe_delete(bot, previous["chat_id"], previous["message_id"])
    sent = await message.answer(OWNER_MENU, reply_markup=owner_main_keyboard())
    await db.save_owner_screen(message.from_user.id, sent.chat.id, sent.message_id)
    await db.save_user(message.from_user.id, message.from_user.first_name or "Owner", message.from_user.username)
    # The owner is not part of audience statistics.
    await db.execute("UPDATE pv_users SET started = FALSE WHERE user_id = $1", message.from_user.id)


async def owner_menu(callback: CallbackQuery, state: FSMContext) -> None:
    # Any navigation away from an in-progress flow cancels that flow. Without
    # this a stale Edit/Search/Publish state would swallow the next message.
    await state.clear()
    data = callback.data
    if data == "pv:home":
        text, markup = OWNER_MENU, owner_main_keyboard()
    elif data.startswith("pv:") and data.split(":")[1] in HOMES and data.count(":") == 2:
        key = data.split(":")[1]
        _, text, hint = HOMES[key]
        text = f"{text}\n\n<i>{hint}</i>"
        markup = _home_keyboard(HOMES[key][0])
    elif data.startswith("pv:txt:back:"):
        feature = data.split(":")[-1]
        if feature not in TEXT_FEATURES:
            await answer(callback)
            return
        await _show_texts(callback, feature)
        await answer(callback)
        return
    else:
        return
    with suppress(Exception):
        await safe_message_edit(callback.message,text, reply_markup=markup, parse_mode="HTML")
    await answer(callback)


router.callback_query.register(
    owner_menu,
    F.data.in_(["pv:home", "pv:lr:home", "pv:se:home", "pv:ra:home", "pv:bc:home"])
    | (F.data.startswith("pv:txt:back:")),
)


@router.callback_query(F.data.in_(list(TEXT_MENUS)))
async def feature_texts(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    feature = TEXT_MENUS[callback.data]
    await _show_texts(callback, feature)
    await answer(callback)


# Statistics has its own handler; give its home button a simple entry here.
@router.callback_query(F.data == "pv:st:home")
async def statistics_home(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    from vault.statistics import show_overview

    await show_overview(callback)
    await answer(callback)


@router.callback_query(F.data.startswith("pv:txt:") & ~F.data.startswith("pv:txt:back:"))
async def text_menu(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    if len(parts) == 4 and parts[2] in TEXT_FEATURES:
        feature, key, action = parts[2], parts[3], "view"
    elif len(parts) >= 5 and parts[2] in ("edit", "preview", "reset"):
        action, feature, key = parts[2], parts[3], parts[4]
    else:
        await answer(callback)
        return
    if feature not in TEXT_FEATURES or key not in TEXT_FEATURES[feature][1]:
        await answer(callback)
        return
    if action != "edit":
        await state.clear()
    if action == "view":
        value = await db.get_text(key)
        await safe_message_edit(callback.message,
            owner_screen(
                "Text",
                f"<b>{key}</b>\n\n<pre>{escape(value)}</pre>",
                "Edit, preview or reset this text.",
            ),
            reply_markup=text_editor_keyboard(feature, key), parse_mode="HTML",
        )
    elif action == "edit":
        await state.set_state(TextFlow.value)
        await state.update_data(feature=feature, key=key)
        await safe_message_edit(callback.message,
            owner_screen("Edit text", f"Send the new value for <b>{key}</b>.", "Type /cancel to abort."),
            parse_mode="HTML", reply_markup=back(f"pv:txt:{feature}:{key}"),
        )
    elif action == "preview":
        value = await db.get_text(key)
        await safe_message_edit(callback.message,
            owner_screen("Preview", f"<pre>{escape(value)}</pre>", "This is exactly what users will see."),
            parse_mode="HTML", reply_markup=text_editor_keyboard(feature, key),
        )
    elif action == "reset":
        await db.set_text(key, TEXT_KEYS[key])
        await safe_message_edit(callback.message,
            owner_screen("Reset", "Default text restored."),
            parse_mode="HTML", reply_markup=text_editor_keyboard(feature, key),
        )
    elif action == "edit_cancel":
        await state.clear()
    await answer(callback)


@router.message(StateFilter(TextFlow.value), F.text)
async def save_text(message: Message, state: FSMContext) -> None:
    if message.text and message.text.startswith("/"):
        await state.clear()
        return
    data = await state.get_data()
    key = data.get("key")
    feature = data.get("feature")
    if key not in TEXT_KEYS or feature not in TEXT_FEATURES:
        await state.clear()
        return
    await db.set_text(key, message.text)
    await state.clear()
    with suppress(Exception):
        await message.delete()
    await message.answer(
        owner_screen("Saved", f"<b>{key}</b> updated."),
        parse_mode="HTML", reply_markup=text_editor_keyboard(feature, key),
    )
