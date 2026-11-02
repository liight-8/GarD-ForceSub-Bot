
import asyncio
import logging
import os

from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage

from database import (
    init_db,
    save_user,
    get_total_users,
    add_force_channel,
    get_force_channels,
    remove_force_channel,
    update_force_channel
)

from keyboards import (
    owner_main_keyboard,
    back_keyboard,
    force_sub_keyboard,
    channel_select_keyboard
)


# ==================================
# CONFIGURATION
# ==================================

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
OWNER_ID = os.getenv("OWNER_ID")

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is missing!")

if not OWNER_ID or not OWNER_ID.isdigit():
    raise RuntimeError("Valid OWNER_ID is missing!")

OWNER_ID = int(OWNER_ID)


# ==================================
# LOGGING
# ==================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)


# ==================================
# BOT INITIALIZATION
# ==================================

bot = Bot(token=BOT_TOKEN)

dp = Dispatcher(storage=MemoryStorage())


# ==================================
# FSM STATES
# ==================================

class AddChannelState(StatesGroup):
    waiting_channel_id = State()
    waiting_invite_link = State()


# ==================================
# OWNER SECURITY
# ==================================

def is_owner(user_id: int) -> bool:
    return user_id == OWNER_ID


# ==================================
# START COMMAND
# ==================================

@dp.message(CommandStart())
async def start_handler(message: Message, state: FSMContext):

    await state.clear()

    user = message.from_user

    await save_user(
        user_id=user.id,
        username=user.username,
        first_name=user.first_name
    )

    if is_owner(user.id):

        await message.answer(
            "OWNER PANEL",
            reply_markup=owner_main_keyboard()
        )

    else:

        await message.answer(
            "GarD Bot is online.\n\nWelcome!"
        )


# ==================================
# OWNER MAIN MENU
# ==================================

@dp.callback_query(F.data.startswith("owner_"))
async def owner_menu_handler(
    callback: CallbackQuery,
    state: FSMContext
):

    if not is_owner(callback.from_user.id):
        await callback.answer(
            "Access denied.",
            show_alert=True
        )
        return

    if callback.data == "owner_back":

        await state.clear()

        await callback.message.edit_text(
            "OWNER PANEL",
            reply_markup=owner_main_keyboard()
        )

        await callback.answer()
        return

    if callback.data == "owner_force":

        await state.clear()

        await callback.message.edit_text(
            "FORCE SUBSCRIBE MANAGEMENT",
            reply_markup=force_sub_keyboard()
        )

        await callback.answer()
        return

    sections = {
        "owner_main_channel": "MAIN CHANNEL",
        "owner_broadcast": "BROADCAST",
        "owner_instructions": "EDIT INSTRUCTIONS"
    }

    if callback.data == "owner_stats":

        total = await get_total_users()

        text = (
            "USER STATISTICS\n\n"
            f"Total Users: {total}"
        )

    elif callback.data in sections:

        text = (
            f"{sections[callback.data]}\n\n"
            "Configuration will be added in the next development step."
        )

    else:
        await callback.answer()
        return

    await callback.message.edit_text(
        text,
        reply_markup=back_keyboard()
    )

    await callback.answer()


# ==================================
# FORCE SUBSCRIBE - ADD CHANNEL
# ==================================

@dp.callback_query(F.data == "force_add")
async def force_add_handler(
    callback: CallbackQuery,
    state: FSMContext
):

    if not is_owner(callback.from_user.id):
        await callback.answer("Access denied.", show_alert=True)
        return

    channels = await get_force_channels()

    if len(channels) >= 4:

        await callback.answer(
            "Maximum 4 channels allowed.",
            show_alert=True
        )
        return

    await state.clear()

    await state.set_state(
        AddChannelState.waiting_channel_id
    )

    await callback.message.edit_text(
        "ADD FORCE SUBSCRIBE CHANNEL\n\n"
        "Send the private channel ID.",
        reply_markup=back_keyboard()
    )

    await callback.answer()


# ==================================
# RECEIVE CHANNEL ID
# ==================================

@dp.message(AddChannelState.waiting_channel_id)
async def receive_channel_id(
    message: Message,
    state: FSMContext
):

    if not is_owner(message.from_user.id):
        return

    try:

        channel_id = int(message.text.strip())

        if channel_id >= 0:
            raise ValueError

    except (ValueError, AttributeError):

        await message.answer(
            "Please send a valid private channel ID."
        )
        return

    try:

        chat = await bot.get_chat(channel_id)

        member = await bot.get_chat_member(
            channel_id,
            bot.id
        )

        if member.status not in ("administrator", "creator"):

            await message.answer(
                "Bot must be an administrator in this channel."
            )
            return

        if member.status == "administrator" and not member.can_invite_users:

            await message.answer(
                "Bot needs permission to invite users and receive join requests."
            )
            return

    except Exception:

        await message.answer(
            "Channel not accessible. Check channel ID and bot permissions."
        )
        return

    channels = await get_force_channels()

    if any(
        int(ch["channel_id"]) == channel_id
        for ch in channels
    ):

        await message.answer(
            "This channel is already configured."
        )
        return

    await state.update_data(
        channel_id=channel_id,
        channel_name=chat.title
    )

    await state.set_state(
        AddChannelState.waiting_invite_link
    )

    await message.answer(
        f"Channel: {chat.title}\n\n"
        "Send its private Join Request invite link."
    )


# ==================================
# RECEIVE INVITE LINK - ADD / EDIT
# ==================================

@dp.message(AddChannelState.waiting_invite_link)
async def receive_channel_link(
    message: Message,
    state: FSMContext
):

    if not is_owner(message.from_user.id):
        return

    invite_link = (message.text or "").strip()

    if not (
        invite_link.startswith("https://t.me/+")
        or invite_link.startswith("https://t.me/joinchat/")
    ):

        await message.answer(
            "Please send a valid private Telegram invite link."
        )
        return

    data = await state.get_data()

    edit_channel_id = data.get("edit_channel_id")

    if edit_channel_id:

        try:

            chat = await bot.get_chat(edit_channel_id)

            success = await update_force_channel(
                channel_id=edit_channel_id,
                channel_name=chat.title,
                invite_link=invite_link
            )

            if success:

                await message.answer(
                    "Channel updated successfully."
                )

            else:

                await message.answer(
                    "Channel not found."
                )

        except Exception:

            await message.answer(
                "Unable to update channel."
            )

    else:

        success, result = await add_force_channel(
            channel_id=data["channel_id"],
            channel_name=data["channel_name"],
            invite_link=invite_link
        )

        await message.answer(result)

    await state.clear()


# ==================================
# VIEW FORCE CHANNELS
# ==================================

@dp.callback_query(F.data == "force_view")
async def force_view_handler(callback: CallbackQuery):

    if not is_owner(callback.from_user.id):
        await callback.answer("Access denied.", show_alert=True)
        return

    channels = await get_force_channels()

    if not channels:

        text = "No Force Subscribe channels configured."

    else:

        text = "CONFIGURED FORCE CHANNELS\n\n"

        for channel in channels:

            text += (
                f"JOIN - {channel['position']}: "
                f"{channel['channel_name']}\n"
            )

    await callback.message.edit_text(
        text,
        reply_markup=force_sub_keyboard()
    )

    await callback.answer()


# ==================================
# EDIT CHANNEL MENU
# ==================================

@dp.callback_query(F.data == "force_edit")
async def force_edit_menu(callback: CallbackQuery):

    if not is_owner(callback.from_user.id):
        await callback.answer("Access denied.", show_alert=True)
        return

    channels = await get_force_channels()

    if not channels:

        await callback.answer(
            "No channels configured.",
            show_alert=True
        )
        return

    await callback.message.edit_text(
        "SELECT CHANNEL TO EDIT",
        reply_markup=channel_select_keyboard(
            channels,
            "edit_select"
        )
    )

    await callback.answer()


# ==================================
# SELECT CHANNEL FOR EDIT
# ==================================

@dp.callback_query(F.data.startswith("edit_select:"))
async def edit_select_handler(
    callback: CallbackQuery,
    state: FSMContext
):

    if not is_owner(callback.from_user.id):
        await callback.answer("Access denied.", show_alert=True)
        return

    try:
        channel_id = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        await callback.answer("Invalid channel.", show_alert=True)
        return

    channels = await get_force_channels()

    if not any(int(ch["channel_id"]) == channel_id for ch in channels):
        await callback.answer("Channel not found.", show_alert=True)
        return

    await state.clear()

    await state.update_data(
        edit_channel_id=channel_id
    )

    await state.set_state(
        AddChannelState.waiting_invite_link
    )

    await callback.message.edit_text(
        "SEND NEW PRIVATE JOIN REQUEST INVITE LINK",
        reply_markup=back_keyboard()
    )

    await callback.answer()


# ==================================
# REMOVE CHANNEL MENU
# ==================================

@dp.callback_query(F.data == "force_remove")
async def force_remove_menu(callback: CallbackQuery):

    if not is_owner(callback.from_user.id):
        await callback.answer("Access denied.", show_alert=True)
        return

    channels = await get_force_channels()

    if not channels:

        await callback.answer(
            "No channels configured.",
            show_alert=True
        )
        return

    await callback.message.edit_text(
        "SELECT CHANNEL TO REMOVE",
        reply_markup=channel_select_keyboard(
            channels,
            "remove_select"
        )
    )

    await callback.answer()


# ==================================
# REMOVE SELECTED CHANNEL
# ==================================

@dp.callback_query(F.data.startswith("remove_select:"))
async def remove_select_handler(callback: CallbackQuery):

    if not is_owner(callback.from_user.id):
        await callback.answer("Access denied.", show_alert=True)
        return

    try:
        channel_id = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        await callback.answer("Invalid channel.", show_alert=True)
        return

    channels = await get_force_channels()

    if not any(int(ch["channel_id"]) == channel_id for ch in channels):
        await callback.answer("Channel not found.", show_alert=True)
        return

    await remove_force_channel(channel_id)

    await callback.message.edit_text(
        "CHANNEL REMOVED SUCCESSFULLY",
        reply_markup=force_sub_keyboard()
    )

    await callback.answer()


# ==================================
# START APPLICATION
# ==================================

async def main():

    logger.info("Initializing GarD database...")

    await init_db()

    logger.info("GarD database initialized.")
    logger.info("GarD Bot starting...")

    try:

        await dp.start_polling(bot)

    finally:

        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
