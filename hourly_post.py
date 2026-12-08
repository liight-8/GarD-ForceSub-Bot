import asyncio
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
FEATURES = {"interval": "INTERVAL", "schedule": "SCHEDULE"}


class HourlyFlow(StatesGroup):
    add_channel = State()
    collect_post = State()
    interval_value = State()
    schedule_value = State()
    link_buttons = State()
    confirm_save = State()


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def btn(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def format_interval(minutes):
    return f"{minutes // 60}h" if minutes >= 60 and minutes % 60 == 0 else f"{minutes}m"


def parse_interval(raw):
    raw = raw.strip().lower()
    if raw.endswith("m"):
        value = int(raw[:-1])
        if 1 <= value <= 60:
            return value
    elif raw.endswith("h"):
        value = int(raw[:-1])
        if 1 <= value <= 24:
            return value * 60
    raise ValueError("Use 1m–60m or 1h–24h.")


def hourly_post_router(bot: Bot, owner_id: int, owner_ids=None) -> Router:
    authorized_owner_ids = {int(owner_id)}
    if owner_ids:
        authorized_owner_ids.update(int(value) for value in owner_ids)
    router = Router(name="gard-hourly-post-v2")

    def is_owner(user_id):
        return int(user_id) in authorized_owner_ids and db.current_tenant_id() is None

    async def show_home(target):
        await target.edit_text(
            "HOURLY POST\n\n"
            "Automate channel publishing with two independent services.\n\n"
            "• INTERVAL — Repeat a post at a fixed interval, such as 15m or 2h.\n"
            "• SCHEDULE — Publish a post once at a date and time you choose.\n\n"
            "Each service has its own channel list and saved posts.\n"
            "Use that service's ON/OFF control to pause or resume publishing. Saved posts are never deleted when a service is turned OFF.\n"
            "NOTIFY — Choose whether published posts send a Telegram notification or publish silently.",
            reply_markup=kb([
                [btn("Interval", "hp:feature:interval"), btn("Schedule", "hp:feature:schedule")],
                [btn("Notify", "hp:notify")],
                [btn("Back", "owner_back")]
            ])
        )

    async def show_notify(target):
        current = "ON" if await db.get_notify_setting("hourly_post") else "OFF"
        await target.edit_text(
            "NOTIFY\n\n"
            f"Current setting: {current}\n\n"
            "Choose whether Telegram should send a notification when Hourly Post publishes content.\n\n"
            "ON: Notify channel subscribers.\nOFF: Publish silently without a notification.",
            reply_markup=kb([
                [btn("ON", "hp:notify:set:on"), btn("OFF", "hp:notify:set:off")],
                [btn("Back", "hp:home")]
            ])
        )

    async def show_feature(target, feature):
        state = await db.get_hourly_feature_state(feature)
        status = "ON" if state["enabled"] else "OFF"
        notify = "ON" if await db.get_notify_setting("hourly_post") else "OFF"
        await target.edit_text(
            f"{FEATURES[feature]}\n\n"
            "• CHANNEL — Add, view or remove destinations for this service. The other service has its own list.\n\n"
            "• UPLOAD POST — Add content, choose the timing, and configure optional URL buttons.\n\n"
            "• SERVICE ON/OFF — Pause or resume automatic publishing for this service. Saved posts are kept when it is OFF.\n\n"
            f"Current service status: {status}\nNotify: {notify}",
            reply_markup=kb([
                [btn("Channel", f"hp:channels:{feature}")],
                [btn("Upload Post", f"hp:upload:{feature}")],
                [btn(status, f"hp:toggle:{feature}")],
                [btn("Back", "hp:home")]
            ])
        )

    async def show_channels(target, feature):
        channels = await db.get_hourly_feature_channels(feature)
        rows = [
            [btn(ch["channel_name"][:32], f"hp:channel:{feature}:{ch['channel_id']}")]
            for ch in channels
        ]
        rows.append([btn("Add Channel", f"hp:add:{feature}")])
        rows.append([btn("Back", f"hp:feature:{feature}")])
        await target.edit_text(
            f"{FEATURES[feature]} — CHANNELS\n\n"
            "This list belongs only to this service. Changes here do not affect the other service.\n\n"
            "SETUP GUIDE\n\n"
            "1. Add GarD as an administrator in the channel.\n"
            "2. Send the public @username or private numeric Channel ID.\n"
            "3. Select Add Channel to save this destination.",
            reply_markup=kb(rows)
        )

    async def show_channel(target, feature, channel_id):
        channels = await db.get_hourly_feature_channels(feature)
        channel = next((ch for ch in channels if ch["channel_id"] == channel_id), None)
        if not channel:
            return await target.edit_text(
                "Channel not found in this feature.",
                reply_markup=kb([[btn("Back", f"hp:channels:{feature}")]])
            )
        posts = await db.get_hourly_feature_posts(feature, channel_id)
        active = sum(1 for post in posts if post["status"] == "active")
        await target.edit_text(
            f"CHANNEL: {channel['channel_name']}\n"
            f"Feature: {FEATURES[feature]}\n"
            f"Posts: {len(posts)} total · {active} active",
            reply_markup=kb([
                [btn("Posts", f"hp:posts:{feature}:{channel_id}")],
                [btn("Remove Channel", f"hp:remove_confirm:{feature}:{channel_id}")],
                [btn("Back", f"hp:channels:{feature}")]
            ])
        )

    async def show_posts(target, feature, channel_id):
        posts = await db.get_hourly_feature_posts(feature, channel_id)
        rows = []
        for post in posts[:30]:
            post_id = post["post_id"]
            status = post["status"].upper()
            rows.append([btn(f"Post #{post_id} — {status}", f"hp:post_detail:{feature}:{channel_id}:{post_id}")])
        rows.append([btn("Back", f"hp:channel:{feature}:{channel_id}")])
        await target.edit_text(
            f"{FEATURES[feature]} — POSTS\n\n"
            "Select a post to stop or resume it. Sent schedule posts remain in history.",
            reply_markup=kb(rows)
        )

    async def show_post_detail(target, feature, channel_id, post_id):
        posts = await db.get_hourly_feature_posts(feature, channel_id)
        post = next((p for p in posts if p["post_id"] == post_id), None)
        if not post:
            return await target.edit_text(
                "Post not found.",
                reply_markup=kb([[btn("Back", f"hp:posts:{feature}:{channel_id}")]])
            )
        if feature == "interval":
            timing = f"Every {format_interval(post['interval_minutes'])}"
        else:
            value = post.get("scheduled_at")
            timing = value.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST") if value else "Not set"
        text = (
            f"POST #{post_id}\n\n"
            f"Feature: {FEATURES[feature]}\n"
            f"Timing: {timing}\n"
            f"Content items: {len(post.get('message_ids') or [])}\n"
            f"Status: {post['status'].upper()}"
        )
        rows = []
        if post["status"] == "active":
            rows.append([btn("Stop Post", f"hp:post_stop:{feature}:{channel_id}:{post_id}")])
        elif post["status"] == "stopped":
            rows.append([btn("Resume Post", f"hp:post_resume:{feature}:{channel_id}:{post_id}")])
        rows.append([btn("Back", f"hp:posts:{feature}:{channel_id}")])
        await target.edit_text(text, reply_markup=kb(rows))

    @router.callback_query(F.data == "hp:home")
    async def home(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await state.clear()
        await show_home(call.message)
        await call.answer()

    @router.callback_query(F.data == "hp:notify")
    async def notify_menu(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await show_notify(call.message)
        await call.answer()

    @router.callback_query(F.data.startswith("hp:notify:set:"))
    async def notify_set(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        value = call.data.rsplit(":", 1)[1]
        if value not in ("on", "off"):
            return await call.answer("Invalid notification setting.", show_alert=True)
        await db.set_notify_setting("hourly_post", value == "on")
        await show_notify(call.message)
        await call.answer(f"Notify {value.upper()}")

    @router.callback_query(F.data.startswith("hp:feature:"))
    async def feature(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await state.clear()
        feature_name = call.data.rsplit(":", 1)[1]
        if feature_name not in FEATURES:
            return await call.answer("Unknown feature.", show_alert=True)
        await show_feature(call.message, feature_name)
        await call.answer()

    @router.callback_query(F.data.startswith("hp:toggle:"))
    async def toggle_feature(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        feature_name = call.data.rsplit(":", 1)[1]
        if feature_name not in FEATURES:
            return await call.answer("Unknown feature.", show_alert=True)
        current = await db.get_hourly_feature_state(feature_name)
        enabled = not current["enabled"]
        await db.toggle_hourly_feature(feature_name, enabled)
        await show_feature(call.message, feature_name)
        await call.answer("Service ON" if enabled else "Service OFF")

    @router.callback_query(F.data.startswith("hp:channels:"))
    async def channels(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await state.clear()
        feature_name = call.data.rsplit(":", 1)[1]
        if feature_name not in FEATURES:
            return await call.answer("Unknown feature.", show_alert=True)
        await show_channels(call.message, feature_name)
        await call.answer()

    @router.callback_query(F.data.startswith("hp:add:"))
    async def add_channel_start(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        feature_name = call.data.rsplit(":", 1)[1]
        if feature_name not in FEATURES:
            return await call.answer("Unknown feature.", show_alert=True)
        await state.clear()
        await state.update_data(hourly_feature=feature_name)
        await state.set_state(HourlyFlow.add_channel)
        await call.message.edit_text(
            f"ADD CHANNEL TO {FEATURES[feature_name]}\n\n"
            "Send the channel username or numeric Channel ID.\n"
            "The bot must be an administrator with permission to publish messages.\n"
            "Use @channelname for public channels or a numeric ID such as -1001234567890 for private channels.",
            reply_markup=kb([[btn("Back", f"hp:channels:{feature_name}")]])
        )
        await call.answer()

    @router.message(HourlyFlow.add_channel)
    async def add_channel_save(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        raw = (message.text or "").strip()
        if not raw:
            return await message.answer("Send a channel username or numeric ID.")
        data = await state.get_data()
        feature_name = data.get("hourly_feature")
        try:
            channel = await db.current_bot(bot).get_chat(int(raw) if raw.lstrip("-").isdigit() else raw)
            member = await db.current_bot(bot).get_chat_member(channel.id, db.current_bot(bot).id)
            if member.status not in ("administrator", "creator"):
                return await message.answer("Please make the bot an administrator first.")
            created = await db.add_hourly_feature_channel(
                feature_name, channel.id, channel.title or str(channel.id)
            )
        except Exception as exc:
            log.warning("Hourly %s channel validation failed: %s", feature_name, exc)
            return await message.answer("Channel not accessible. Check its ID and bot admin permission.")
        await state.clear()
        await message.answer(
            "Channel added to this feature." if created else "This channel is already added here.",
            reply_markup=kb([[btn("Back to Channels", f"hp:channels:{feature_name}")]])
        )

    @router.callback_query(F.data.startswith("hp:channel:"))
    async def channel(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await state.clear()
        _, _, feature_name, channel_raw = call.data.split(":")
        await show_channel(call.message, feature_name, int(channel_raw))
        await call.answer()

    @router.callback_query(F.data.startswith("hp:remove_confirm:"))
    async def remove_channel_confirm(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        _, _, feature_name, channel_raw = call.data.split(":")
        channel_id = int(channel_raw)
        await call.message.edit_text(
            "REMOVE CHANNEL?\n\n"
            "Confirming will remove this channel from this feature and delete its saved posts. "
            "The other feature's channel configuration will not be changed.",
            reply_markup=kb([
                [btn("Confirm Remove", f"hp:remove_yes:{feature_name}:{channel_id}"),
                 btn("Cancel", f"hp:channel:{feature_name}:{channel_id}")]
            ])
        )
        await call.answer()

    @router.callback_query(F.data.startswith("hp:remove_yes:"))
    async def remove_channel_yes(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        _, _, feature_name, channel_raw = call.data.split(":")
        await db.remove_hourly_feature_channel(feature_name, int(channel_raw))
        await show_channels(call.message, feature_name)
        await call.answer("Channel removed.")

    @router.callback_query(F.data.startswith("hp:upload:"))
    async def upload_start(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await state.clear()
        feature_name = call.data.rsplit(":", 1)[1]
        channels_list = await db.get_hourly_feature_channels(feature_name)
        rows = [[btn(ch["channel_name"][:32], f"hp:upload_channel:{feature_name}:{ch['channel_id']}")]
                for ch in channels_list]
        rows.append([btn("Back", f"hp:feature:{feature_name}")])
        if not channels_list:
            await call.message.edit_text(
                "Add a channel in this feature first.",
                reply_markup=kb([[btn("Channel", f"hp:channels:{feature_name}")],
                                 [btn("Back", f"hp:feature:{feature_name}")]])
            )
        else:
            await call.message.edit_text(
                f"UPLOAD POST — {FEATURES[feature_name]}\n\nChoose the destination channel for this post. Only channels added to this service are shown here.",
                reply_markup=kb(rows)
            )
        await call.answer()

    async def start_collect(call, state, feature_name, channel_id):
        status = await call.message.edit_text(
            f"UPLOAD POST — {FEATURES[feature_name]}\n\n"
            "Send the content for this post. Text, photos, videos, GIFs, documents and other Telegram messages are accepted.\n"
            "You can send up to 20 messages (including an album), then send DONE.\n\n"
            "After DONE, set the repeat interval or one-time schedule, then add optional URL buttons.\n"
            "This upload becomes one independently controlled post. It will publish only while this service is ON.",
            reply_markup=kb([[btn("Cancel", f"hp:feature:{feature_name}")]])
        )
        await state.clear()
        await state.update_data(
            hourly_feature=feature_name,
            hourly_channel_id=channel_id,
            hourly_ids=[],
            hourly_source=status.chat.id,
            status_message_id=status.message_id
        )
        await state.set_state(HourlyFlow.collect_post)

    @router.callback_query(F.data.startswith("hp:upload_channel:"))
    async def upload_channel(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        _, _, _, feature_name, channel_raw = call.data.split(":")
        await start_collect(call, state, feature_name, int(channel_raw))
        await call.answer()

    @router.message(HourlyFlow.collect_post)
    async def collect_post(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        data = await state.get_data()
        raw = (message.text or "").strip()
        if raw.upper() == "DONE":
            ids = data.get("hourly_ids", [])
            if not ids:
                return await message.answer("No content received yet. Send the post content first.")
            feature_name = data["hourly_feature"]
            next_state = HourlyFlow.interval_value if feature_name == "interval" else HourlyFlow.schedule_value
            prompt = (
                "INTERVAL SETUP\n\n"
                "Choose how often this post should repeat.\n\n"
                "Accepted formats:\n"
                "• 1m to 60m — minutes\n"
                "• 1h to 24h — hours\n\n"
                "Examples: 5m, 30m, 1h, 6h.\n"
                "Enter one value only. The post stays saved until you stop or remove it."
                if feature_name == "interval" else
                "SCHEDULE SETUP\n\n"
                "Choose the one-time publication date and time in India Standard Time (IST).\n\n"
                "Format: YYYY-MM-DD HH:MM\n"
                "Example: 2026-11-10 18:30\n\n"
                "Use a 24-hour clock. The selected time must be in the future."
            )
            await state.set_state(next_state)
            try:
                await db.current_bot(bot).edit_message_text(
                    f"CONTENT RECEIVED\n\n{len(ids)} message(s).\n\n{prompt}",
                    chat_id=data["hourly_source"],
                    message_id=data["status_message_id"],
                    reply_markup=kb([[btn("Cancel", f"hp:feature:{feature_name}")]])
                )
            except TelegramBadRequest:
                await message.answer(prompt)
            return
        if message.content_type == "service":
            return
        ids = data.get("hourly_ids", [])
        if len(ids) >= 20:
            return await message.answer("Maximum 20 messages per uploaded post.")
        ids.append(message.message_id)
        await state.update_data(hourly_ids=ids)
        try:
            await db.current_bot(bot).edit_message_text(
                f"CONTENT RECEIVED\n\n{len(ids)}/20 messages added.\nSend more content or DONE.",
                chat_id=data["hourly_source"],
                message_id=data["status_message_id"]
            )
        except TelegramBadRequest:
            pass

    async def ask_links(message, state, data):
        await state.set_state(HourlyFlow.link_buttons)
        feature_name = data["hourly_feature"]
        prompt = (
            "OPTIONAL URL BUTTONS\nAdd one button per line using this exact format:\n"
            "Button text | https://example.com\n\n"
            "You can add up to 8 HTTPS buttons. Send SKIP or press Skip links if no buttons are needed."
        )
        await db.current_bot(bot).edit_message_text(
            prompt,
            chat_id=data["hourly_source"],
            message_id=data["status_message_id"],
            reply_markup=kb([[btn("Skip links", f"hp:links_skip:{feature_name}")]])
        )

    @router.message(HourlyFlow.interval_value)
    async def interval_value(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        try:
            minutes = parse_interval(message.text or "")
        except (ValueError, TypeError):
            return await message.answer("Invalid interval. Use 1m–60m or 1h–24h. Example: 15m or 2h.")
        await state.update_data(hourly_interval_minutes=minutes)
        data = await state.get_data()
        await ask_links(message, state, data)

    @router.message(HourlyFlow.schedule_value)
    async def schedule_value(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        raw = (message.text or "").strip()
        try:
            scheduled_at = datetime.strptime(raw, "%Y-%m-%d %H:%M").replace(tzinfo=IST)
            if scheduled_at <= datetime.now(IST):
                raise ValueError
        except ValueError:
            return await message.answer("Invalid date/time or it is in the past. Use YYYY-MM-DD HH:MM in IST.")
        await state.update_data(hourly_scheduled_at=scheduled_at.isoformat())
        data = await state.get_data()
        await ask_links(message, state, data)

    async def save_post(message, state, data, links):
        feature_name = data["hourly_feature"]
        interval_minutes = data.get("hourly_interval_minutes") if feature_name == "interval" else None
        scheduled_at = datetime.fromisoformat(data["hourly_scheduled_at"]) if feature_name == "schedule" else None
        await state.update_data(hourly_links=links)
        await state.set_state(HourlyFlow.confirm_save)
        timing = f"Every {format_interval(interval_minutes)}" if interval_minutes else scheduled_at.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")
        notify = "ON" if await db.get_notify_setting("hourly_post") else "OFF"
        await db.current_bot(bot).edit_message_text(
            "REVIEW POST BEFORE SAVING\n\n"
            f"Feature: {FEATURES[feature_name]}\n"
            f"Destination: {data['hourly_channel_id']}\n"
            f"Content items: {len(data['hourly_ids'])}\n"
            f"Timing: {timing}\nNotify: {notify}\n\n"
            "Confirm Save to add this post. It will publish only when the service is ON and the due time arrives.",
            chat_id=data["hourly_source"],
            message_id=data["status_message_id"],
            reply_markup=kb([[btn("Confirm Save", "hp:save_confirm"), btn("Cancel", "hp:save_cancel")]])
        )

    @router.callback_query(F.data == "hp:save_confirm")
    async def save_confirm(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        if await state.get_state() != HourlyFlow.confirm_save.state:
            return await call.answer("This confirmation has expired. Start the upload again.", show_alert=True)
        data = await state.get_data()
        feature_name = data.get("hourly_feature")
        if feature_name not in FEATURES or not data.get("hourly_ids"):
            await state.clear()
            return await call.answer("Upload data is incomplete. Start again.", show_alert=True)
        interval_minutes = data.get("hourly_interval_minutes") if feature_name == "interval" else None
        scheduled_at = datetime.fromisoformat(data["hourly_scheduled_at"]) if feature_name == "schedule" else None
        post_id = await db.create_hourly_post(
            feature_name, data["hourly_channel_id"], data["hourly_source"],
            data["hourly_ids"], data.get("hourly_links") or [],
            interval_minutes=interval_minutes, scheduled_at=scheduled_at
        )
        await state.clear()
        timing = f"Every {format_interval(interval_minutes)}" if interval_minutes else scheduled_at.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")
        await call.message.edit_text(
            f"POST SAVED\n\nPost ID: #{post_id}\nFeature: {FEATURES[feature_name]}\n"
            f"Content items: {len(data['hourly_ids'])}\nTiming: {timing}\n\n"
            "The post is saved. It will publish when the service is ON and the due time arrives.",
            reply_markup=kb([[btn("Back to Feature", f"hp:feature:{feature_name}")]])
        )
        await call.answer("Review your post and confirm to save.")

    @router.callback_query(F.data == "hp:save_cancel")
    async def save_cancel(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        data = await state.get_data()
        feature_name = data.get("hourly_feature")
        await state.clear()
        if feature_name in FEATURES:
            await show_feature(call.message, feature_name)
        else:
            await show_home(call.message)
        await call.answer("Upload cancelled.")

    @router.callback_query(F.data.startswith("hp:links_skip:"))
    async def links_skip(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        data = await state.get_data()
        if not data.get("hourly_ids"):
            return await call.answer("Upload session expired. Start again.", show_alert=True)
        await save_post(call.message, state, data, [])
        await call.answer("Post saved.")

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
        await save_post(message, state, data, links)


    @router.callback_query(F.data.startswith("hp:posts:"))
    async def posts(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await state.clear()
        _, _, feature_name, channel_raw = call.data.split(":")
        await show_posts(call.message, feature_name, int(channel_raw))
        await call.answer()

    @router.callback_query(F.data.startswith("hp:post_detail:"))
    async def post_detail(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        _, _, feature_name, channel_raw, post_raw = call.data.split(":")
        await show_post_detail(call.message, feature_name, int(channel_raw), int(post_raw))
        await call.answer()

    async def change_post_status(call, status):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        _, _, feature_name, channel_raw, post_raw = call.data.split(":")
        changed = await db.set_hourly_post_status(int(post_raw), status)
        if not changed:
            return await call.answer("This post can no longer be changed.", show_alert=True)
        await show_post_detail(call.message, feature_name, int(channel_raw), int(post_raw))
        await call.answer("Post stopped." if status == "stopped" else "Post resumed.")

    @router.callback_query(F.data.startswith("hp:post_stop:"))
    async def post_stop(call: CallbackQuery):
        await change_post_status(call, "stopped")

    @router.callback_query(F.data.startswith("hp:post_resume:"))
    async def post_resume(call: CallbackQuery):
        await change_post_status(call, "active")

    return router


async def hourly_post_worker(bot: Bot):
    """Process scheduled and interval posts for the personal Main Owner only."""
    while True:
        try:
            main_owner_id = db.current_data_owner_id()
            if main_owner_id is None:
                await asyncio.sleep(1)
                continue

            async with db.tenant_context(None, main_owner_id, bot):
                due_posts = await db.claim_due_hourly_posts()
                notify = await db.get_notify_setting("hourly_post")

                for post in due_posts:
                    post_id = post["post_id"]
                    try:
                        links = post.get("link_buttons") or []
                        markup = None
                        if links:
                            rows = [
                                [InlineKeyboardButton(text=x["text"], url=x["url"])]
                                for x in links
                            ]
                            markup = InlineKeyboardMarkup(inline_keyboard=rows)

                        message_ids = post.get("message_ids") or []
                        if not message_ids:
                            await db.finish_hourly_post(post_id, None)
                            continue

                        cycle_key = post.get("delivery_cycle") or post["next_run"]
                        delivered_indexes = await db.get_hourly_delivered_indexes(post_id, cycle_key)
                        for index, message_id in enumerate(message_ids):
                            if index in delivered_indexes:
                                continue
                            await db.current_bot(bot).copy_message(
                                int(post["channel_id"]),
                                int(post["source_chat"]),
                                int(message_id),
                                reply_markup=markup if index == len(message_ids) - 1 else None,
                                disable_notification=not notify,
                            )
                            await db.mark_hourly_message_delivered(post_id, cycle_key, index)

                        if post["feature"] == "interval":
                            next_run = datetime.now(IST) + timedelta(
                                minutes=int(post["interval_minutes"])
                            )
                            await db.finish_hourly_post(post_id, next_run, complete=True)
                        else:
                            await db.finish_hourly_post(post_id, None)
                    except Exception:
                        log.exception(
                            "Hourly Post delivery failed for owner %s, post %s",
                            main_owner_id, post_id
                        )
                        await db.finish_hourly_post(
                            post_id, datetime.now(IST) + timedelta(minutes=1)
                        )
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Hourly Post worker error")
        await asyncio.sleep(1)
