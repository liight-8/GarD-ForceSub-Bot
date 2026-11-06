import asyncio
import json
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import Router, F, Bot
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.exceptions import TelegramBadRequest

import database as db

log = logging.getLogger("gard.hourly")
IST = ZoneInfo("Asia/Kolkata")


class HourlyFlow(StatesGroup):
    add_channel = State()
    interval_value = State()
    schedule_value = State()
    collect_auto = State()
    collect_queue = State()


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def btn(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def hourly_post_router(bot: Bot, owner_id: int) -> Router:
    router = Router(name="gard-hourly-post")

    def is_owner(user_id):
        return user_id == owner_id

    async def channel_picker(target, action):
        channels = await db.get_hourly_channels()
        rows = [[btn(ch["channel_name"][:32], f"hp:{action}:{ch['channel_id']}")] for ch in channels]
        rows.append([btn("Add Channel", "hp:add_channel")])
        rows.append([btn("Back", "owner_back")])
        await target.edit_text("Select a channel:", reply_markup=kb(rows))

    async def channel_panel(target, channel_id):
        ch = await db.get_hourly_channel(channel_id)
        if not ch:
            return await target.edit_text("Channel not found.", reply_markup=kb([[btn("Back", "hp:channels")]]))
        interval_status = "ON" if ch["interval_enabled"] else "OFF"
        schedule_status = "ON" if ch["schedule_enabled"] else "OFF"
        text = (
            f"CHANNEL: {ch['channel_name']}\nID: {channel_id}\n\n"
            f"Interval: {ch['interval_minutes']} minutes — {interval_status}\n"
            f"Scheduled: {', '.join(ch['schedule_times'] or []) or 'Not set'} — {schedule_status}\n"
            f"Post mode: {ch['mode']}\nSaved posts: {len(ch['message_ids'] or [])}"
        )
        await target.edit_text(text, reply_markup=kb([
            [btn("Manage Time", f"hp:time:{channel_id}"), btn("Manage Post", f"hp:post:{channel_id}")],
            [btn("Remove Channel", f"hp:remove:{channel_id}")],
            [btn("Back", "hp:channels")]
        ]))

    @router.callback_query(F.data == "owner_hourly_post")
    async def home(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await state.clear()
        await call.message.edit_text("HOURLY POST\n\nManage independent posting for each channel.", reply_markup=kb([
            [btn("Manage Time", "hp:channels_time"), btn("Manage Post", "hp:channels_post")],
            [btn("Channel", "hp:channels")],
            [btn("Back", "owner_back")]
        ]))
        await call.answer()

    @router.callback_query(F.data.in_({"hp:channels", "hp:channels_time", "hp:channels_post"}))
    async def channels(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        action = {"hp:channels": "select", "hp:channels_time": "time", "hp:channels_post": "post"}[call.data]
        await channel_picker(call.message, action)
        await call.answer()

    @router.callback_query(F.data == "hp:add_channel")
    async def add_channel_start(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await state.clear()
        await state.set_state(HourlyFlow.add_channel)
        await call.message.edit_text(
            "Send the channel username or numeric Channel ID.\n"
            "Add the bot as an administrator first.",
            reply_markup=kb([[btn("Back", "hp:channels")]])
        )
        await call.answer()

    @router.message(HourlyFlow.add_channel)
    async def add_channel_save(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        raw = (message.text or "").strip()
        if not raw:
            return await message.answer("Send a channel username or numeric ID.")
        try:
            channel = await bot.get_chat(int(raw) if raw.lstrip("-").isdigit() else raw)
            member = await bot.get_chat_member(channel.id, bot.id)
            if member.status not in ("administrator", "creator"):
                return await message.answer("Please add the bot as a channel administrator.")
            created = await db.add_hourly_channel(channel.id, channel.title or str(channel.id))
        except Exception as exc:
            log.warning("Hourly channel validation failed: %s", exc)
            return await message.answer("Channel not accessible. Check its ID and bot admin permission.")
        await state.clear()
        await message.answer(
            "Channel added." if created else "This channel is already added.",
            reply_markup=kb([[btn("Manage Hourly Post", "owner_hourly_post")]])
        )

    @router.callback_query(F.data.startswith("hp:select:"))
    async def select_channel(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        channel_id = int(call.data.rsplit(":", 1)[1])
        await channel_panel(call.message, channel_id)
        await call.answer()

    @router.callback_query(F.data.startswith("hp:time:"))
    async def time_menu(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        channel_id = int(call.data.rsplit(":", 1)[1])
        ch = await db.get_hourly_channel(channel_id)
        if not ch:
            return await call.answer("Channel not found.", show_alert=True)
        rows = [
            [btn(f"Interval ({ch['interval_minutes']} min)", f"hp:interval:{channel_id}")],
            [btn("ON" if ch["interval_enabled"] else "OFF", f"hp:toggle:interval:{channel_id}")],
            [btn("Scheduled", f"hp:schedule:{channel_id}")],
            [btn("ON" if ch["schedule_enabled"] else "OFF", f"hp:toggle:schedule:{channel_id}")],
            [btn("Back", f"hp:select:{channel_id}")]
        ]
        await call.message.edit_text("MANAGE TIME\n\nChoose Interval or Scheduled. Toggle is directly below each setting.", reply_markup=kb(rows))
        await call.answer()

    @router.callback_query(F.data.startswith("hp:interval:"))
    async def interval_start(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        channel_id = int(call.data.rsplit(":", 1)[1])
        await state.clear()
        await state.update_data(hourly_channel_id=channel_id)
        await state.set_state(HourlyFlow.interval_value)
        await call.message.edit_text("Send interval in minutes (minimum 1). Example: 60", reply_markup=kb([[btn("Back", f"hp:time:{channel_id}")]]))
        await call.answer()

    @router.message(HourlyFlow.interval_value)
    async def interval_save(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        try:
            minutes = int((message.text or "").strip())
            if not 1 <= minutes <= 525600:
                raise ValueError
        except ValueError:
            return await message.answer("Send a number from 1 to 525600 minutes.")
        data = await state.get_data()
        channel_id = data["hourly_channel_id"]
        await db.set_hourly_interval(channel_id, minutes)
        await state.clear()
        await message.answer(f"Interval saved: {minutes} minutes.", reply_markup=kb([[btn("Manage Time", f"hp:time:{channel_id}")]]))

    @router.callback_query(F.data.startswith("hp:schedule:"))
    async def schedule_start(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        channel_id = int(call.data.rsplit(":", 1)[1])
        await state.clear()
        await state.update_data(hourly_channel_id=channel_id)
        await state.set_state(HourlyFlow.schedule_value)
        await call.message.edit_text(
            "Send daily posting times in IST, separated by commas.\nExample: 09:00, 13:30, 20:00",
            reply_markup=kb([[btn("Back", f"hp:time:{channel_id}")]])
        )
        await call.answer()

    @router.message(HourlyFlow.schedule_value)
    async def schedule_save(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        raw = (message.text or "").strip()
        try:
            times = sorted(set(x.strip() for x in raw.split(",")))
            if not times or any(len(x) != 5 or x[2] != ":" or not (0 <= int(x[:2]) <= 23 and 0 <= int(x[3:]) <= 59) for x in times):
                raise ValueError
        except ValueError:
            return await message.answer("Invalid time. Use HH:MM, for example 09:00, 20:30.")
        data = await state.get_data()
        channel_id = data["hourly_channel_id"]
        await db.set_hourly_schedule(channel_id, times)
        await state.clear()
        await message.answer("Daily schedule saved: " + ", ".join(times), reply_markup=kb([[btn("Manage Time", f"hp:time:{channel_id}")]]))

    @router.callback_query(F.data.startswith("hp:toggle:"))
    async def toggle(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        _, _, mode, channel_raw = call.data.split(":")
        channel_id = int(channel_raw)
        ch = await db.get_hourly_channel(channel_id)
        if not ch:
            return await call.answer("Channel not found.", show_alert=True)
        current = ch["interval_enabled"] if mode == "interval" else ch["schedule_enabled"]
        enabled = not current
        if enabled and not (ch["message_ids"] or []):
            return await call.answer("Upload posts in Manage Post first.", show_alert=True)
        if mode == "schedule" and enabled and not (ch["schedule_times"] or []):
            return await call.answer("Set schedule times first.", show_alert=True)
        first_run = next_scheduled_run(ch.get("schedule_times") or [], datetime.now(IST)) if enabled and mode == "schedule" else None
        await db.toggle_hourly_mode(channel_id, mode, enabled, first_run)
        await call.answer("ON" if enabled else "OFF", show_alert=True)
        await time_menu_refresh(call.message, channel_id)

    async def time_menu_refresh(target, channel_id):
        ch = await db.get_hourly_channel(channel_id)
        await target.edit_text("MANAGE TIME\n\nChoose Interval or Scheduled.", reply_markup=kb([
            [btn(f"Interval ({ch['interval_minutes']} min)", f"hp:interval:{channel_id}")],
            [btn("ON" if ch["interval_enabled"] else "OFF", f"hp:toggle:interval:{channel_id}")],
            [btn("Scheduled", f"hp:schedule:{channel_id}")],
            [btn("ON" if ch["schedule_enabled"] else "OFF", f"hp:toggle:schedule:{channel_id}")],
            [btn("Back", f"hp:select:{channel_id}")]
        ]))

    @router.callback_query(F.data.startswith("hp:post:"))
    async def post_menu(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        channel_id = int(call.data.rsplit(":", 1)[1])
        ch = await db.get_hourly_channel(channel_id)
        if not ch:
            return await call.answer("Channel not found.", show_alert=True)
        await call.message.edit_text("MANAGE POST\n\nChoose Auto Post or Queue Post.", reply_markup=kb([
            [btn("Auto Post", f"hp:auto:{channel_id}"), btn("Queue Post", f"hp:queue:{channel_id}")],
            [btn("Back", f"hp:select:{channel_id}")]
        ]))
        await call.answer()

    async def start_collect(call, state, channel_id, mode):
        await state.clear()
        await state.update_data(hourly_channel_id=channel_id, hourly_mode=mode, hourly_ids=[], hourly_source=call.message.chat.id)
        await state.set_state(HourlyFlow.collect_auto if mode == "auto" else HourlyFlow.collect_queue)
        await call.message.edit_text(
            f"{'AUTO POST' if mode == 'auto' else 'QUEUE POST'}\n\n"
            "Now send 1–20 text, image or link messages one by one. "
            "For image albums, send the album as usual. When finished, send DONE. "
            "Do not send other messages between content items.",
            reply_markup=kb([[btn("Cancel", f"hp:post:{channel_id}")]])
        )

    @router.callback_query(F.data.startswith("hp:auto:"))
    async def auto_start(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await start_collect(call, state, int(call.data.rsplit(":", 1)[1]), "auto")
        await call.answer()

    @router.callback_query(F.data.startswith("hp:queue:"))
    async def queue_start(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await start_collect(call, state, int(call.data.rsplit(":", 1)[1]), "queue")
        await call.answer()

    async def collect_message(message: Message, state: FSMContext, mode):
        if not is_owner(message.from_user.id):
            return
        data = await state.get_data()
        raw = (message.text or "").strip()
        if raw.upper() == "DONE":
            ids = data.get("hourly_ids", [])
            if not ids:
                return await message.answer("No posts received. Send content first.")
            await db.set_hourly_content(data["hourly_channel_id"], mode, data["hourly_source"], ids)
            await state.clear()
            return await message.answer(
                f"{'Auto Post' if mode == 'auto' else 'Queue Post'} saved: {len(ids)} messages.\n"
                "You can now enable Interval or Scheduled in Manage Time.",
                reply_markup=kb([[btn("Manage Time", f"hp:time:{data['hourly_channel_id']}")]])
            )
        allowed = message.text is not None or message.photo is not None
        if not allowed:
            return await message.answer("Only text, images and links are supported.")
        ids = data.get("hourly_ids", [])
        if len(ids) >= 20:
            return await message.answer("Maximum 20 posts per channel. Send DONE to save.")
        ids.append(message.message_id)
        await state.update_data(hourly_ids=ids)
        await message.answer(f"Added {len(ids)}/20. Send next post or DONE.")

    @router.message(HourlyFlow.collect_auto)
    async def collect_auto(message: Message, state: FSMContext):
        await collect_message(message, state, "auto")

    @router.message(HourlyFlow.collect_queue)
    async def collect_queue(message: Message, state: FSMContext):
        await collect_message(message, state, "queue")

    @router.callback_query(F.data.startswith("hp:remove:"))
    async def remove_channel(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        channel_id = int(call.data.rsplit(":", 1)[1])
        await db.remove_hourly_channel(channel_id)
        await call.answer("Channel removed.", show_alert=True)
        await channel_picker(call.message, "select")

    return router


def next_scheduled_run(times, now):
    candidates = []
    for offset in range(0, 3):
        day = (now + timedelta(days=offset)).date()
        for value in times:
            hour, minute = map(int, value.split(":"))
            candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)
            if candidate > now:
                candidates.append(candidate)
    return min(candidates) if candidates else now + timedelta(days=1)


async def hourly_post_worker(bot: Bot):
    while True:
        try:
            due = await db.get_due_hourly_channels()
            for channel in due:
                channel_id = channel["channel_id"]
                ids = channel.get("message_ids") or []
                source_chat = channel.get("source_chat")
                if not ids or not source_chat:
                    await db.advance_hourly_channel(channel_id, None, disable=True)
                    continue
                try:
                    if channel["mode"] == "auto":
                        # One Telegram copyMessages request sends the complete batch.
                        await bot.copy_messages(channel_id, source_chat, [int(x) for x in ids])
                        next_index = 0
                        disable = False
                    else:
                        index = int(channel.get("queue_index") or 0)
                        if index >= len(ids):
                            next_index = 0
                            disable = True
                        else:
                            await bot.copy_message(channel_id, source_chat, int(ids[index]))
                            next_index = index + 1
                            disable = next_index >= len(ids)
                    now = datetime.now(IST)
                    if disable:
                        next_run = None
                    elif channel["schedule_enabled"]:
                        next_run = next_scheduled_run(channel.get("schedule_times") or [], now)
                    else:
                        next_run = now + timedelta(minutes=int(channel["interval_minutes"]))
                    await db.advance_hourly_channel(channel_id, next_run, next_index, disable)
                except Exception:
                    log.exception("Hourly Post failed for channel %s", channel_id)
                    await db.advance_hourly_channel(channel_id, datetime.now(IST) + timedelta(minutes=1))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Hourly Post worker error")
        await asyncio.sleep(1)
