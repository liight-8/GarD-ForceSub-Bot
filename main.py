
import asyncio
import logging
import os

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
OWNER_ID = os.getenv("OWNER_ID")

# Basic configuration
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)

# Validate configuration
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is missing!")

# Initialize bot and dispatcher
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


# Temporary start handler for connection testing
@dp.message(CommandStart())
async def start_handler(message: Message):
    await message.answer(
        "GarD Bot is online.\n\n"
        "Welcome!"
    )


# Start bot
async def main():
    logger.info("Starting GarD Bot...")

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
