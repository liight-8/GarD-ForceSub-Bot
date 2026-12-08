import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import database as db


def test_database_migrates_legacy_main_channel_into_target_tables():
    async def run():
        channel_id = -1009876543210
        user_id = 987654321
        invite_link = "https://t.me/+gard-migration-test-unique"

        try:
            await db.init_db()
            async with db.acquire() as conn:
                await conn.execute("""
                    INSERT INTO gard_settings(key, value)
                    VALUES('main_channel_id', $1)
                    ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value
                """, str(channel_id))
                await conn.execute("""
                    INSERT INTO gard_main_invites(user_id, channel_id, invite_link, invite_mode)
                    VALUES($1, $2, $3, 'request')
                    ON CONFLICT(user_id) DO UPDATE SET
                        channel_id=EXCLUDED.channel_id,
                        invite_link=EXCLUDED.invite_link,
                        invite_mode='request'
                """, user_id, channel_id, invite_link)
                await conn.execute("""
                    INSERT INTO gard_main_requests(user_id, channel_id, invite_link)
                    VALUES($1, $2, $3)
                    ON CONFLICT(user_id) DO UPDATE SET
                        channel_id=EXCLUDED.channel_id,
                        invite_link=EXCLUDED.invite_link,
                        requested_at=NOW()
                """, user_id, channel_id, invite_link)

            # A second initialization runs the compatibility migration against
            # the legacy rows inserted above.
            await db.init_db()
            async with db.acquire() as conn:
                target = await conn.fetchrow(
                    "SELECT channel_id, position FROM gard_target_channels WHERE channel_id=$1",
                    channel_id
                )
                invite = await conn.fetchval(
                    "SELECT invite_link FROM gard_target_invites WHERE user_id=$1 AND channel_id=$2",
                    user_id, channel_id
                )
                request = await conn.fetchval(
                    "SELECT invite_link FROM gard_target_requests WHERE user_id=$1 AND channel_id=$2",
                    user_id, channel_id
                )
                legacy_request_invites = await conn.fetchval(
                    "SELECT COUNT(*) FROM gard_main_invites WHERE user_id=$1 AND invite_mode='request'",
                    user_id
                )
                scheduled_recipients_table = await conn.fetchval(
                    "SELECT to_regclass('public.gard_scheduled_post_recipients') IS NOT NULL"
                )
                broadcast_recipients_table = await conn.fetchval(
                    "SELECT to_regclass('public.gard_broadcast_recipients') IS NOT NULL"
                )
                hourly_delivery_table = await conn.fetchval(
                    "SELECT to_regclass('public.gard_hourly_delivery_log') IS NOT NULL"
                )

            assert target is not None
            assert int(target["position"]) == 1
            assert invite == invite_link
            assert request == invite_link
            assert int(legacy_request_invites) == 0
            assert scheduled_recipients_table is True
            assert broadcast_recipients_table is True
            assert hourly_delivery_table is True
        finally:
            await db.close_db()

    asyncio.run(run())
