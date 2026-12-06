import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from aiogram.fsm.storage.base import StorageKey

import database as db
from access_control import TenantMemoryStorage
from keyboards import owner_main_keyboard, new_user_main_keyboard


def test_new_user_menu_excludes_main_owner_controls():
    labels = [
        button.text
        for row in new_user_main_keyboard().inline_keyboard
        for button in row
    ]
    assert labels == ["Strict Entry", "Link Rotate", "Hourly Post", "Request Approval"]
    assert "Broadcast" not in labels
    assert "Statistics" not in labels
    assert "New User" not in labels


def test_main_owner_menu_contains_owner_only_controls():
    labels = [
        button.text
        for row in owner_main_keyboard().inline_keyboard
        for button in row
    ]
    assert "Broadcast" in labels
    assert "New User" in labels
    assert "Statistics" in labels


def test_fsm_data_is_namespaced_by_owner():
    async def run():
        storage = TenantMemoryStorage()
        key = StorageKey(bot_id=1, chat_id=2, user_id=3)

        async with db.tenant_context(None, 700001):
            await storage.set_data(key, {"channel": "owner-a"})
            assert await storage.get_data(key) == {"channel": "owner-a"}

        async with db.tenant_context(700002, 700002):
            assert await storage.get_data(key) == {}
            await storage.set_data(key, {"channel": "owner-b"})
            assert await storage.get_data(key) == {"channel": "owner-b"}

        async with db.tenant_context(None, 700001):
            assert await storage.get_data(key) == {"channel": "owner-a"}

    asyncio.run(run())


def test_published_features_are_context_local():
    async def run():
        async with db.tenant_context(700002, 700002):
            token = db.set_published_features(("strict_entry", "link_rotate"))
            try:
                assert db.is_feature_published("strict_entry")
                assert not db.is_feature_published("statistics")
            finally:
                db.reset_published_features(token)

        async with db.tenant_context(700003, 700003):
            assert not db.is_feature_published("strict_entry")

    asyncio.run(run())


def test_postgres_workspaces_and_channel_routes_are_isolated():
    if not os.getenv("DATABASE_URL"):
        pytest.skip("DATABASE_URL is not configured")

    async def run():
        from link_rotate import init_link_rotate_tables

        main_owner = 970000001
        owner_a = 970000002
        owner_b = 970000003
        audience_a = 971000002
        audience_b = 971000003
        channel_id = -100970000001

        try:
            await db.init_db()
            await db.init_access_tables()
            await init_link_rotate_tables()
            await db.ensure_owner_share_token(main_owner, "test-main-owner-token")
            await db.ensure_owner_share_token(owner_a, "test-owner-a-token")
            await db.ensure_owner_share_token(owner_b, "test-owner-b-token")
            await db.ensure_tenant_schema(owner_a, owner_a)
            await db.ensure_tenant_schema(owner_b, owner_b)

            async with db.tenant_context(owner_a, owner_a):
                await db.add_admin_access(owner_a, "owner_a", "Owner A", "test-owner-a-token")
                await db.save_user(audience_a, "audience_a", "Audience A", started=True)
                await db.save_user_message(audience_a, audience_a, 12345)
                assert await db.get_user(audience_a) is not None
                assert await db.get_user(audience_b) is None
                assert await db.claim_channel_route(channel_id, "test") is True

            async with db.tenant_context(owner_b, owner_b):
                await db.add_admin_access(owner_b, "owner_b", "Owner B", "test-owner-b-token")
                await db.save_user(audience_b, "audience_b", "Audience B", started=True)
                assert await db.get_user(audience_b) is not None
                assert await db.get_user(audience_a) is None
                assert await db.claim_channel_route(channel_id, "test") is False

            async with db.tenant_context(None, main_owner):
                assert await db.get_all_started_user_ids() == [audience_a, audience_b]
                assert await db.get_user(audience_a) is None
                assert await db.get_user(audience_b) is None
                assert await db.get_owner_for_channel(channel_id) == owner_a
                assert await db.get_owner_for_message(audience_a, 12345) == owner_a

            async with db.tenant_context(None, main_owner):
                assert await db.deactivate_admin_access(owner_a) is True
                assert await db.is_owner_link_active(owner_a) is False
                assert await db.get_all_started_user_ids() == [audience_b]
                # Old callbacks stay pinned to the revoked workspace and cannot
                # fall back to another owner's active route.
                assert await db.get_owner_for_message(audience_a, 12345) == owner_a
                assert await db.get_owner_for_channel(channel_id) is None

            async with db.tenant_context(owner_a, owner_a):
                await db.release_channel_route(channel_id)
        finally:
            await db.close_db()

    asyncio.run(run())
