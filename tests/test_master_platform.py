import asyncio
import os
import sys
from pathlib import Path
from datetime import datetime, timezone

import pytest
from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ["CHILD_BOT_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

from aiogram.types import Chat, Message, User

import master_system
from keyboards import owner_main_keyboard


def test_child_token_encryption_round_trip():
    token = "123456789:example-test-token"
    encrypted = master_system.encrypt_token(token)
    assert encrypted != token
    assert master_system.decrypt_token(encrypted) == token


def test_customer_feature_instructions_have_both_languages():
    assert set(master_system.FEATURES) == {
        "strict_entry", "link_rotate", "hourly_post", "request_approval", "statistics"
    }
    for slug in master_system.FEATURES:
        assert master_system.FEATURE_TEXT[slug]["en"].strip()
        assert master_system.FEATURE_TEXT[slug]["hi"].strip()


def test_broadcast_accepts_text_and_preserves_text():
    message = Message(
        message_id=1,
        date=datetime.now(timezone.utc),
        chat=Chat(id=100, type="private"),
        from_user=User(id=200, is_bot=False, first_name="Tester"),
        text="Platform announcement"
    )
    payload = master_system._broadcast_content(message)
    assert payload["type"] == "text"
    assert payload["text"] == "Platform announcement"


def test_owner_panel_has_statistics_and_no_broadcast_button():
    keyboard = owner_main_keyboard()
    labels = [button.text for row in keyboard.inline_keyboard for button in row]
    assert "Statistics" in labels
    assert "Broadcast" not in labels


def test_broadcast_rate_limits_are_bounded():
    assert 1 <= master_system.BROADCAST_BATCH_SIZE <= 100
    assert master_system.BROADCAST_BATCH_DELAY >= 0.5
    assert master_system.BROADCAST_MESSAGE_DELAY >= 0.05


def test_child_bot_database_isolation():
    if not os.getenv("DATABASE_URL"):
        pytest.skip("DATABASE_URL is not configured for integration tests")

    import database as db

    async def run():
        try:
            await db.init_db()
            await master_system.init_master_tables()
            await db.save_user(910001, "master_user", "Master", started=True)
            await db.save_user(910002, "join_request_only", "Request", started=False)
            await db.ensure_tenant_schema(910000001, 910003)
            async with db.tenant_context(910000001, 910003):
                await db.save_user(920001, "child_user", "Child", started=True)
                await db.save_user(920002, "child_request_only", "Request", started=False)
                assert await db.get_started_user_ids() == [920001]
                assert await db.get_user(910001) is None
                page = await db.get_user_page(1, 10)
                assert page["total"] == 1
                assert page["users"][0]["user_id"] == 920001
            async with db.tenant_context(None, None):
                assert await db.get_started_user_ids() == [910001]
                assert await db.get_user(920001) is None
        finally:
            await db.close_db()

    asyncio.run(run())
