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
    link_buttons = State()


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def btn(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def hourly_post_router(bot: Bot, owner_id: int) -> Router:
    router = Router(name="gard-hourly-post")

    def is_owner(user_id):
        return user_id == owner_id

    async def back_to(target, page, channel_id=None):
        if page == "home":
            await target.edit_text("HOURLY POST\n\nManage independent posting for each channel.", reply_markup=kb([
                [btn("Manage Time", "hp:channels_time"), btn("Manage Post", "hp:channels_post")],
                [btn("Channel", "hp:channels")],
                [btn("Back", "owner_back")]
            ]))
        elif page == "channels":
            await channel_picker(target, "select")
        elif page == "channel" and channel_id is not None:
            await channel_panel(target, channel_id)
        elif page == "time" and channel_id is not None:
            await time_menu_refresh(target, channel_id)
        elif page == "post" and channel_id is not None:
            await post_menu_refresh(target, channel_id)

    async def channel_picker(target, action):
        channels = await db.get_hourly_channels()
        rows = [[btn(ch["channel_name"][:32], f"hp:{action}:{ch['channel_id']}")] for ch in channels]
        rows.append([btn("Add Channel", "hp:add_channel")])
        rows.append([btn("Back", "hp:home")])
        await target.edit_text("Select a channel:", reply_markup=kb(rows))

    async def channel_panel(target, channel_id):
        ch = await db.get_hourly_channel(channel_id)
        if not ch:
            return await target.edit_text("Channel not found.", reply_markup=kb([[btn("Back", "hp:channels")]]))
        interval = format_interval(ch["interval_minutes"])
        text = (
            f"CHANNEL: {ch['channel_name']}\nID: {channel_id}\n\n"
            f"Interval: {interval} — {'ON' if ch['interval_enabled'] else 'OFF'}\n"
            f"Scheduled: {', '.join(ch['schedule_times'] or []) or 'Not set'} — {'ON' if ch['schedule_enabled'] else 'OFF'}\n"
            f"Post mode: {ch['mode']}\nSaved posts: {len(ch['message_ids'] or [])}"
        )
        await target.edit_text(text, reply_markup=kb([
            [btn("Manage Time", f"hp:time:{channel_id}"), btn("Manage Post", f"hp:post:{channel_id}")],
            [btn("Remove Channel", f"hp:remove:{channel_id}")],
            [btn("Back", "hp:channels")]
        ]))

    async def time_menu_refresh(target, channel_id):
        ch = await db.get_hourly_channel(channel_id)
        text = (
            "MANAGE TIME\n\n"
            "Interval: Define how frequently your posts are sent (e.g., every 1 hour).\n\n"
            "Scheduled: Upload and manage the single posts or bulk batches that will follow this schedule.\n\n"
            f"Current interval: {format_interval(ch['interval_minutes'])}\n"
            f"Daily schedule (IST): {', '.join(ch['schedule_times'] or []) or 'Not set'}"
        )
        await target.edit_text(text, reply_markup=kb([
            [btn("Interval", f"hp:interval:{channel_id}"), btn("Scheduled", f"hp:schedule:{channel_id}")],
            [btn("Interval " + ("ON" if ch["interval_enabled"] else "OFF"), f"hp:toggle:interval:{channel_id}"),
             btn("Scheduled " + ("ON" if ch["schedule_enabled"] else "OFF"), f"hp:toggle:schedule:{channel_id}")],
            [btn("Back", f"hp:select:{channel_id}")]
        ]))

    async def post_menu_refresh(target, channel_id):
        ch = await db.get_hourly_channel(channel_id)
        await target.edit_text(
            "MANAGE POST\n\n"
            "Auto Post: Repeats the complete saved batch each time. Supports text, photos, captions and URL buttons.\n\n"
            "Queue Post: Sends one saved message per run, then moves to the next. Supports text, photos, captions, videos, GIFs, stickers and other Telegram message types.",
            reply_markup=kb([
                [btn("Auto Post", f"hp:auto:{channel_id}"), btn("Queue Post", f"hp:queue:{channel_id}")],
                [btn("Back", f"hp:select:{channel_id}")]
            ])
        )

    @router.callback_query(F.data == "hp:home")
    async def home(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await state.clear()
        await back_to(call.message, "home")
        await call.answer()

    @router.callback_query(F.data.in_({"hp:channels", "hp:channels_time", "hp:channels_post"}))
    async def channels(call: CallbackQuery, state: FSMContext):
        await state.clear()
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await channel_picker(call.message, {"hp:channels": "select", "hp:channels_time": "time", "hp:channels_post": "post"}[call.data])
        await call.answer()

    @router.callback_query(F.data == "hp:back:home")
    async def back_home(call: CallbackQuery, state: FSMContext):
        await state.clear()
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await back_to(call.message, "home")
        await call.answer()

    @router.callback_query(F.data == "hp:add_channel")
    async def add_channel_start(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await state.clear()
        await state.set_state(HourlyFlow.add_channel)
        await call.message.edit_text("ADD CHANNEL\n\nSend the channel username or numeric Channel ID. Add the bot as an administrator first.", reply_markup=kb([[btn("Back", "hp:channels")]]))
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
        await message.answer("Channel added." if created else "This channel is already added.", reply_markup=kb([[btn("Back to Hourly Post", "hp:home")]]))

    @router.callback_query(F.data.startswith("hp:select:"))
    async def select_channel(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await channel_panel(call.message, int(call.data.rsplit(":", 1)[1]))
        await call.answer()

    @router.callback_query(F.data.startswith("hp:time:"))
    async def time_menu(call: CallbackQuery, state: FSMContext):
        await state.clear()
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await time_menu_refresh(call.message, int(call.data.rsplit(":", 1)[1]))
        await call.answer()

    @router.callback_query(F.data.startswith("hp:interval:"))
    async def interval_start(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        channel_id = int(call.data.rsplit(":", 1)[1])
        await state.clear()
        await state.update_data(hourly_channel_id=channel_id)
        await state.set_state(HourlyFlow.interval_value)
        await call.message.edit_text(
            "INTERVAL SETTINGS\n\n"
            "Define how frequently your posts are sent.\n"
            "Send a value from 1m to 60m, or 1h to 24h.\n\n"
            "Examples: 1m, 30m, 1h, 6h, 24h.",
            reply_markup=kb([[btn("Back", f"hp:time:{channel_id}")]])
        )
        await call.answer()

    @router.message(HourlyFlow.interval_value)
    async def interval_save(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        raw = (message.text or "").strip().lower()
        try:
            if raw.endswith("m"):
                value = int(raw[:-1])
                if not 1 <= value <= 60:
                    raise ValueError
                minutes = value
            elif raw.endswith("h"):
                value = int(raw[:-1])
                if not 1 <= value <= 24:
                    raise ValueError
                minutes = value * 60
            else:
                raise ValueError
        except ValueError:
            return await message.answer("Invalid interval. Use 1m–60m or 1h–24h. Examples: 15m, 1h, 12h.")
        data = await state.get_data()
        channel_id = data["hourly_channel_id"]
        await db.set_hourly_interval(channel_id, minutes)
        await state.clear()
        await message.answer(f"Interval saved: {format_interval(minutes)}", reply_markup=kb([[btn("Back to Manage Time", f"hp:time:{channel_id}")]]))

    @router.callback_query(F.data.startswith("hp:schedule:"))
    async def schedule_start(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        channel_id = int(call.data.rsplit(":", 1)[1])
        await state.clear()
        await state.update_data(hourly_channel_id=channel_id)
        await state.set_state(HourlyFlow.schedule_value)
        await call.message.edit_text(
            "SCHEDULED SETTINGS\n\n"
            "Upload and manage the single posts or bulk batches that will follow this schedule.\n"
            "Send daily posting times in IST (24-hour format), separated by commas.\n\n"
            "Example: 09:00, 13:30, 20:00.",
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
        await message.answer("Daily schedule saved: " + ", ".join(times) + " IST.", reply_markup=kb([[btn("Back to Manage Time", f"hp:time:{channel_id}")]]))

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
            return await call.answer("Add content in Manage Post first.", show_alert=True)
        if mode == "schedule" and enabled and not (ch["schedule_times"] or []):
            return await call.answer("Set daily times in Scheduled first.", show_alert=True)
        first_run = next_scheduled_run(ch.get("schedule_times") or [], datetime.now(IST)) if enabled and mode == "schedule" else None
        await db.toggle_hourly_mode(channel_id, mode, enabled, first_run)
        await call.answer("Enabled" if enabled else "Disabled", show_alert=True)
        await time_menu_refresh(call.message, channel_id)

    @router.callback_query(F.data.startswith("hp:post:"))
    async def post_menu(call: CallbackQuery, state: FSMContext):
        await state.clear()
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await post_menu_refresh(call.message, int(call.data.rsplit(":", 1)[1]))
        await call.answer()

    async def start_collect(call, state, channel_id, mode):
        await state.clear()
        status = await call.message.edit_text(
            f"{'AUTO POST' if mode == 'auto' else 'QUEUE POST'}\n\n"
            "Send your content now. Text, photos with captions, videos, GIFs, stickers and other Telegram posts are accepted.\n"
            "Send up to 20 messages. Albums are supported. When finished, send DONE.\n\n"
            "The counter below updates in this message; the bot will not send a confirmation for every item.",
            reply_markup=kb([[btn("Cancel", f"hp:post:{channel_id}")]])
        )
        await state.update_data(hourly_channel_id=channel_id, hourly_mode=mode, hourly_ids=[], hourly_source=call.message.chat.id, status_message_id=status.message_id)
        await state.set_state(HourlyFlow.collect_auto if mode == "auto" else HourlyFlow.collect_queue)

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
                return await message.answer("No content received yet. Send content first.")
            await state.update_data(hourly_ids=ids)
            await state.set_state(HourlyFlow.link_buttons)
            await message.bot.edit_message_text(
                "CONTENT RECEIVED\n\n"
                f"{len(ids)} message(s) collected.\n\n"
                "Optional: add URL buttons for the post. Send one button per line in this format:\n"
                "Button text | https://example.com\n\n"
                "Send SKIP if no link buttons are needed.",
                chat_id=data["hourly_source"],
                message_id=data["status_message_id"],
                reply_markup=kb([[btn("Skip links", f"hp:links_skip:{data['hourly_channel_id']}")]])
            )
            return
        if message.content_type == "service":
            return
        ids = data.get("hourly_ids", [])
        if len(ids) >= 20:
            return
        ids.append(message.message_id)
        await state.update_data(hourly_ids=ids)
        try:
            await message.bot.edit_message_text(
                f"CONTENT RECEIVED\n\n{len(ids)}/20 messages added.\nSend more content or DONE to continue.",
                chat_id=data["hourly_source"],
                message_id=data["status_message_id"]
            )
        except TelegramBadRequest:
            pass

    @router.message(HourlyFlow.collect_auto)
    async def collect_auto(message: Message, state: FSMContext):
        await collect_message(message, state, "auto")

    @router.message(HourlyFlow.collect_queue)
    async def collect_queue(message: Message, state: FSMContext):
        await collect_message(message, state, "queue")

    async def save_collected(message, state, data, links):
        await db.set_hourly_content(data["hourly_channel_id"], data["hourly_mode"], data["hourly_source"], data["hourly_ids"], links)
        await state.clear()
        await message.bot.edit_message_text(
            f"{'Auto Post' if data['hourly_mode'] == 'auto' else 'Queue Post'} saved successfully.\n"
            f"Content items: {len(data['hourly_ids'])}\nURL buttons: {len(links)}\n\n"
            "You can enable Interval or Scheduled in Manage Time.",
            chat_id=data["hourly_source"],
            message_id=data["status_message_id"],
            reply_markup=kb([[btn("Back to Manage Post", f"hp:post:{data['hourly_channel_id']}")]])
        )

    @router.callback_query(F.data.startswith("hp:links_skip:"))
    async def links_skip(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        data = await state.get_data()
        await save_collected(call.message, state, data, [])
        await call.answer("Content saved.")

    @router.message(HourlyFlow.link_buttons)
    async def links_save(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        data = await state.get_data()
        raw = (message.text or "").strip()
        links = []
        if raw.upper() != "SKIP":
            for line in raw.splitlines():
                if "|" not in line:
                    return await message.answer("Use this format: Button text | https://example.com")
                label, url = [part.strip() for part in line.split("|", 1)]
                if not label or not url.startswith("https://"):
                    return await message.answer("Each link needs button text and a valid HTTPS URL.")
                links.append({"text": label[:60], "url": url})
            if len(links) > 8:
                return await message.answer("Maximum 8 URL buttons. Send the links again.")
        await save_collected(message, state, data, links)

    @router.callback_query(F.data.startswith("hp:remove:"))
    async def remove_channel(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        channel_id = int(call.data.rsplit(":", 1)[1])
        await db.remove_hourly_channel(channel_id)
        await call.answer("Channel removed.", show_alert=True)
        await channel_picker(call.message, "select")

    @router.callback_query(F.data == "hp:noop")
    async def noop(call: CallbackQuery):
        await call.answer()

    return router


def format_interval(minutes):
    return f"{minutes // 60}h" if minutes >= 60 and minutes % 60 == 0 else f"{minutes}m"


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
                    markup = None
                    links = channel.get("link_buttons") or []
                    if links:
                        rows = [[InlineKeyboardButton(text=x["text"], url=x["url"])] for x in links]
                        markup = InlineKeyboardMarkup(inline_keyboard=rows)
                    if channel["mode"] == "auto":
                        # Copy one message at a time so the URL keyboard can be attached to the final item.
                        for index, message_id in enumerate(ids):
                            await bot.copy_message(channel_id, source_chat, int(message_id), reply_markup=markup if index == len(ids)-1 else None)
                        next_index = 0
                        disable = False
                    else:
                        index = int(channel.get("queue_index") or 0)
                        if index >= len(ids):
                            next_index = 0
                            disable = True
                        else:
                            await bot.copy_message(channel_id, source_chat, int(ids[index]), reply_markup=markup)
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
