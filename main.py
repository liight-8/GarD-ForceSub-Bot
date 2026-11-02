
import asyncio
import logging
import os

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message
from dotenv import load_dotenv

from database import init_db, save_user, get_total_users

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is missing!")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


@dp.message(CommandStart())
async def start_handler(message: Message):

    user = message.from_user

    await save_user(
        user_id=user.id,
        username=user.username,
        first_name=user.first_name
    )

    await message.answer(
        "GarD Bot is online.\n\n"
        "Welcome!"
    )


async def main():

    logger.info("Initializing GarD database...")

    await init_db()

    logger.info("GarD database initialized.")

    try:
        logger.info("GarD Bot started.")

        await dp.start_polling(bot)

    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
