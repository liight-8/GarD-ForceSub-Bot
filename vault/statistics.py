"""Statistics: /start users only, 30-day active definition, search and CSV."""

from __future__ import annotations

import logging
from contextlib import suppress

from aiogram import Router, F
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from config import OWNER_IDS
import vault.db as db
from domain import csv_export, ist_date_string
from vault.common import answer, is_owner, touch, safe_message_edit
from vault.keyboards import back, profile_keyboard, statistics_keyboard, user_rows_keyboard
from vault.texts import owner_screen

log = logging.getLogger("pv.stats")
router = Router()
router.callback_query.filter(lambda cb: is_owner(cb.from_user.id))
router.message.filter(lambda msg: is_owner(msg.from_user.id))


class SearchFlow(StatesGroup):
    query = State()


async def show_overview(callback: CallbackQuery) -> None:
    counts = await db.overview(OWNER_IDS)
    text = owner_screen(
        "Statistics",
        "<blockquote>"
        f"Total Users: {counts.get('total', 0)}\n"
        f"Active Users: {counts.get('active', 0)}\n"
        f"Blocked Users: {counts.get('blocked', 0)}\n"
        f"New Users Today (IST): {counts.get('new_today', 0)}\n\n"
        "Active = activity in the last 30 days. The owner is excluded. "
        "Blocked status is the latest known delivery state, not instant."
        "</blockquote>",
        "Only users who pressed /start are counted.",
    )
    await safe_message_edit(callback.message,text, parse_mode="HTML", reply_markup=statistics_keyboard(1, 1))
    await answer(callback)


@router.callback_query(F.data.startswith("pv:st:users:"))
async def user_page(callback: CallbackQuery) -> None:
    page = int(callback.data.split(":")[3])
    rows, total = await db.get_user_page(page, OWNER_IDS, page_size=10)
    pages = max(1, (total + 9) // 10)
    await safe_message_edit(callback.message,
        owner_screen("Users", f"Page {page} of {pages} · {total} users", "Select a user for details."),
        parse_mode="HTML", reply_markup=user_rows_keyboard(rows, page, pages),
    )
    await answer(callback)


@router.callback_query(F.data.startswith("pv:st:user:"))
async def user_profile(callback: CallbackQuery) -> None:
    _, _, _, user_id, page = callback.data.split(":")
    row = await db.get_user(int(user_id))
    if not row:
        await answer(callback, "User not found.")
        return
    await safe_message_edit(callback.message,
        owner_screen(
            "User profile",
            "<blockquote>"
            f"ID: <code>{row['user_id']}</code>\n"
            f"Name: {row['first_name'] or '-'}\n"
            f"Username: @{row['username'] or '-'}\n"
            f"Joined: {ist_date_string(row['join_date'])} IST\n"
            f"Status: {'blocked' if row['blocked'] else 'active'}"
            "</blockquote>",
        ),
        parse_mode="HTML", reply_markup=profile_keyboard(int(user_id), int(page)),
    )
    await answer(callback)


@router.callback_query(F.data == "pv:st:search")
async def search_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(SearchFlow.query)
    await safe_message_edit(callback.message,
        owner_screen("Search users", "Send a name, @username or numeric ID.", "Type /cancel to abort."),
        parse_mode="HTML", reply_markup=back("pv:st:home"),
    )
    await answer(callback)


@router.message(StateFilter(SearchFlow.query), F.text)
async def search_receive(message: Message, state: FSMContext) -> None:
    await touch(message)
    if message.text.startswith("/"):
        await state.clear()
        return
    query = message.text.lstrip("@").strip()
    rows = await db.search_users(query, OWNER_IDS)
    await state.clear()
    with suppress(Exception):
        await message.delete()
    await message.answer(
        owner_screen("Search results", f"{len(rows)} match(es) for {query}"),
        parse_mode="HTML", reply_markup=user_rows_keyboard(rows, 1),
    )


@router.callback_query(F.data == "pv:st:csv")
async def export_csv(callback: CallbackQuery, bot) -> None:
    rows = await db.export_rows(OWNER_IDS)
    data = csv_export(rows).encode("utf-8")
    await bot.send_document(
        callback.from_user.id,
        BufferedInputFile(data, filename="private_vault_users.csv"),
        caption="Users who pressed /start. Owner excluded.",
    )
    await answer(callback, "CSV exported")
