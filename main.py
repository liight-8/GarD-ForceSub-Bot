
import asyncio
import logging
import os

from contextlib import suppress
from dotenv import load_dotenv
from aiohttp import web

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import (
    Message, CallbackQuery, ChatJoinRequest,
    InlineKeyboardMarkup, InlineKeyboardButton
)
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.exceptions import TelegramForbiddenError, TelegramBadRequest

import database as db

from keyboards import (
    owner_main_keyboard,
    back_keyboard,
    force_sub_keyboard,
    main_channel_keyboard,
    broadcast_keyboard,
    instructions_keyboard,
    channel_select_keyboard,
    broadcast_confirm_keyboard,
    user_join_keyboard,
    main_join_keyboard
)

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID_RAW = os.getenv("OWNER_ID", "").strip()

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is missing in Render Environment Variables")

if not OWNER_ID_RAW.isdigit():
    raise RuntimeError("OWNER_ID must be a numeric Telegram user ID")

OWNER_ID = int(OWNER_ID_RAW)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

log = logging.getLogger("gard")

bot = Bot(BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# Prevent overlapping decline operations. One request is processed at a time.
decline_lock = asyncio.Lock()


class Flow(StatesGroup):
    channel_id = State()
    force_link = State()
    main_link = State()
    decline_request = State()
    instructions = State()
    broadcast_content = State()
    broadcast_links = State()
    broadcast_confirm = State()


def is_owner(user_id):
    return user_id == OWNER_ID


async def safe_edit(chat_id, message_id, text, markup=None):
    try:
        await bot.edit_message_text(
            text=text,
            chat_id=chat_id,
            message_id=message_id,
            reply_markup=markup,
            disable_web_page_preview=True
        )
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e).lower():
            log.warning("Message edit failed: %s", e)
    except Exception:
        log.exception("Could not edit user progress post")


def member_is_present(member):
    if member.status in ("member", "administrator", "creator"):
        return True
    return member.status == "restricted" and bool(getattr(member, "is_member", False))


async def render_user_post(user_id):
    channels = await db.get_force_channels()
    main_link = await db.get_main_channel_link()
    main_channel_id = await db.get_main_channel_id()
    target = await db.get_user_message(user_id)

    if not target:
        return

    chat_id, message_id = target
    received = set(await db.get_user_requests(user_id))
    pending = []

    # Re-check actual membership on every /start. A recorded join request
    # counts only when the user is not already a member.
    for channel in channels:
        channel_id = channel["channel_id"]
        try:
            member = await bot.get_chat_member(channel_id, user_id)
            if member_is_present(member):
                if channel_id in received:
                    await db.delete_user_request(user_id, channel_id)
                continue
        except Exception as exc:
            # If Telegram cannot verify membership, do not unlock access.
            log.warning("Membership check failed for user %s in %s: %s", user_id, channel_id, exc)

        if channel_id not in received:
            pending.append(channel)

    if pending:
        instructions = await db.get_instructions()
        lines = [f"Pending... JOIN - {ch['position']}" for ch in pending]
        text = (instructions + "\n\n" if instructions else "") + "\n".join(lines)
        markup = user_join_keyboard(pending)

    elif channels and main_link and main_channel_id:
        invite = await db.get_user_main_invite(user_id, main_channel_id)
        if not invite:
            try:
                created = await bot.create_chat_invite_link(
                    chat_id=main_channel_id,
                    member_limit=1,
                    name=f"GarD-{user_id}"
                )
                invite = created.invite_link
                await db.save_user_main_invite(user_id, main_channel_id, invite)
            except Exception as exc:
                log.exception("Could not create Main Channel invite for user %s", user_id)
                text = "All join requests received. Main channel link is temporarily unavailable. Please try /start again."
                markup = None
            else:
                text = "All join requests received. You can now join the main channel."
                markup = main_join_keyboard(invite)
        else:
            text = "All join requests received. You can now join the main channel."
            markup = main_join_keyboard(invite)

    elif not channels:
        text = "The bot is not configured yet. Please try again later."
        markup = None
    else:
        text = "All join requests received. Main channel is not configured yet."
        markup = None

    await safe_edit(chat_id, message_id, text, markup)


@dp.message(CommandStart())
async def start_handler(message: Message, state: FSMContext):
    await state.clear()

    user = message.from_user

    await db.save_user(
        user.id,
        user.username,
        user.first_name
    )

    if is_owner(user.id):
        await message.answer(
            "OWNER PANEL",
            reply_markup=owner_main_keyboard()
        )
        return

    post = await message.answer("Loading...")

    await db.save_user_message(
        user.id,
        post.chat.id,
        post.message_id
    )

    await render_user_post(user.id)


@dp.chat_join_request()
async def join_request_handler(request: ChatJoinRequest):
    user = request.from_user
    channel_id = request.chat.id

    channels = await db.get_force_channels()

    configured = next(
        (
            ch for ch in channels
            if ch["channel_id"] == channel_id
        ),
        None
    )

    if not configured:
        return

    await db.save_user(
        user.id,
        user.username,
        user.first_name
    )

    await db.save_user_request(
        user.id,
        channel_id
    )

    await render_user_post(user.id)


# OWNER MAIN MENU

@dp.callback_query(F.data.startswith("owner_"))
async def owner_menu(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        await callback.answer("Access denied.", show_alert=True)
        return

    key = callback.data

    await state.clear()

    if key == "owner_back":
        text = "OWNER PANEL"
        markup = owner_main_keyboard()

    elif key == "owner_force":
        text = "FORCE SUBSCRIBE MANAGEMENT"
        markup = force_sub_keyboard()

    elif key == "owner_main_channel":
        text = "MAIN CHANNEL"
        markup = main_channel_keyboard()

    elif key == "owner_decline":
        await state.set_state(Flow.decline_request)
        text = "DECLINE JOIN REQUEST\n\nSend one request in this format:\nUSER_ID | CHANNEL_ID\n\nOnly one user request can be declined at a time."
        markup = back_keyboard()

    elif key == "owner_broadcast":
        text = "BROADCAST"
        markup = broadcast_keyboard()

    elif key == "owner_instructions":
        text = "EDIT INSTRUCTIONS"
        markup = instructions_keyboard()

    elif key == "owner_stats":
        stats = await db.get_user_stats()
        broadcasts = await db.get_broadcast_stats()

        text = (
            f"USER STATISTICS\n\n"
            f"Total Users: {stats['total']}\n"
            f"Active Users: {stats['active']}\n"
            f"Blocked Users: {stats['blocked']}\n"
            f"New Users (24h): {stats['new_24h']}\n\n"
            f"Broadcasts: {broadcasts['count']}\n"
            f"Delivered: {broadcasts['success']}\n"
            f"Failed: {broadcasts['failed']}"
        )

        markup = back_keyboard()

    else:
        await callback.answer()
        return

    await callback.message.edit_text(
        text,
        reply_markup=markup
    )

    await callback.answer()


@dp.message(Flow.decline_request)
async def decline_request_handler(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return

    raw = (message.text or "").strip()
    if "|" not in raw:
        return await message.answer("Use this format: USER_ID | CHANNEL_ID")

    try:
        user_raw, channel_raw = [part.strip() for part in raw.split("|", 1)]
        user_id = int(user_raw)
        channel_id = int(channel_raw)
    except (ValueError, TypeError):
        return await message.answer("Both USER_ID and CHANNEL_ID must be numbers.")

    channels = await db.get_force_channels()
    if not any(ch["channel_id"] == channel_id for ch in channels):
        return await message.answer("This channel is not currently configured as a Force Subscribe channel.")

    if not await db.has_user_request(user_id, channel_id):
        return await message.answer("No saved pending request found for this user and channel.")

    if decline_lock.locked():
        return await message.answer("Another decline operation is already running. Please wait.")

    async with decline_lock:
        try:
            await bot.decline_chat_join_request(chat_id=channel_id, user_id=user_id)
        except TelegramBadRequest as exc:
            log.warning("Decline failed for user %s in channel %s: %s", user_id, channel_id, exc)
            return await message.answer(
                "Telegram could not decline this request. It may already be approved, declined, or no longer pending. The saved record was kept."
            )
        except Exception:
            log.exception("Decline request failed")
            return await message.answer("Decline failed. The saved record was kept.")

        # Delete the stored request only after Telegram confirms the decline.
        await db.delete_user_request(user_id, channel_id)

    await render_user_post(user_id)
    await state.clear()
    await message.answer(
        f"Join request declined successfully.\nUser ID: {user_id}\nChannel ID: {channel_id}\n\nYou can now process the next user.",
        reply_markup=owner_main_keyboard()
    )


# FORCE SUBSCRIBE

@dp.callback_query(F.data == "force_add")
async def force_add(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    if len(await db.get_force_channels()) >= 4:
        return await callback.answer(
            "Maximum 4 channels allowed.",
            show_alert=True
        )

    await state.clear()
    await state.set_state(Flow.channel_id)

    await callback.message.edit_text(
        "Send the private channel ID (example: -1001234567890).\n\n"
        "Bot must be administrator with Invite Users permission.",
        reply_markup=back_keyboard()
    )

    await callback.answer()


@dp.message(Flow.channel_id)
async def get_channel_id(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return

    try:
        channel_id = int((message.text or "").strip())

        chat = await bot.get_chat(channel_id)

        member = await bot.get_chat_member(
            channel_id,
            bot.id
        )

    except Exception:
        return await message.answer(
            "Channel not accessible. Check the ID and add the bot as administrator."
        )

    if member.status not in ("administrator", "creator"):
        return await message.answer(
            "Bot needs administrator status."
        )

    if member.status == "administrator" and not member.can_invite_users:
        return await message.answer(
            "Bot needs Invite Users permission."
        )

    await state.update_data(
        channel_id=channel_id,
        channel_name=chat.title,
        editing=False
    )

    await state.set_state(Flow.force_link)

    await message.answer(
        "Send the private Join Request invite link for this channel."
    )


@dp.callback_query(F.data == "force_edit")
async def force_edit(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    channels = await db.get_force_channels()

    if not channels:
        return await callback.answer(
            "No channels configured.",
            show_alert=True
        )

    await callback.message.edit_text(
        "Select channel to edit:",
        reply_markup=channel_select_keyboard(channels, "edit_select")
    )

    await callback.answer()


@dp.callback_query(F.data.startswith("edit_select:"))
async def edit_select(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    try:
        channel_id = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        return await callback.answer("Invalid channel", show_alert=True)

    channel = next(
        (
            ch for ch in await db.get_force_channels()
            if ch["channel_id"] == channel_id
        ),
        None
    )

    if not channel:
        return await callback.answer("Channel not found", show_alert=True)

    await state.clear()

    await state.update_data(
        channel_id=channel_id,
        channel_name=channel["channel_name"],
        editing=True
    )

    await state.set_state(Flow.force_link)

    await callback.message.edit_text(
        "Send the new private Join Request invite link.",
        reply_markup=back_keyboard()
    )

    await callback.answer()


@dp.message(Flow.force_link)
async def get_force_link(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return

    link = (message.text or "").strip()

    if not (
        link.startswith("https://t.me/+")
        or link.startswith("https://t.me/joinchat/")
    ):
        return await message.answer(
            "Send a valid private Telegram invite link."
        )

    data = await state.get_data()

    if data.get("editing"):
        success = await db.update_force_channel(
            data["channel_id"],
            data["channel_name"],
            link
        )

        result = (
            "Channel updated successfully."
            if success else "Channel not found."
        )

    else:
        success, result = await db.add_force_channel(
            data["channel_id"],
            data["channel_name"],
            link
        )

    await state.clear()

    await message.answer(
        result,
        reply_markup=force_sub_keyboard()
    )


@dp.callback_query(F.data == "force_view")
async def force_view(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    channels = await db.get_force_channels()

    text = (
        "CONFIGURED FORCE CHANNELS\n\n"
        if channels else
        "No Force Subscribe channels configured."
    )

    for channel in channels:
        text += (
            f"JOIN - {channel['position']}: "
            f"{channel['channel_name']} "
            f"({channel['channel_id']})\n"
        )

    await callback.message.edit_text(
        text,
        reply_markup=force_sub_keyboard()
    )

    await callback.answer()


@dp.callback_query(F.data == "force_remove")
async def force_remove_menu(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    channels = await db.get_force_channels()

    if not channels:
        return await callback.answer(
            "No channels configured.",
            show_alert=True
        )

    await callback.message.edit_text(
        "Select channel to remove:",
        reply_markup=channel_select_keyboard(channels, "remove_select")
    )

    await callback.answer()


@dp.callback_query(F.data.startswith("remove_select:"))
async def remove_select(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    try:
        channel_id = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        return await callback.answer("Invalid channel", show_alert=True)

    await db.remove_force_channel(channel_id)

    await callback.message.edit_text(
        "Channel removed.",
        reply_markup=force_sub_keyboard()
    )

    await callback.answer()


# MAIN CHANNEL

async def revoke_saved_main_invites():
    saved = await db.get_all_main_invites()
    for item in saved:
        try:
            await bot.revoke_chat_invite_link(
                chat_id=item["channel_id"],
                invite_link=item["invite_link"]
            )
        except Exception as exc:
            log.warning("Could not revoke old Main Channel invite for user %s: %s", item["user_id"], exc)


@dp.callback_query(F.data == "main_channel_set")
async def main_set(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    await state.clear()
    await state.set_state(Flow.main_link)

    await callback.message.edit_text(
        "Send Main Channel details in this format:\nCHANNEL_ID | INVITE_LINK\n\nExample:\n-1001234567890 | https://t.me/+xxxxxxxx",
        reply_markup=back_keyboard()
    )

    await callback.answer()


@dp.message(Flow.main_link)
async def main_link(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return

    raw = (message.text or "").strip()
    if "|" not in raw:
        return await message.answer("Use this format: CHANNEL_ID | INVITE_LINK")

    try:
        channel_raw, link = [part.strip() for part in raw.split("|", 1)]
        channel_id = int(channel_raw)
    except (ValueError, TypeError):
        return await message.answer("Channel ID must be a number. Use: CHANNEL_ID | INVITE_LINK")

    if not link.startswith("https://t.me/"):
        return await message.answer("Send a valid https://t.me/ invite link.")

    try:
        chat = await bot.get_chat(channel_id)
        member = await bot.get_chat_member(channel_id, bot.id)
    except Exception:
        return await message.answer("Main Channel is not accessible. Check its ID and add the bot as administrator.")

    if member.status not in ("administrator", "creator"):
        return await message.answer("Bot must be an administrator in the Main Channel.")
    if member.status == "administrator" and not member.can_invite_users:
        return await message.answer("Bot needs Invite Users permission in the Main Channel.")

    await revoke_saved_main_invites()
    await db.save_main_channel_config(channel_id, link)
    await state.clear()
    await message.answer(
        f"Main Channel saved successfully.\nChannel: {chat.title}\nID: {channel_id}\n\nUnique one-use invite links will be generated for users.",
        reply_markup=main_channel_keyboard()
    )


@dp.callback_query(F.data == "main_channel_view")
async def main_view(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    link = await db.get_main_channel_link()
    channel_id = await db.get_main_channel_id()

    text = (
        f"Main channel is configured.\nChannel ID: {channel_id}"
        if link and channel_id else
        "Main channel is not configured."
    )

    await callback.message.edit_text(
        text,
        reply_markup=main_channel_keyboard()
    )

    await callback.answer()


@dp.callback_query(F.data == "main_channel_remove")
async def main_remove(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    await revoke_saved_main_invites()
    await db.remove_main_channel_link()

    await callback.message.edit_text(
        "Main channel link removed.",
        reply_markup=main_channel_keyboard()
    )

    await callback.answer()


@dp.chat_member()
async def chat_member_handler(update):
    user_id = update.new_chat_member.user.id
    channel_id = update.chat.id
    new_member = update.new_chat_member

    if not member_is_present(new_member):
        return

    main_channel_id = await db.get_main_channel_id()
    if main_channel_id and channel_id == main_channel_id:
        target = await db.get_user_message(user_id)
        thank_you = "Thanks for visiting!\n\nStay tuned for more updates.\n/start"
        if target:
            await safe_edit(target[0], target[1], thank_you, None)
        else:
            with suppress(Exception):
                await bot.send_message(user_id, thank_you)
        await db.delete_user_main_invite(user_id)
        return

    force_ids = {ch["channel_id"] for ch in await db.get_force_channels()}
    if channel_id in force_ids:
        await db.delete_user_request(user_id, channel_id)
        await render_user_post(user_id)


# INSTRUCTIONS

@dp.callback_query(F.data == "instructions_edit")
async def instructions_edit(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    await state.clear()
    await state.set_state(Flow.instructions)

    await callback.message.edit_text(
        "Send the complete instructions text.\n"
        "English and Hindi can be in the same message.",
        reply_markup=back_keyboard()
    )

    await callback.answer()


@dp.message(Flow.instructions)
async def instructions_save(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return

    if not message.text:
        return await message.answer(
            "Please send instructions as text."
        )

    await db.save_instructions(message.text)

    await state.clear()

    await message.answer(
        "Instructions saved.",
        reply_markup=instructions_keyboard()
    )


@dp.callback_query(F.data == "instructions_view")
async def instructions_view(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    value = await db.get_instructions()

    await callback.message.edit_text(
        value or "No instructions saved yet.",
        reply_markup=instructions_keyboard()
    )

    await callback.answer()


# BROADCAST

@dp.callback_query(F.data == "broadcast_start")
async def broadcast_start(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    await state.clear()
    await state.set_state(Flow.broadcast_content)

    await callback.message.edit_text(
        "Send the broadcast message now.\n"
        "You can send text or a photo with caption.\n"
        "This message will be copied to users.",
        reply_markup=back_keyboard()
    )

    await callback.answer()


@dp.message(Flow.broadcast_content)
async def broadcast_content(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return

    await state.update_data(
        source_chat=message.chat.id,
        source_message=message.message_id
    )

    await state.set_state(Flow.broadcast_links)

    await message.answer(
        "Optional: send URL buttons, one per line in this format:\n\n"
        "Button text | https://example.com\n\n"
        "Send SKIP if you do not need buttons."
    )


@dp.message(Flow.broadcast_links)
async def broadcast_links(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return

    raw = (message.text or "").strip()
    links = []

    if raw.upper() != "SKIP":
        for line in raw.splitlines():
            if "|" not in line:
                return await message.answer(
                    "Invalid format. Use: Button text | https://example.com"
                )

            label, url = [
                part.strip()
                for part in line.split("|", 1)
            ]

            if not label or not url.startswith("https://"):
                return await message.answer(
                    "Each line needs button text and a valid HTTPS URL."
                )

            links.append((label[:60], url))

        if len(links) > 8:
            return await message.answer(
                "Maximum 8 URL buttons."
            )

    data = await state.get_data()

    await state.update_data(links=links)
    await state.set_state(Flow.broadcast_confirm)

    await bot.copy_message(
        message.chat.id,
        data["source_chat"],
        data["source_message"]
    )

    await message.answer(
        "Broadcast preview above. Confirm to send to all active users.",
        reply_markup=broadcast_confirm_keyboard()
    )


@dp.callback_query(F.data == "broadcast_cancel")
async def broadcast_cancel(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    await state.clear()

    await callback.message.edit_text(
        "Broadcast cancelled.",
        reply_markup=broadcast_keyboard()
    )

    await callback.answer()


@dp.callback_query(F.data == "broadcast_confirm")
async def broadcast_confirm(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    data = await state.get_data()

    if not data.get("source_message"):
        return await callback.answer(
            "Broadcast draft expired. Start again.",
            show_alert=True
        )

    user_ids = await db.get_all_user_ids()

    success = 0
    failed = 0

    links = data.get("links", [])
    markup = None

    if links:
        rows = []

        for i in range(0, len(links), 2):
            rows.append([
                InlineKeyboardButton(text=label, url=url)
                for label, url in links[i:i + 2]
            ])

        markup = InlineKeyboardMarkup(inline_keyboard=rows)

    await callback.message.edit_text(
        "Broadcast is being sent..."
    )

    for user_id in user_ids:
        try:
            await bot.copy_message(
                user_id,
                data["source_chat"],
                data["source_message"],
                reply_markup=markup
            )

            success += 1
            await asyncio.sleep(0.05)

        except TelegramForbiddenError:
            failed += 1
            await db.mark_user_blocked(user_id)

        except Exception:
            failed += 1
            log.exception(
                "Broadcast failed for user %s",
                user_id
            )

    await db.record_broadcast(
        len(user_ids),
        success,
        failed
    )

    await state.clear()

    await callback.message.edit_text(
        f"Broadcast completed.\n\n"
        f"Total: {len(user_ids)}\n"
        f"Delivered: {success}\n"
        f"Failed: {failed}",
        reply_markup=broadcast_keyboard()
    )

    await callback.answer()


# HTTP HEALTH CHECK FOR RENDER

async def health(request):
    return web.json_response({
        "status": "ok",
        "bot": "GarD"
    })


async def run_http():
    app = web.Application()

    app.router.add_get("/", health)
    app.router.add_get("/health", health)

    runner = web.AppRunner(app)

    await runner.setup()

    site = web.TCPSite(
        runner,
        "0.0.0.0",
        int(os.getenv("PORT", "10000"))
    )

    await site.start()

    return runner


async def main():
    await db.init_db()

    runner = await run_http()

    try:
        log.info("GarD bot starting")

        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types()
        )

    finally:
        await runner.cleanup()
        await db.close_db()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
