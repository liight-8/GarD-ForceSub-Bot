
import asyncio
import logging
import os

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, CallbackQuery
from dotenv import load_dotenv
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

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
OWNER_ID = os.getenv("OWNER_ID")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is missing!")

if not OWNER_ID or not OWNER_ID.isdigit():
    raise RuntimeError("Valid OWNER_ID is missing!")

OWNER_ID = int(OWNER_ID)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

def is_owner(user_id: int) -> bool:
    return user_id == OWNER_ID


@dp.message(CommandStart())
async def start_handler(message: Message):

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


@dp.callback_query(F.data.startswith("owner_"))
async def owner_menu_handler(callback: CallbackQuery):

    if not is_owner(callback.from_user.id):
        await callback.answer(
            "Access denied.",
            show_alert=True
        )
        return

    if callback.data == "owner_back":
        await callback.message.edit_text(
            "OWNER PANEL",
            reply_markup=owner_main_keyboard()
        )
        await callback.answer()
        return

    sections = {
        "owner_force": "FORCE SUBSCRIBE",
        "owner_main_channel": "MAIN CHANNEL",
        "owner_broadcast": "BROADCAST",
        "owner_instructions": "EDIT INSTRUCTIONS",
        "owner_stats": "USER STATISTICS"
    }

    title = sections.get(callback.data)

    if callback.data == "owner_force":
        await callback.message.edit_text(
            "FORCE SUBSCRIBE MANAGEMENT",
            reply_markup=force_sub_keyboard()
        )
        await callback.answer()
        return

    if not title:
        await callback.answer()
        return

    if callback.data == "owner_stats":
        total = await get_total_users()
        text = f"USER STATISTICS\n\nTotal Users: {total}"
    else:
        text = f"{title}\n\nConfiguration will be added in the next steps."

    await callback.message.edit_text(
        text,
        reply_markup=back_keyboard()
    )

    await callback.answer()


async def main():

    await init_db()

    logger.info("GarD database initialized.")
    logger.info("GarD Bot started.")

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()

class AddChannelState(StatesGroup):
    waiting_channel_id = State()
    waiting_invite_link = State()

async def main():
    # Existing main function
    ...


class AddChannelState(StatesGroup):
    waiting_channel_id = State()
    waiting_invite_link = State()


# ADD CHANNEL HANDLERS YAHAN


if __name__ == "__main__":
    asyncio.run(main())
if __name__ == "__main__":
    asyncio.run(main())
