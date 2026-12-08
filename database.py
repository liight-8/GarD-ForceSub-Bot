import os
import asyncpg
from contextvars import ContextVar
from contextlib import asynccontextmanager
from dotenv import load_dotenv

_tenant_bot_id = ContextVar("gard_tenant_bot_id", default=None)
_current_owner_id = ContextVar("gard_current_owner_id", default=None)
_current_bot = ContextVar("gard_current_bot", default=None)
_published_features = ContextVar("gard_published_features", default=frozenset())

def set_published_features(slugs):
    return _published_features.set(frozenset(slugs or []))

def reset_published_features(token):
    _published_features.reset(token)

def set_feature_published(slug, published):
    values = set(_published_features.get())
    if published:
        values.add(slug)
    else:
        values.discard(slug)
    _published_features.set(frozenset(values))

def is_feature_published(slug):
    return slug in _published_features.get()

def current_tenant_id():
    return _tenant_bot_id.get()

def current_owner_id():
    return _current_owner_id.get()

def current_data_owner_id():
    value = current_owner_id()
    if value is not None:
        return int(value)
    raw = os.getenv("OWNER_ID", "").strip()
    return int(raw) if raw.isdigit() else None

def current_bot(default=None):
    return _current_bot.get() or default

@asynccontextmanager
async def tenant_context(bot_id=None, owner_id=None, bot=None):
    tenant_token = _tenant_bot_id.set(int(bot_id) if bot_id is not None else None)
    owner_token = _current_owner_id.set(int(owner_id) if owner_id is not None else None)
    bot_token = _current_bot.set(bot)
    try:
        yield
    finally:
        _current_bot.reset(bot_token)
        _current_owner_id.reset(owner_token)
        _tenant_bot_id.reset(tenant_token)

@asynccontextmanager
async def acquire():
    if _pool is None:
        raise RuntimeError("Database pool is not initialized")
    async with _pool.acquire() as conn:
        tenant_id = _tenant_bot_id.get()
        if tenant_id is None:
            await conn.execute("SET search_path TO public")
        else:
            schema = f"tenant_{int(tenant_id)}"
            await conn.execute(f'SET search_path TO "{schema}"')
        yield conn

async def ensure_tenant_schema(bot_id, owner_id=None, bot=None):
    if _pool is None:
        raise RuntimeError("Database pool is not initialized")
    schema = f"tenant_{int(bot_id)}"
    async with _pool.acquire() as conn:
        await conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    async with tenant_context(bot_id, owner_id, bot):
        await init_db()
        from link_rotate import init_link_rotate_tables
        await init_link_rotate_tables()

load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
_pool = None


async def init_db():
    global _pool
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing in Render environment variables")

    if _pool is None:
        _pool = await asyncpg.create_pool(
            DATABASE_URL, min_size=1, max_size=10, command_timeout=30,
            ssl=os.getenv("DATABASE_SSL", "require"), statement_cache_size=0
        )

    async with acquire() as c:
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_users (
                user_id BIGINT PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_seen TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                is_blocked BOOLEAN NOT NULL DEFAULT FALSE,
                started_bot BOOLEAN NOT NULL DEFAULT FALSE
            )
        """)
        await c.execute("ALTER TABLE gard_users ADD COLUMN IF NOT EXISTS started_bot BOOLEAN NOT NULL DEFAULT FALSE")
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_channels (
                channel_id BIGINT PRIMARY KEY,
                channel_name TEXT NOT NULL,
                invite_link TEXT NOT NULL,
                channel_type TEXT NOT NULL CHECK(channel_type IN ('force','main')),
                position INTEGER NOT NULL DEFAULT 1
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_requests (
                user_id BIGINT NOT NULL,
                channel_id BIGINT NOT NULL,
                received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY(user_id, channel_id)
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_user_posts (
                user_id BIGINT PRIMARY KEY,
                chat_id BIGINT NOT NULL,
                message_id BIGINT NOT NULL
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_broadcasts (
                id BIGSERIAL PRIMARY KEY,
                sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                total INTEGER NOT NULL DEFAULT 0,
                success INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_broadcast_jobs (
                job_id BIGSERIAL PRIMARY KEY,
                source_chat BIGINT NOT NULL,
                source_message BIGINT NOT NULL,
                links JSONB NOT NULL DEFAULT '[]'::jsonb,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending','running','completed')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                started_at TIMESTAMPTZ,
                completed_at TIMESTAMPTZ
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_broadcast_recipients (
                job_id BIGINT NOT NULL REFERENCES gard_broadcast_jobs(job_id) ON DELETE CASCADE,
                user_id BIGINT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending','sending','sent','failed')),
                attempts INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY(job_id, user_id)
            )
        """)
        await c.execute("""
            CREATE INDEX IF NOT EXISTS gard_broadcast_recipient_queue_idx
            ON gard_broadcast_recipients(job_id, status, updated_at)
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_main_invites (
                user_id BIGINT PRIMARY KEY,
                channel_id BIGINT NOT NULL,
                invite_link TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_main_requests (
                user_id BIGINT PRIMARY KEY,
                channel_id BIGINT NOT NULL,
                invite_link TEXT,
                requested_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_target_channels (
                channel_id BIGINT PRIMARY KEY,
                channel_name TEXT NOT NULL,
                position INTEGER NOT NULL DEFAULT 1,
                added_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_target_invites (
                user_id BIGINT NOT NULL,
                channel_id BIGINT NOT NULL,
                invite_link TEXT NOT NULL UNIQUE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY(user_id, channel_id)
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_target_requests (
                user_id BIGINT NOT NULL,
                channel_id BIGINT NOT NULL,
                invite_link TEXT,
                requested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY(user_id, channel_id)
            )
        """)
        # Migrate the legacy single Target/Main Channel without losing its setup.
        await c.execute("""
            INSERT INTO gard_target_channels(channel_id, channel_name, position)
            SELECT s.value::bigint, COALESCE(c.channel_name, 'Target Channel'), 1
            FROM gard_settings s
            LEFT JOIN gard_channels c ON c.channel_id=s.value::bigint
            WHERE s.key='main_channel_id'
              AND s.value ~ '^-?[0-9]+$'
            ON CONFLICT(channel_id) DO NOTHING
        """)
        # Move legacy per-user Main Channel request links and pending requests
        # into the multi-target tables. Legacy invite_mode rows are retained for
        # the startup revocation routine below.
        await c.execute("""
            INSERT INTO gard_target_invites(user_id, channel_id, invite_link)
            SELECT i.user_id, i.channel_id, i.invite_link
            FROM gard_main_invites i
            JOIN gard_target_channels t ON t.channel_id=i.channel_id
            WHERE i.invite_mode='request'
            ON CONFLICT(user_id, channel_id) DO NOTHING
        """)
        await c.execute("""
            DELETE FROM gard_main_invites i
            USING gard_target_channels t
            WHERE i.channel_id=t.channel_id AND i.invite_mode='request'
        """)
        await c.execute("""
            INSERT INTO gard_target_requests(user_id, channel_id, invite_link, requested_at)
            SELECT r.user_id, r.channel_id, r.invite_link, r.requested_at
            FROM gard_main_requests r
            JOIN gard_target_channels t ON t.channel_id=r.channel_id
            ON CONFLICT(user_id, channel_id) DO NOTHING
        """)
        await c.execute("""
            DELETE FROM gard_main_requests r
            USING gard_target_channels t
            WHERE r.channel_id=t.channel_id
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_request_approval_channels (
                channel_id BIGINT PRIMARY KEY,
                channel_name TEXT NOT NULL,
                invite_link TEXT NOT NULL,
                added_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_request_approval_joins (
                channel_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY(channel_id, user_id)
            )
        """)
        await c.execute("ALTER TABLE gard_main_invites ADD COLUMN IF NOT EXISTS invite_mode TEXT NOT NULL DEFAULT 'legacy'")
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_scheduled_posts (
                id BIGSERIAL PRIMARY KEY,
                source_chat BIGINT NOT NULL,
                source_message BIGINT NOT NULL,
                links JSONB NOT NULL DEFAULT '[]'::jsonb,
                scheduled_at TIMESTAMPTZ NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled'
                    CHECK(status IN ('scheduled','sending','sent','cancelled','failed')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                sent_at TIMESTAMPTZ,
                total INTEGER NOT NULL DEFAULT 0,
                success INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                claimed_at TIMESTAMPTZ
            )
        """)
        await c.execute("ALTER TABLE gard_scheduled_posts ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ")

    await init_hourly_post_tables()

async def close_db():
    global _pool
    if _pool:
        await _pool.close()
        _pool = None


async def save_user(user_id, username=None, first_name=None, started=False):
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_users(user_id, username, first_name, started_bot)
            VALUES($1, $2, $3, $4)
            ON CONFLICT(user_id) DO UPDATE SET
                username=EXCLUDED.username,
                first_name=EXCLUDED.first_name,
                last_seen=NOW(),
                is_blocked=FALSE,
                started_bot=gard_users.started_bot OR EXCLUDED.started_bot
        """, user_id, username, first_name, bool(started))


async def get_user_stats():
    async with acquire() as c:
        r = await c.fetchrow("""
            SELECT COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE is_blocked=FALSE) AS active,
                   COUNT(*) FILTER (WHERE is_blocked=TRUE) AS blocked,
                   COUNT(*) FILTER (WHERE joined_at >= NOW()-INTERVAL '24 hours') AS new_24h
            FROM gard_users
            WHERE ($1::bigint IS NULL OR user_id <> $1)
        """, current_owner_id())
        return dict(r)


async def get_all_user_ids():
    async with acquire() as c:
        rows = await c.fetch("SELECT user_id FROM gard_users ORDER BY joined_at, user_id")
        return [r["user_id"] for r in rows]


async def get_started_user_ids():
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT user_id FROM gard_users
            WHERE started_bot=TRUE AND is_blocked=FALSE
              AND ($1::bigint IS NULL OR user_id <> $1)
            ORDER BY joined_at,user_id
        """, current_owner_id())
        return [r["user_id"] for r in rows]


async def mark_user_blocked(user_id):
    async with acquire() as c:
        await c.execute("UPDATE gard_users SET is_blocked=TRUE WHERE user_id=$1", user_id)


async def get_force_channels():
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT channel_id, channel_name, invite_link, position
            FROM gard_channels WHERE channel_type='force' ORDER BY position
        """)
        return [dict(r) for r in rows]


async def add_force_channel(channel_id, channel_name, invite_link):
    async with acquire() as c:
        async with c.transaction():
            count = await c.fetchval("SELECT COUNT(*) FROM gard_channels WHERE channel_type='force'")
            if count >= 4:
                return False, "Maximum 4 force channels allowed."
            exists = await c.fetchval("SELECT 1 FROM gard_channels WHERE channel_id=$1", channel_id)
            if exists:
                return False, "This channel is already configured."
            if not await _register_channel_route(c, channel_id, "force"):
                return False, "This channel is already assigned to another GarD user."
            if not await _register_invite_route(c, invite_link, channel_id, "force"):
                await _refresh_channel_route(c, channel_id)
                return False, "This invite link is already assigned to another GarD user."
            await c.execute("""
                INSERT INTO gard_channels(channel_id, channel_name, invite_link, channel_type, position)
                VALUES($1, $2, $3, 'force', $4)
            """, channel_id, channel_name, invite_link, count + 1)
        return True, "Channel added successfully."


async def update_force_channel(channel_id, channel_name, invite_link):
    async with acquire() as c:
        async with c.transaction():
            old_link = await c.fetchval(
                "SELECT invite_link FROM gard_channels WHERE channel_id=$1 AND channel_type='force'",
                channel_id
            )
            if not old_link:
                return False
            if not await _register_channel_route(c, channel_id, "force"):
                return False
            if not await _register_invite_route(c, invite_link, channel_id, "force"):
                return False
            result = await c.execute("""
                UPDATE gard_channels SET channel_name=$1, invite_link=$2
                WHERE channel_id=$3 AND channel_type='force'
            """, channel_name, invite_link, channel_id)
            if result.endswith("1") and old_link != invite_link:
                await _unregister_invite_route(c, old_link)
            return result.endswith("1")


async def remove_force_channel(channel_id):
    async with acquire() as c:
        async with c.transaction():
            old_link = await c.fetchval(
                "SELECT invite_link FROM gard_channels WHERE channel_id=$1 AND channel_type='force'",
                channel_id
            )
            await c.execute("DELETE FROM gard_channels WHERE channel_id=$1 AND channel_type='force'", channel_id)
            await c.execute("DELETE FROM gard_requests WHERE channel_id=$1", channel_id)
            if old_link:
                await _unregister_invite_route(c, old_link)
            await _refresh_channel_route(c, channel_id)
            rows = await c.fetch("SELECT channel_id FROM gard_channels WHERE channel_type='force' ORDER BY position, channel_id")
            for i, r in enumerate(rows, 1):
                await c.execute("UPDATE gard_channels SET position=$1 WHERE channel_id=$2", i, r["channel_id"])


async def save_main_channel_config(channel_id, link):
    async with acquire() as c:
        async with c.transaction():
            old_value = await c.fetchval("SELECT value FROM gard_settings WHERE key='main_channel_id'")
            if not await _register_channel_route(c, channel_id, "main"):
                return False
            await c.execute("""
                INSERT INTO gard_settings(key, value) VALUES('main_channel_id', $1)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value
            """, str(channel_id))
            await c.execute("""
                INSERT INTO gard_settings(key, value) VALUES('main_link', $1)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value
            """, link)
            await c.execute("DELETE FROM public.gard_invite_routes WHERE owner_id=$1 AND route_kind='main_invite'",
                            current_data_owner_id())
            await c.execute("DELETE FROM gard_main_invites")
            await c.execute("DELETE FROM gard_main_requests")
            if old_value and old_value != str(channel_id):
                await _refresh_channel_route(c, int(old_value))
            return True


async def get_main_channel_id():
    async with acquire() as c:
        value = await c.fetchval("SELECT value FROM gard_settings WHERE key='main_channel_id'")
        try:
            return int(value) if value else None
        except (TypeError, ValueError):
            return None


async def get_main_channel_link():
    async with acquire() as c:
        return await c.fetchval("SELECT value FROM gard_settings WHERE key='main_link'")


async def remove_main_channel_link():
    async with acquire() as c:
        async with c.transaction():
            old_value = await c.fetchval("SELECT value FROM gard_settings WHERE key='main_channel_id'")
            owner_id = current_data_owner_id()
            await c.execute("DELETE FROM gard_settings WHERE key IN ('main_link','main_channel_id')")
            await c.execute("DELETE FROM public.gard_invite_routes WHERE owner_id=$1 AND route_kind='main_invite'", owner_id)
            await c.execute("DELETE FROM gard_main_invites")
            await c.execute("DELETE FROM gard_main_requests")
            if old_value:
                await _refresh_channel_route(c, int(old_value))


async def get_all_main_invites():
    async with acquire() as c:
        rows = await c.fetch("SELECT user_id, channel_id, invite_link, invite_mode FROM gard_main_invites")
        return [dict(r) for r in rows]


async def get_legacy_main_invites():
    async with acquire() as c:
        rows = await c.fetch("SELECT user_id, channel_id, invite_link FROM gard_main_invites WHERE invite_mode='legacy'")
        return [dict(r) for r in rows]


async def get_user_main_invite(user_id, channel_id):
    async with acquire() as c:
        return await c.fetchval(
            "SELECT invite_link FROM gard_main_invites WHERE user_id=$1 AND channel_id=$2",
            user_id, channel_id
        )


async def get_user_main_invite_mode(user_id, channel_id):
    async with acquire() as c:
        return await c.fetchval(
            "SELECT invite_mode FROM gard_main_invites WHERE user_id=$1 AND channel_id=$2",
            user_id, channel_id
        )


async def save_user_main_invite(user_id, channel_id, invite_link, mode="request"):
    async with acquire() as c:
        async with c.transaction():
            old_link = await c.fetchval("SELECT invite_link FROM gard_main_invites WHERE user_id=$1", user_id)
            if not await _register_invite_route(c, invite_link, channel_id, "main_invite", audience_user_id=user_id):
                raise RuntimeError("This Main Channel invite link is already assigned to another owner.")
            await c.execute("""
                INSERT INTO gard_main_invites(user_id, channel_id, invite_link, invite_mode)
                VALUES($1, $2, $3, $4)
                ON CONFLICT(user_id) DO UPDATE SET
                    channel_id=EXCLUDED.channel_id,
                    invite_link=EXCLUDED.invite_link,
                    invite_mode=EXCLUDED.invite_mode,
                    created_at=NOW()
            """, user_id, channel_id, invite_link, mode)
            if old_link and old_link != invite_link:
                await _unregister_invite_route(c, old_link)


async def delete_user_main_invite(user_id):
    async with acquire() as c:
        async with c.transaction():
            old_link = await c.fetchval("SELECT invite_link FROM gard_main_invites WHERE user_id=$1", user_id)
            await c.execute("DELETE FROM gard_main_invites WHERE user_id=$1", user_id)
            if old_link:
                await _unregister_invite_route(c, old_link)


# Multi-target Strict Entry storage. The old main-channel setting is migrated
# into this table during init_db, so existing deployments keep their target.
async def get_target_channels():
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT channel_id, channel_name, position
            FROM gard_target_channels ORDER BY position, channel_id
        """)
        return [dict(row) for row in rows]


async def get_target_channel(channel_id):
    async with acquire() as c:
        row = await c.fetchrow(
            "SELECT channel_id, channel_name, position FROM gard_target_channels WHERE channel_id=$1",
            int(channel_id)
        )
        return dict(row) if row else None


async def add_target_channel(channel_id, channel_name):
    async with acquire() as c:
        async with c.transaction():
            count = int(await c.fetchval("SELECT COUNT(*) FROM gard_target_channels") or 0)
            if count >= 4:
                return False, "Maximum 4 Target Channels allowed."
            if await c.fetchval("SELECT 1 FROM gard_target_channels WHERE channel_id=$1", int(channel_id)):
                return False, "This Target Channel is already configured."
            if await c.fetchval("SELECT 1 FROM gard_channels WHERE channel_id=$1 AND channel_type='force'", int(channel_id)):
                return False, "A channel cannot be both Backup and Target. Remove it from Backup first."
            if await c.fetchval("SELECT 1 FROM gard_request_approval_channels WHERE channel_id=$1", int(channel_id)):
                return False, "This channel is already used by Request Approval. Remove that configuration first."
            if not await _register_channel_route(c, int(channel_id), "target"):
                return False, "This channel is assigned to another workspace."
            await c.execute("""
                INSERT INTO gard_target_channels(channel_id, channel_name, position)
                VALUES($1, $2, $3)
            """, int(channel_id), str(channel_name), count + 1)
            return True, "Target Channel added successfully."


async def update_target_channel(old_channel_id, new_channel_id, channel_name):
    old_channel_id = int(old_channel_id)
    new_channel_id = int(new_channel_id)
    async with acquire() as c:
        async with c.transaction():
            old = await c.fetchrow(
                "SELECT position FROM gard_target_channels WHERE channel_id=$1 FOR UPDATE",
                old_channel_id
            )
            if not old:
                return False, "Target Channel is no longer configured."
            if old_channel_id == new_channel_id:
                await c.execute(
                    "UPDATE gard_target_channels SET channel_name=$2 WHERE channel_id=$1",
                    old_channel_id, str(channel_name)
                )
                return True, "Target Channel updated."
            if await c.fetchval("SELECT 1 FROM gard_target_channels WHERE channel_id=$1", new_channel_id):
                return False, "This Target Channel is already configured."
            if await c.fetchval("SELECT 1 FROM gard_channels WHERE channel_id=$1 AND channel_type='force'", new_channel_id):
                return False, "This channel is already configured as a Backup Channel."
            if await c.fetchval("SELECT 1 FROM gard_request_approval_channels WHERE channel_id=$1", new_channel_id):
                return False, "This channel is already configured in Request Approval."
            if not await _register_channel_route(c, new_channel_id, "target"):
                return False, "This channel is assigned to another workspace."
            old_invites = await c.fetch(
                "SELECT invite_link FROM gard_target_invites WHERE channel_id=$1",
                old_channel_id
            )
            for item in old_invites:
                await _unregister_invite_route(c, item["invite_link"])
            await c.execute("DELETE FROM gard_target_invites WHERE channel_id=$1", old_channel_id)
            await c.execute("DELETE FROM gard_target_requests WHERE channel_id=$1", old_channel_id)
            await c.execute("DELETE FROM gard_main_invites WHERE channel_id=$1", old_channel_id)
            await c.execute("DELETE FROM gard_main_requests WHERE channel_id=$1", old_channel_id)
            await c.execute("""
                UPDATE gard_target_channels
                SET channel_id=$2, channel_name=$3
                WHERE channel_id=$1
            """, old_channel_id, new_channel_id, str(channel_name))
            await c.execute("""
                UPDATE gard_settings SET value=$2 WHERE key='main_channel_id' AND value=$1
            """, str(old_channel_id), str(new_channel_id))
            await _refresh_channel_route(c, old_channel_id)
            return True, "Target Channel updated successfully."


async def remove_target_channel(channel_id):
    async with acquire() as c:
        async with c.transaction():
            row = await c.fetchrow(
                "SELECT channel_id FROM gard_target_channels WHERE channel_id=$1 FOR UPDATE",
                int(channel_id)
            )
            if not row:
                return False
            invites = await c.fetch(
                "SELECT invite_link FROM gard_target_invites WHERE channel_id=$1",
                int(channel_id)
            )
            for item in invites:
                await _unregister_invite_route(c, item["invite_link"])
            await c.execute("DELETE FROM gard_target_invites WHERE channel_id=$1", int(channel_id))
            await c.execute("DELETE FROM gard_target_requests WHERE channel_id=$1", int(channel_id))
            await c.execute("DELETE FROM gard_target_channels WHERE channel_id=$1", int(channel_id))
            # Remove the legacy single-target setting too, otherwise startup
            # migration would silently recreate a channel the owner removed.
            await c.execute(
                "DELETE FROM gard_settings WHERE key='main_channel_id' AND value=$1",
                str(int(channel_id))
            )
            await c.execute(
                "DELETE FROM gard_settings WHERE key='main_link' AND NOT EXISTS "
                "(SELECT 1 FROM gard_settings WHERE key='main_channel_id')"
            )
            await c.execute("DELETE FROM gard_main_invites WHERE channel_id=$1", int(channel_id))
            await c.execute("DELETE FROM gard_main_requests WHERE channel_id=$1", int(channel_id))
            rows = await c.fetch("SELECT channel_id FROM gard_target_channels ORDER BY position, channel_id")
            for index, item in enumerate(rows, 1):
                await c.execute(
                    "UPDATE gard_target_channels SET position=$1 WHERE channel_id=$2",
                    index, item["channel_id"]
                )
            await _refresh_channel_route(c, int(channel_id))
            return True


async def get_user_target_invite(user_id, channel_id):
    async with acquire() as c:
        return await c.fetchval(
            "SELECT invite_link FROM gard_target_invites WHERE user_id=$1 AND channel_id=$2",
            int(user_id), int(channel_id)
        )


async def save_user_target_invite(user_id, channel_id, invite_link):
    async with acquire() as c:
        async with c.transaction():
            if not await _register_invite_route(c, invite_link, channel_id, "target_invite",
                                                audience_user_id=user_id):
                raise RuntimeError("Target invite link is already assigned to another workspace.")
            await c.execute("""
                INSERT INTO gard_target_invites(user_id, channel_id, invite_link)
                VALUES($1, $2, $3)
                ON CONFLICT(user_id, channel_id) DO UPDATE SET
                    invite_link=EXCLUDED.invite_link, created_at=NOW()
            """, int(user_id), int(channel_id), str(invite_link))


async def delete_user_target_invite(user_id, channel_id):
    async with acquire() as c:
        async with c.transaction():
            old = await c.fetchval(
                "SELECT invite_link FROM gard_target_invites WHERE user_id=$1 AND channel_id=$2",
                int(user_id), int(channel_id)
            )
            await c.execute(
                "DELETE FROM gard_target_invites WHERE user_id=$1 AND channel_id=$2",
                int(user_id), int(channel_id)
            )
            if old:
                await _unregister_invite_route(c, old)


async def save_target_request(user_id, channel_id, invite_link=None):
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_target_requests(user_id, channel_id, invite_link)
            VALUES($1, $2, $3)
            ON CONFLICT(user_id, channel_id) DO UPDATE SET
                invite_link=EXCLUDED.invite_link, requested_at=NOW()
        """, int(user_id), int(channel_id), invite_link)


async def get_target_requests(user_id):
    async with acquire() as c:
        rows = await c.fetch(
            "SELECT channel_id, invite_link FROM gard_target_requests WHERE user_id=$1",
            int(user_id)
        )
        return [dict(row) for row in rows]


async def delete_target_request(user_id, channel_id):
    async with acquire() as c:
        await c.execute(
            "DELETE FROM gard_target_requests WHERE user_id=$1 AND channel_id=$2",
            int(user_id), int(channel_id)
        )


async def get_users_with_target_requests(channel_id):
    async with acquire() as c:
        rows = await c.fetch(
            "SELECT user_id FROM gard_target_requests WHERE channel_id=$1",
            int(channel_id)
        )
        return [int(row["user_id"]) for row in rows]


async def get_users_with_target_invites(channel_id):
    async with acquire() as c:
        rows = await c.fetch(
            "SELECT user_id FROM gard_target_invites WHERE channel_id=$1",
            int(channel_id)
        )
        return [int(row["user_id"]) for row in rows]


async def get_target_invites_for_channel(channel_id):
    async with acquire() as c:
        rows = await c.fetch(
            "SELECT user_id, invite_link FROM gard_target_invites WHERE channel_id=$1",
            int(channel_id)
        )
        return [dict(row) for row in rows]


async def get_all_user_ids():
    async with acquire() as c:
        rows = await c.fetch(
            "SELECT user_id FROM gard_users WHERE user_id <> $1 ORDER BY user_id",
            current_owner_id()
        )
        return [int(row["user_id"]) for row in rows]


async def save_instructions(value):
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_settings(key, value) VALUES('instructions', $1)
            ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value
        """, value)


async def get_instructions():
    async with acquire() as c:
        return await c.fetchval("SELECT value FROM gard_settings WHERE key='instructions'") or ""


_NOTIFY_KEYS = {"hourly_post": "hourly_post_notify", "link_rotate": "link_rotate_notify"}


async def get_notify_setting(feature):
    key = _NOTIFY_KEYS.get(str(feature))
    if not key:
        raise ValueError("Unknown notification feature.")
    async with acquire() as c:
        value = await c.fetchval("SELECT value FROM gard_settings WHERE key=$1", key)
        return str(value).lower() not in ("0", "false", "off", "no") if value is not None else True


async def set_notify_setting(feature, enabled):
    key = _NOTIFY_KEYS.get(str(feature))
    if not key:
        raise ValueError("Unknown notification feature.")
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_settings(key, value) VALUES($1, $2)
            ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value
        """, key, "true" if enabled else "false")


async def save_user_request(user_id, channel_id):
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_requests(user_id, channel_id) VALUES($1, $2)
            ON CONFLICT(user_id, channel_id) DO NOTHING
        """, user_id, channel_id)


async def delete_user_request(user_id, channel_id):
    async with acquire() as c:
        result = await c.execute("DELETE FROM gard_requests WHERE user_id=$1 AND channel_id=$2", user_id, channel_id)
        return result.endswith("1")


async def has_user_request(user_id, channel_id):
    async with acquire() as c:
        return bool(await c.fetchval(
            "SELECT 1 FROM gard_requests WHERE user_id=$1 AND channel_id=$2", user_id, channel_id
        ))


async def get_user_requests(user_id):
    async with acquire() as c:
        rows = await c.fetch("SELECT channel_id FROM gard_requests WHERE user_id=$1", user_id)
        return [r["channel_id"] for r in rows]


async def get_users_with_request(channel_id):
    """Users whose verification page references a specific Backup Channel."""
    async with acquire() as c:
        rows = await c.fetch(
            "SELECT user_id FROM gard_requests WHERE channel_id=$1",
            channel_id
        )
        return [int(r["user_id"]) for r in rows]


async def save_user_message(user_id, chat_id, message_id):
    owner_id = current_data_owner_id()
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_user_posts(user_id, chat_id, message_id) VALUES($1, $2, $3)
            ON CONFLICT(user_id) DO UPDATE SET chat_id=EXCLUDED.chat_id, message_id=EXCLUDED.message_id
        """, user_id, chat_id, message_id)
        if owner_id is not None:
            await c.execute("""
                INSERT INTO public.gard_message_routes(chat_id, message_id, user_id, owner_id)
                VALUES($1, $2, $3, $4)
                ON CONFLICT(chat_id, message_id) DO NOTHING
            """, int(chat_id), int(message_id), int(user_id), int(owner_id))
            saved_owner = await c.fetchval(
                "SELECT owner_id FROM public.gard_message_routes WHERE chat_id=$1 AND message_id=$2",
                int(chat_id), int(message_id)
            )
            if saved_owner is None or int(saved_owner) != int(owner_id):
                raise RuntimeError("Telegram message is already bound to another GarD workspace.")


async def get_user_message(user_id):
    async with acquire() as c:
        r = await c.fetchrow("SELECT chat_id, message_id FROM gard_user_posts WHERE user_id=$1", user_id)
        return (r["chat_id"], r["message_id"]) if r else None


# Durable, resumable Main Owner broadcast queue.
async def create_broadcast_job(source_chat, source_message, links=None):
    main_owner_id = current_data_owner_id()
    if main_owner_id is None or current_tenant_id() is not None or current_owner_id() != main_owner_id:
        raise PermissionError("Only the Main Owner can create a personal broadcast.")
    import json
    async with acquire() as c:
        async with c.transaction():
            row = await c.fetchrow("""
                INSERT INTO gard_broadcast_jobs(source_chat, source_message, links)
                VALUES($1, $2, $3::jsonb) RETURNING job_id
            """, int(source_chat), int(source_message), json.dumps(links or []))
            job_id = int(row["job_id"])
            await c.execute("""
                INSERT INTO gard_broadcast_recipients(job_id, user_id)
                SELECT $1, user_id FROM gard_users
                WHERE started_bot=TRUE AND is_blocked=FALSE AND user_id <> $2
                ON CONFLICT(job_id, user_id) DO NOTHING
            """, job_id, int(main_owner_id))
            total = int(await c.fetchval(
                "SELECT COUNT(*) FROM gard_broadcast_recipients WHERE job_id=$1", job_id
            ) or 0)
            if total == 0:
                await c.execute(
                    "UPDATE gard_broadcast_jobs SET status='completed', completed_at=NOW() WHERE job_id=$1",
                    job_id
                )
                await c.execute(
                    "INSERT INTO gard_broadcasts(total, success, failed) VALUES(0, 0, 0)"
                )
            return {"job_id": job_id, "total": total}


async def get_next_broadcast_job():
    async with acquire() as c:
        async with c.transaction():
            row = await c.fetchrow("""
                SELECT j.job_id, j.source_chat, j.source_message, j.links
                FROM gard_broadcast_jobs j
                WHERE j.status IN ('pending','running')
                  AND EXISTS (
                    SELECT 1 FROM gard_broadcast_recipients r
                    WHERE r.job_id=j.job_id
                      AND (r.status='pending' OR
                           (r.status='sending' AND r.updated_at < NOW()-INTERVAL '10 minutes'))
                  )
                ORDER BY j.created_at, j.job_id
                FOR UPDATE SKIP LOCKED LIMIT 1
            """)
            if not row:
                return None
            await c.execute("""
                UPDATE gard_broadcast_jobs
                SET status='running', started_at=COALESCE(started_at, NOW())
                WHERE job_id=$1
            """, row["job_id"])
            return dict(row)


async def claim_broadcast_recipients(job_id, limit=20):
    async with acquire() as c:
        async with c.transaction():
            rows = await c.fetch("""
                SELECT user_id FROM gard_broadcast_recipients
                WHERE job_id=$1 AND (
                    status='pending' OR
                    (status='sending' AND updated_at < NOW()-INTERVAL '10 minutes')
                )
                ORDER BY user_id
                FOR UPDATE SKIP LOCKED LIMIT $2
            """, int(job_id), max(1, min(100, int(limit))))
            ids = [int(row["user_id"]) for row in rows]
            if ids:
                await c.execute("""
                    UPDATE gard_broadcast_recipients
                    SET status='sending', attempts=attempts+1, updated_at=NOW(), error=NULL
                    WHERE job_id=$1 AND user_id=ANY($2::bigint[])
                """, int(job_id), ids)
            return ids


async def finish_broadcast_recipient(job_id, user_id, status, error=None):
    if status not in ("sent", "failed"):
        raise ValueError("Invalid broadcast recipient status.")
    async with acquire() as c:
        await c.execute("""
            UPDATE gard_broadcast_recipients
            SET status=$3, error=$4, updated_at=NOW()
            WHERE job_id=$1 AND user_id=$2
        """, int(job_id), int(user_id), status, str(error)[:1000] if error else None)


async def finish_broadcast_job_if_done(job_id):
    async with acquire() as c:
        async with c.transaction():
            counts = await c.fetchrow("""
                SELECT COUNT(*)::int AS total,
                       COUNT(*) FILTER (WHERE status='sent')::int AS success,
                       COUNT(*) FILTER (WHERE status='failed')::int AS failed,
                       COUNT(*) FILTER (WHERE status IN ('pending','sending'))::int AS remaining
                FROM gard_broadcast_recipients WHERE job_id=$1
            """, int(job_id))
            if counts["remaining"]:
                return False
            updated = await c.fetchrow("""
                UPDATE gard_broadcast_jobs
                SET status='completed', completed_at=NOW()
                WHERE job_id=$1 AND status <> 'completed'
                RETURNING job_id
            """, int(job_id))
            if updated:
                await c.execute("""
                    INSERT INTO gard_broadcasts(total, success, failed)
                    VALUES($1, $2, $3)
                """, counts["total"], counts["success"], counts["failed"])
            return True




async def record_broadcast(total, success, failed):
    async with acquire() as c:
        await c.execute("INSERT INTO gard_broadcasts(total, success, failed) VALUES($1, $2, $3)", total, success, failed)


async def get_broadcast_stats():
    async with acquire() as c:
        r = await c.fetchrow("""
            SELECT COUNT(*) AS count,
                   COALESCE(SUM(success), 0) AS success,
                   COALESCE(SUM(failed), 0) AS failed
            FROM gard_broadcasts
        """)
        return dict(r)


async def get_user(user_id):
    async with acquire() as c:
        row = await c.fetchrow("""
            SELECT user_id, username, first_name, joined_at, last_seen, is_blocked, started_bot
            FROM gard_users WHERE user_id=$1
        """, user_id)
        return dict(row) if row else None


async def save_main_request(user_id, channel_id, invite_link=None):
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_main_requests(user_id, channel_id, invite_link)
            VALUES($1, $2, $3)
            ON CONFLICT(user_id) DO UPDATE SET
                channel_id=EXCLUDED.channel_id,
                invite_link=EXCLUDED.invite_link,
                requested_at=NOW()
        """, user_id, channel_id, invite_link)


async def get_main_request(user_id):
    async with acquire() as c:
        row = await c.fetchrow("""
            SELECT user_id, channel_id, invite_link, requested_at
            FROM gard_main_requests WHERE user_id=$1
        """, user_id)
        return dict(row) if row else None


async def delete_main_request(user_id):
    async with acquire() as c:
        await c.execute("DELETE FROM gard_main_requests WHERE user_id=$1", user_id)


async def get_users_with_main_requests():
    async with acquire() as c:
        rows = await c.fetch("SELECT user_id FROM gard_main_requests ORDER BY requested_at")
        return [r["user_id"] for r in rows]


async def save_ending_text(value):
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_settings(key, value) VALUES('ending_text', $1)
            ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value
        """, value)


async def get_ending_text():
    async with acquire() as c:
        return await c.fetchval("SELECT value FROM gard_settings WHERE key='ending_text'") or "Thanks for visiting!\n\nStay tuned for more updates.\n/start"


# USER MANAGEMENT, GROWTH ANALYTICS, AND BROADCAST SCHEDULING

async def get_user_page(page=1, page_size=10):
    page = max(1, int(page))
    page_size = max(1, min(20, int(page_size)))
    offset = (page - 1) * page_size
    async with acquire() as c:
        owner_id = current_owner_id()
        tenant_filter = " AND started_bot=TRUE" if current_tenant_id() is not None else ""
        count_where = " WHERE ($1::bigint IS NULL OR user_id <> $1)" + tenant_filter
        where = " WHERE ($3::bigint IS NULL OR user_id <> $3)" + tenant_filter
        total = await c.fetchval("SELECT COUNT(*) FROM gard_users" + count_where, owner_id)
        rows = await c.fetch("""
            SELECT user_id, username, first_name, joined_at, last_seen, is_blocked
            FROM gard_users
        """ + where + """
            ORDER BY joined_at DESC, user_id DESC
            LIMIT $1 OFFSET $2
        """, page_size, offset, owner_id)
        return {"total": total, "page": page, "page_size": page_size,
                "pages": max(1, (total + page_size - 1) // page_size),
                "users": [dict(r) for r in rows]}


async def search_user_by_id(user_id):
    return await get_user(user_id)


async def get_growth_stats(period="day", limit=14):
    intervals = {"day": ("1 day", "1 day"), "week": ("1 week", "1 week"), "month": ("1 month", "1 month")}
    if period not in intervals:
        period = "day"
    step = intervals[period][0]
    limit = max(1, min(90, int(limit)))
    async with acquire() as c:
        rows = await c.fetch("""
            WITH buckets AS (
                SELECT date_trunc($1, NOW() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE 'Asia/Kolkata' - (n * ($2::interval)) AS bucket
                FROM generate_series($3::int - 1, 0, -1) AS n
            )
            SELECT buckets.bucket,
                   COUNT(g.user_id)::int AS new_users,
                   (SELECT COUNT(*)::int FROM gard_users u
             WHERE u.joined_at < buckets.bucket + $2::interval
               AND u.user_id <> $5
               AND ($4::boolean=FALSE OR u.started_bot=TRUE)) AS total_users
            FROM buckets
            LEFT JOIN gard_users g
              ON g.joined_at >= buckets.bucket
             AND g.joined_at < buckets.bucket + $2::interval
             AND g.user_id <> $5
             AND ($4::boolean=FALSE OR g.started_bot=TRUE)
            GROUP BY buckets.bucket
            ORDER BY buckets.bucket
        """, "day" if period == "day" else ("week" if period == "week" else "month"), step, limit, current_tenant_id() is not None, current_owner_id())
        return [{"label": r["bucket"].strftime("%d %b"), "new": r["new_users"], "total": r["total_users"]} for r in rows]


async def get_user_overview():
    async with acquire() as c:
        row = await c.fetchrow("""
            SELECT COUNT(*)::int AS total,
                   COUNT(*) FILTER (WHERE NOT is_blocked)::int AS active,
                   COUNT(*) FILTER (WHERE is_blocked)::int AS blocked,
                   COUNT(*) FILTER (WHERE joined_at >= (date_trunc('day', NOW() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE 'Asia/Kolkata'))::int AS today,
                   COUNT(*) FILTER (WHERE joined_at >= (date_trunc('week', NOW() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE 'Asia/Kolkata'))::int AS week,
                   COUNT(*) FILTER (WHERE joined_at >= (date_trunc('month', NOW() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE 'Asia/Kolkata'))::int AS month
            FROM gard_users
            WHERE user_id <> $2
              AND ($1::boolean=FALSE OR started_bot=TRUE)
        """, current_tenant_id() is not None, current_owner_id())
        return dict(row)


async def create_scheduled_table():
    async with acquire() as c:
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_scheduled_posts (
                id BIGSERIAL PRIMARY KEY,
                source_chat BIGINT NOT NULL,
                source_message BIGINT NOT NULL,
                links JSONB NOT NULL DEFAULT '[]'::jsonb,
                scheduled_at TIMESTAMPTZ NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled'
                    CHECK(status IN ('scheduled','sending','sent','cancelled','failed')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                sent_at TIMESTAMPTZ,
                total INTEGER NOT NULL DEFAULT 0,
                success INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0,
                error TEXT
            )
        """)


async def add_scheduled_post(source_chat, source_message, links, scheduled_at):
    import json
    async with acquire() as c:
        return await c.fetchval("""
            INSERT INTO gard_scheduled_posts(source_chat, source_message, links, scheduled_at)
            VALUES($1, $2, $3::jsonb, $4) RETURNING id
        """, source_chat, source_message, json.dumps(links), scheduled_at)


async def get_scheduled_posts(limit=10):
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT * FROM gard_scheduled_posts
            WHERE status='scheduled'
            ORDER BY scheduled_at LIMIT $1
        """, max(1, min(20, int(limit))))
        return [dict(r) for r in rows]


async def get_scheduled_post(post_id):
    async with acquire() as c:
        row = await c.fetchrow("SELECT * FROM gard_scheduled_posts WHERE id=$1", post_id)
        return dict(row) if row else None


async def cancel_scheduled_post(post_id):
    async with acquire() as c:
        result = await c.execute("""
            UPDATE gard_scheduled_posts SET status='cancelled'
            WHERE id=$1 AND status='scheduled'
        """, post_id)
        return result.endswith("1")


async def claim_due_scheduled_posts():
    async with acquire() as c:
        async with c.transaction():
            rows = await c.fetch("""
                SELECT id FROM gard_scheduled_posts
                WHERE (status='scheduled' AND scheduled_at <= NOW())
                   OR (status='sending' AND (claimed_at IS NULL OR claimed_at < NOW()-INTERVAL '10 minutes'))
                ORDER BY scheduled_at
                FOR UPDATE SKIP LOCKED LIMIT 5
            """)
            ids = [r["id"] for r in rows]
            if not ids:
                return []
            await c.execute("""
                UPDATE gard_scheduled_posts SET status='sending', claimed_at=NOW()
                WHERE id = ANY($1::bigint[])
            """, ids)
            result = await c.fetch("SELECT * FROM gard_scheduled_posts WHERE id = ANY($1::bigint[])", ids)
            return [dict(r) for r in result]


async def finish_scheduled_post(post_id, total, success, failed, error=None):
    async with acquire() as c:
        await c.execute("""
            UPDATE gard_scheduled_posts
            SET status=$2, total=$3, success=$4, failed=$5,
                error=$6, sent_at=NOW(), claimed_at=NULL
            WHERE id=$1
        """, post_id, "sent" if error is None else "failed", total, success, failed, error)
        await c.execute("""
            INSERT INTO gard_broadcasts(total, success, failed)
            VALUES($1, $2, $3)
        """, total, success, failed)


async def get_broadcast_history(limit=10):
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT id, sent_at, total, success, failed
            FROM gard_broadcasts ORDER BY sent_at DESC LIMIT $1
        """, max(1, min(20, int(limit))))
        return [dict(r) for r in rows]


async def get_broadcast_overview():
    return await get_broadcast_stats()


async def get_broadcast_history_item(broadcast_id):
    async with acquire() as c:
        row = await c.fetchrow("""
            SELECT id, sent_at, total, success, failed
            FROM gard_broadcasts WHERE id=$1
        """, broadcast_id)
        return dict(row) if row else None


# Isolated storage for the Request Approval feature.
async def add_request_approval_channel(channel_id, channel_name, invite_link):
    async with acquire() as c:
        async with c.transaction():
            exists = await c.fetchval("SELECT 1 FROM gard_request_approval_channels WHERE channel_id=$1", channel_id)
            if exists:
                return False
            if not await _register_channel_route(c, channel_id, "request_approval"):
                return False
            if not await _register_invite_route(c, invite_link, channel_id, "request_approval"):
                await _refresh_channel_route(c, channel_id)
                return False
            await c.execute("""
                INSERT INTO gard_request_approval_channels(channel_id, channel_name, invite_link)
                VALUES($1, $2, $3)
            """, channel_id, channel_name, invite_link)
            return True


async def get_request_approval_channels():
    async with acquire() as c:
        rows = await c.fetch("SELECT channel_id, channel_name, invite_link, added_at FROM gard_request_approval_channels ORDER BY added_at, channel_id")
        return [dict(row) for row in rows]


async def get_request_approval_channel(channel_id):
    async with acquire() as c:
        row = await c.fetchrow("SELECT channel_id, channel_name, invite_link FROM gard_request_approval_channels WHERE channel_id=$1", channel_id)
        return dict(row) if row else None


async def remove_request_approval_channel(channel_id):
    async with acquire() as c:
        async with c.transaction():
            row = await c.fetchrow("SELECT channel_id, invite_link FROM gard_request_approval_channels WHERE channel_id=$1 FOR UPDATE", channel_id)
            if not row:
                return None
            await c.execute("DELETE FROM gard_request_approval_joins WHERE channel_id=$1", channel_id)
            await c.execute("DELETE FROM gard_request_approval_channels WHERE channel_id=$1", channel_id)
            await _unregister_invite_route(c, row["invite_link"])
            await _refresh_channel_route(c, channel_id)
            return dict(row)


async def record_request_approval_join(channel_id, user_id):
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_request_approval_joins(channel_id, user_id)
            VALUES($1, $2) ON CONFLICT(channel_id, user_id) DO NOTHING
        """, channel_id, user_id)


async def get_request_approval_joined_count(channel_id):
    async with acquire() as c:
        return await c.fetchval("SELECT COUNT(*) FROM gard_request_approval_joins WHERE channel_id=$1", channel_id) or 0


# ISOLATED HOURLY POST STORAGE
async def init_hourly_post_tables():
    async with acquire() as c:
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_hourly_channels (
                channel_id BIGINT PRIMARY KEY,
                channel_name TEXT NOT NULL,
                added_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_hourly_settings (
                channel_id BIGINT PRIMARY KEY REFERENCES gard_hourly_channels(channel_id) ON DELETE CASCADE,
                interval_minutes INTEGER NOT NULL DEFAULT 60,
                interval_enabled BOOLEAN NOT NULL DEFAULT FALSE,
                schedule_times JSONB NOT NULL DEFAULT '[]'::jsonb,
                schedule_enabled BOOLEAN NOT NULL DEFAULT FALSE,
                next_run TIMESTAMPTZ,
                mode TEXT NOT NULL DEFAULT 'auto' CHECK(mode IN ('auto','queue')),
                source_chat BIGINT,
                message_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
                link_buttons JSONB NOT NULL DEFAULT '[]'::jsonb,
                queue_index INTEGER NOT NULL DEFAULT 0
            )
        """)
        await c.execute("ALTER TABLE gard_hourly_settings ADD COLUMN IF NOT EXISTS link_buttons JSONB NOT NULL DEFAULT '[]'::jsonb")
    await init_hourly_post_v2_tables()


async def add_hourly_channel(channel_id, channel_name):
    async with acquire() as c:
        async with c.transaction():
            if not await _register_channel_route(c, channel_id, "hourly_post"):
                return False
            result = await c.execute("""
                INSERT INTO gard_hourly_channels(channel_id, channel_name)
                VALUES($1, $2) ON CONFLICT(channel_id) DO NOTHING
            """, channel_id, channel_name)
            await c.execute("""
                INSERT INTO gard_hourly_settings(channel_id) VALUES($1)
                ON CONFLICT(channel_id) DO NOTHING
            """, channel_id)
            return result.endswith("1")


def _decode_hourly_row(row):
    import json
    data = dict(row)
    for key in ("schedule_times", "message_ids", "link_buttons"):
        if isinstance(data.get(key), str):
            data[key] = json.loads(data[key])
    return data


async def get_hourly_channels():
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT ch.channel_id, ch.channel_name, s.interval_minutes,
                   s.interval_enabled, s.schedule_times, s.schedule_enabled,
                   s.mode, s.message_ids, s.queue_index, s.next_run
            FROM gard_hourly_channels ch
            JOIN gard_hourly_settings s USING(channel_id)
            ORDER BY ch.added_at, ch.channel_id
        """)
        return [_decode_hourly_row(r) for r in rows]


async def remove_hourly_channel(channel_id):
    async with acquire() as c:
        result = await c.execute("DELETE FROM gard_hourly_channels WHERE channel_id=$1", channel_id)
    await release_channel_route(channel_id)
    return result.endswith("1")


async def get_hourly_channel(channel_id):
    async with acquire() as c:
        row = await c.fetchrow("""
            SELECT ch.channel_id, ch.channel_name, s.*
            FROM gard_hourly_channels ch JOIN gard_hourly_settings s USING(channel_id)
            WHERE ch.channel_id=$1
        """, channel_id)
        return _decode_hourly_row(row) if row else None


async def set_hourly_interval(channel_id, minutes):
    async with acquire() as c:
        await c.execute("""
            UPDATE gard_hourly_settings
            SET interval_minutes=$2, next_run=CASE WHEN interval_enabled THEN NOW()+($2 * INTERVAL '1 minute') ELSE next_run END
            WHERE channel_id=$1
        """, channel_id, minutes)


async def toggle_hourly_mode(channel_id, mode, enabled, scheduled_start=None):
    async with acquire() as c:
        if mode == "interval":
            await c.execute("""
                UPDATE gard_hourly_settings SET interval_enabled=$2,
                schedule_enabled=CASE WHEN $2 THEN FALSE ELSE schedule_enabled END,
                next_run=CASE WHEN $2 THEN NOW()+ (interval_minutes * INTERVAL '1 minute') ELSE NULL END
                WHERE channel_id=$1
            """, channel_id, enabled)
        else:
            await c.execute("""
                UPDATE gard_hourly_settings SET schedule_enabled=$2,
                interval_enabled=CASE WHEN $2 THEN FALSE ELSE interval_enabled END,
                next_run=CASE WHEN $2 THEN $3 ELSE NULL END
                WHERE channel_id=$1
            """, channel_id, enabled, scheduled_start)


async def set_hourly_schedule(channel_id, times):
    import json
    async with acquire() as c:
        await c.execute("""
            UPDATE gard_hourly_settings SET schedule_times=$2::jsonb
            WHERE channel_id=$1
        """, channel_id, json.dumps(times))


async def set_hourly_content(channel_id, mode, source_chat, message_ids, link_buttons=None):
    import json
    async with acquire() as c:
        await c.execute("""
            UPDATE gard_hourly_settings
            SET mode=$2, source_chat=$3, message_ids=$4::jsonb, link_buttons=$5::jsonb, queue_index=0
            WHERE channel_id=$1
        """, channel_id, mode, source_chat, json.dumps(message_ids), json.dumps(link_buttons or []))


async def get_due_hourly_channels():
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT ch.channel_id, ch.channel_name, s.*
            FROM gard_hourly_channels ch
            JOIN gard_hourly_settings s USING(channel_id)
            WHERE (s.interval_enabled OR s.schedule_enabled)
              AND s.next_run IS NOT NULL AND s.next_run <= NOW()
              AND jsonb_array_length(s.message_ids) > 0
            ORDER BY s.next_run
            FOR UPDATE OF s SKIP LOCKED
        """)
        return [_decode_hourly_row(r) for r in rows]


async def advance_hourly_channel(channel_id, next_run, queue_index=None, disable=False):
    async with acquire() as c:
        await c.execute("""
            UPDATE gard_hourly_settings SET
                next_run=$2,
                queue_index=COALESCE($3, queue_index),
                interval_enabled=CASE WHEN $4 THEN FALSE ELSE interval_enabled END,
                schedule_enabled=CASE WHEN $4 THEN FALSE ELSE schedule_enabled END
            WHERE channel_id=$1
        """, channel_id, next_run, queue_index, disable)


# HOURLY POST — isolated per-channel storage

# HOURLY POST V2 — independent Interval and Schedule services.
async def init_hourly_post_v2_tables():
    async with acquire() as c:
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_hourly_features (
                feature TEXT PRIMARY KEY CHECK (feature IN ('interval', 'schedule')),
                enabled BOOLEAN NOT NULL DEFAULT FALSE,
                paused_at TIMESTAMPTZ
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_hourly_feature_channels (
                feature TEXT NOT NULL REFERENCES gard_hourly_features(feature) ON DELETE CASCADE,
                channel_id BIGINT NOT NULL,
                channel_name TEXT NOT NULL,
                added_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (feature, channel_id)
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_hourly_posts (
                post_id BIGSERIAL PRIMARY KEY,
                feature TEXT NOT NULL CHECK (feature IN ('interval', 'schedule')),
                channel_id BIGINT NOT NULL,
                source_chat BIGINT NOT NULL,
                message_ids JSONB NOT NULL,
                link_buttons JSONB NOT NULL DEFAULT '[]'::jsonb,
                interval_minutes INTEGER,
                scheduled_at TIMESTAMPTZ,
                next_run TIMESTAMPTZ,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'stopped', 'sent')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                claimed_at TIMESTAMPTZ,
                delivery_cycle TIMESTAMPTZ
            )
        """)
        await c.execute("ALTER TABLE gard_hourly_posts ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ")
        await c.execute("ALTER TABLE gard_hourly_posts ADD COLUMN IF NOT EXISTS delivery_cycle TIMESTAMPTZ")
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_hourly_delivery_log (
                post_id BIGINT NOT NULL REFERENCES gard_hourly_posts(post_id) ON DELETE CASCADE,
                cycle_key TIMESTAMPTZ NOT NULL,
                message_index INTEGER NOT NULL,
                delivered_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY(post_id, cycle_key, message_index)
            )
        """)
        await c.execute("""
            CREATE INDEX IF NOT EXISTS gard_hourly_posts_due_idx
            ON gard_hourly_posts(feature, status, next_run)
        """)
        await c.execute("ALTER TABLE gard_hourly_features ALTER COLUMN paused_at SET DEFAULT NOW()")
        await c.execute("""
            INSERT INTO gard_hourly_features(feature) VALUES ('interval'), ('schedule')
            ON CONFLICT(feature) DO NOTHING
        """)
        await c.execute("""
            UPDATE gard_hourly_features SET paused_at=NOW()
            WHERE enabled=FALSE AND paused_at IS NULL
        """)


async def get_hourly_feature_state(feature):
    async with acquire() as c:
        row = await c.fetchrow(
            "SELECT feature, enabled, paused_at FROM gard_hourly_features WHERE feature=$1",
            feature
        )
        return dict(row) if row else {"feature": feature, "enabled": False, "paused_at": None}


async def toggle_hourly_feature(feature, enabled):
    async with acquire() as c:
        async with c.transaction():
            if enabled:
                await c.execute("""
                    UPDATE gard_hourly_posts p
                    SET next_run = p.next_run + (NOW() - GREATEST(f.paused_at, p.created_at))
                    FROM gard_hourly_features f
                    WHERE p.feature=$1 AND p.status='active'
                      AND p.next_run IS NOT NULL AND f.feature=$1
                      AND f.paused_at IS NOT NULL
                """, feature)
                await c.execute("""
                    UPDATE gard_hourly_features
                    SET enabled=TRUE, paused_at=NULL WHERE feature=$1
                """, feature)
            else:
                await c.execute("""
                    UPDATE gard_hourly_features
                    SET enabled=FALSE, paused_at=COALESCE(paused_at, NOW())
                    WHERE feature=$1
                """, feature)


async def get_hourly_feature_channels(feature):
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT feature, channel_id, channel_name, added_at
            FROM gard_hourly_feature_channels
            WHERE feature=$1 ORDER BY added_at, channel_id
        """, feature)
        return [dict(row) for row in rows]


async def add_hourly_feature_channel(feature, channel_id, channel_name):
    async with acquire() as c:
        async with c.transaction():
            if not await _register_channel_route(c, channel_id, "hourly_post"):
                return False
            await c.execute(
                "INSERT INTO gard_hourly_features(feature) VALUES($1) ON CONFLICT DO NOTHING",
                feature
            )
            result = await c.execute("""
                INSERT INTO gard_hourly_feature_channels(feature, channel_id, channel_name)
                VALUES($1, $2, $3) ON CONFLICT(feature, channel_id) DO NOTHING
            """, feature, channel_id, channel_name)
            return result.endswith("1")


async def remove_hourly_feature_channel(feature, channel_id):
    async with acquire() as c:
        async with c.transaction():
            await c.execute(
                "DELETE FROM gard_hourly_posts WHERE feature=$1 AND channel_id=$2",
                feature, channel_id
            )
            result = await c.execute("""
                DELETE FROM gard_hourly_feature_channels
                WHERE feature=$1 AND channel_id=$2
            """, feature, channel_id)
    await release_channel_route(channel_id)
    return result.endswith("1")


async def create_hourly_post(feature, channel_id, source_chat, message_ids,
                             link_buttons, interval_minutes=None, scheduled_at=None):
    import json
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    first_run = (
        scheduled_at if feature == "schedule"
        else datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(minutes=interval_minutes)
    )
    async with acquire() as c:
        row = await c.fetchrow("""
            INSERT INTO gard_hourly_posts(
                feature, channel_id, source_chat, message_ids, link_buttons,
                interval_minutes, scheduled_at, next_run, status
            )
            VALUES($1, $2, $3, $4::jsonb, $5::jsonb, $6, $7, $8, 'active')
            RETURNING post_id
        """, feature, channel_id, source_chat, json.dumps(message_ids),
             json.dumps(link_buttons or []), interval_minutes, scheduled_at, first_run)
        return int(row["post_id"])


async def get_hourly_feature_posts(feature, channel_id):
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT * FROM gard_hourly_posts
            WHERE feature=$1 AND channel_id=$2
            ORDER BY created_at DESC, post_id DESC
        """, feature, channel_id)
        return [_decode_hourly_v2_post(row) for row in rows]


async def claim_due_hourly_posts():
    """Atomically claim due jobs so two workers cannot deliver the same post."""
    async with acquire() as c:
        async with c.transaction():
            rows = await c.fetch("""
                SELECT p.post_id
                FROM gard_hourly_posts p
                JOIN gard_hourly_features f ON f.feature=p.feature
                WHERE f.enabled=TRUE AND p.status='active'
                  AND p.next_run IS NOT NULL AND p.next_run <= NOW()
                  AND (p.claimed_at IS NULL OR p.claimed_at < NOW()-INTERVAL '10 minutes')
                ORDER BY p.next_run, p.post_id
                FOR UPDATE OF p SKIP LOCKED LIMIT 25
            """)
            ids = [row["post_id"] for row in rows]
            if not ids:
                return []
            await c.execute("""
                UPDATE gard_hourly_posts
                SET claimed_at=NOW(), delivery_cycle=COALESCE(delivery_cycle, next_run)
                WHERE post_id=ANY($1::bigint[])
            """, ids)
            claimed = await c.fetch(
                "SELECT * FROM gard_hourly_posts WHERE post_id=ANY($1::bigint[]) ORDER BY next_run, post_id",
                ids
            )
            return [_decode_hourly_v2_post(row) for row in claimed]


async def get_hourly_delivered_indexes(post_id, cycle_key):
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT message_index FROM gard_hourly_delivery_log
            WHERE post_id=$1 AND cycle_key=$2
        """, int(post_id), cycle_key)
        return {int(row["message_index"]) for row in rows}


async def mark_hourly_message_delivered(post_id, cycle_key, message_index):
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_hourly_delivery_log(post_id, cycle_key, message_index)
            VALUES($1, $2, $3) ON CONFLICT(post_id, cycle_key, message_index) DO NOTHING
        """, int(post_id), cycle_key, int(message_index))


async def finish_hourly_post(post_id, next_run=None, complete=False):
    async with acquire() as c:
        if next_run is None:
            await c.execute("""
                UPDATE gard_hourly_posts
                SET status='sent', next_run=NULL, claimed_at=NULL, delivery_cycle=NULL
                WHERE post_id=$1 AND status='active'
            """, post_id)
        elif complete:
            await c.execute("""
                UPDATE gard_hourly_posts
                SET next_run=$2, claimed_at=NULL, delivery_cycle=NULL
                WHERE post_id=$1 AND status='active'
            """, post_id, next_run)
        else:
            # Retry the same cycle; receipts prevent already-copied messages
            # from being sent again after a partial delivery.
            await c.execute("""
                UPDATE gard_hourly_posts
                SET next_run=$2, claimed_at=NULL
                WHERE post_id=$1 AND status='active'
            """, post_id, next_run)


async def set_hourly_post_status(post_id, status):
    async with acquire() as c:
        row = await c.fetchrow("""
            UPDATE gard_hourly_posts
            SET status=$2,
                claimed_at=NULL,
                delivery_cycle=NULL,
                next_run=CASE
                    WHEN $2='stopped' THEN NULL
                    WHEN feature='interval' THEN NOW() + (interval_minutes * INTERVAL '1 minute')
                    WHEN scheduled_at > NOW() THEN scheduled_at
                    ELSE NOW() + INTERVAL '1 minute'
                END
            WHERE post_id=$1 AND status <> 'sent'
            RETURNING post_id
        """, post_id, status)
        return bool(row)


# OWNER ACCESS, AUDIENCE ROUTING, AND CROSS-TENANT ISOLATION
async def init_access_tables():
    async with tenant_context(None, None):
        async with acquire() as c:
            await c.execute("""
                CREATE TABLE IF NOT EXISTS public.gard_admin_access (
                    user_id BIGINT PRIMARY KEY,
                    username TEXT,
                    first_name TEXT,
                    active BOOLEAN NOT NULL DEFAULT TRUE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            await c.execute("""
                CREATE TABLE IF NOT EXISTS public.gard_owner_share_tokens (
                    owner_id BIGINT PRIMARY KEY,
                    token TEXT NOT NULL UNIQUE,
                    active BOOLEAN NOT NULL DEFAULT TRUE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            await c.execute("""
                CREATE TABLE IF NOT EXISTS public.gard_audience_routes (
                    user_id BIGINT PRIMARY KEY,
                    owner_id BIGINT NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            await c.execute("""
                CREATE TABLE IF NOT EXISTS public.gard_audience_owners (
                    user_id BIGINT NOT NULL,
                    owner_id BIGINT NOT NULL,
                    first_seen TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    last_seen TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY(user_id, owner_id)
                )
            """)
            await c.execute("""
                CREATE TABLE IF NOT EXISTS public.gard_message_routes (
                    chat_id BIGINT NOT NULL,
                    message_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    owner_id BIGINT NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY(chat_id, message_id)
                )
            """)
            await c.execute("""
                CREATE TABLE IF NOT EXISTS public.gard_channel_routes (
                    channel_id BIGINT PRIMARY KEY,
                    owner_id BIGINT NOT NULL,
                    route_kind TEXT NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            await c.execute("""
                CREATE TABLE IF NOT EXISTS public.gard_invite_routes (
                    invite_link TEXT PRIMARY KEY,
                    owner_id BIGINT NOT NULL,
                    channel_id BIGINT NOT NULL,
                    route_kind TEXT NOT NULL,
                    audience_user_id BIGINT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            await c.execute("CREATE INDEX IF NOT EXISTS gard_audience_routes_owner_idx ON public.gard_audience_routes(owner_id)")
            await c.execute("CREATE INDEX IF NOT EXISTS gard_audience_owners_owner_idx ON public.gard_audience_owners(owner_id)")
            await c.execute("CREATE INDEX IF NOT EXISTS gard_invite_routes_owner_idx ON public.gard_invite_routes(owner_id, channel_id)")


async def ensure_owner_share_token(owner_id, token):
    async with tenant_context(None, None):
        async with acquire() as c:
            await c.execute("""
                INSERT INTO public.gard_owner_share_tokens(owner_id, token, active)
                VALUES($1, $2, TRUE)
                ON CONFLICT(owner_id) DO UPDATE SET active=TRUE
            """, int(owner_id), token)
            return await c.fetchval(
                "SELECT token FROM public.gard_owner_share_tokens WHERE owner_id=$1 AND active=TRUE",
                int(owner_id)
            )


async def add_admin_access(user_id, username, first_name, token):
    async with tenant_context(None, None):
        async with acquire() as c:
            async with c.transaction():
                await c.execute("""
                    INSERT INTO public.gard_admin_access(user_id, username, first_name, active)
                    VALUES($1, $2, $3, TRUE)
                    ON CONFLICT(user_id) DO UPDATE SET
                        username=EXCLUDED.username, first_name=EXCLUDED.first_name,
                        active=TRUE, updated_at=NOW()
                """, int(user_id), username, first_name)
                await c.execute("""
                    INSERT INTO public.gard_owner_share_tokens(owner_id, token, active)
                    VALUES($1, $2, TRUE)
                    ON CONFLICT(owner_id) DO UPDATE SET active=TRUE
                """, int(user_id), token)
                return True


async def deactivate_admin_access(user_id):
    async with tenant_context(None, None):
        async with acquire() as c:
            async with c.transaction():
                result = await c.execute(
                    "UPDATE public.gard_admin_access SET active=FALSE, updated_at=NOW() WHERE user_id=$1",
                    int(user_id)
                )
                await c.execute(
                    "UPDATE public.gard_owner_share_tokens SET active=FALSE WHERE owner_id=$1",
                    int(user_id)
                )
                return result.endswith("1")


async def deactivate_all_admin_access(main_owner_id):
    """Disable all legacy New User access without deleting their saved data."""
    main_owner_id = int(main_owner_id)
    async with tenant_context(None, None):
        async with acquire() as c:
            async with c.transaction():
                await c.execute("""
                    UPDATE public.gard_admin_access
                    SET active=FALSE, updated_at=NOW()
                    WHERE user_id <> $1
                """, main_owner_id)
                await c.execute("""
                    UPDATE public.gard_owner_share_tokens
                    SET active=FALSE
                    WHERE owner_id <> $1
                """, main_owner_id)
                await c.execute("""
                    DELETE FROM public.gard_audience_routes
                    WHERE owner_id <> $1
                """, main_owner_id)
                # These are routing indexes, not workspace data. Remove disabled
                # tenants' indexes so their old channels cannot block this owner's setup.
                for table in (
                    "gard_message_routes",
                    "gard_invite_routes",
                    "gard_channel_routes",
                ):
                    await c.execute(
                        f"DELETE FROM public.{table} WHERE owner_id <> $1",
                        main_owner_id
                    )


async def is_admin_access(user_id):
    async with tenant_context(None, None):
        async with acquire() as c:
            return bool(await c.fetchval(
                "SELECT 1 FROM public.gard_admin_access WHERE user_id=$1 AND active=TRUE",
                int(user_id)
            ))


async def get_admin_access_users():
    async with tenant_context(None, None):
        async with acquire() as c:
            rows = await c.fetch("""
                SELECT a.user_id, a.username, a.first_name, a.active,
                       t.token, t.active AS link_active
                FROM public.gard_admin_access a
                LEFT JOIN public.gard_owner_share_tokens t ON t.owner_id=a.user_id
                ORDER BY a.created_at, a.user_id
            """)
            return [dict(row) for row in rows]


async def get_active_admin_ids():
    async with tenant_context(None, None):
        async with acquire() as c:
            rows = await c.fetch("SELECT user_id FROM public.gard_admin_access WHERE active=TRUE ORDER BY user_id")
            return [int(row["user_id"]) for row in rows]


async def get_all_admin_ids():
    async with tenant_context(None, None):
        async with acquire() as c:
            rows = await c.fetch("SELECT user_id FROM public.gard_admin_access ORDER BY user_id")
            return [int(row["user_id"]) for row in rows]


async def get_owner_for_share_token(token):
    if not token:
        return None
    async with tenant_context(None, None):
        async with acquire() as c:
            value = await c.fetchval(
                "SELECT owner_id FROM public.gard_owner_share_tokens WHERE token=$1 AND active=TRUE",
                str(token)
            )
            return int(value) if value is not None else None


async def get_owner_share_token(owner_id):
    async with tenant_context(None, None):
        async with acquire() as c:
            return await c.fetchval(
                "SELECT token FROM public.gard_owner_share_tokens WHERE owner_id=$1 AND active=TRUE",
                int(owner_id)
            )


async def set_audience_route(user_id, owner_id):
    async with tenant_context(None, None):
        async with acquire() as c:
            async with c.transaction():
                await c.execute("""
                    INSERT INTO public.gard_audience_routes(user_id, owner_id)
                    VALUES($1, $2)
                    ON CONFLICT(user_id) DO UPDATE SET owner_id=EXCLUDED.owner_id, updated_at=NOW()
                """, int(user_id), int(owner_id))
                await c.execute("""
                    INSERT INTO public.gard_audience_owners(user_id, owner_id)
                    VALUES($1, $2)
                    ON CONFLICT(user_id, owner_id) DO UPDATE SET last_seen=NOW()
                """, int(user_id), int(owner_id))


async def get_audience_route(user_id):
    async with tenant_context(None, None):
        async with acquire() as c:
            value = await c.fetchval("""
                SELECT r.owner_id
                FROM public.gard_audience_routes r
                JOIN public.gard_owner_share_tokens t ON t.owner_id=r.owner_id AND t.active=TRUE
                WHERE r.user_id=$1
            """, int(user_id))
            return int(value) if value is not None else None


async def _register_channel_route(conn, channel_id, route_kind):
    owner_id = current_data_owner_id()
    if owner_id is None:
        raise RuntimeError("Owner context is required to register a channel.")
    await conn.execute("""
        INSERT INTO public.gard_channel_routes(channel_id, owner_id, route_kind)
        VALUES($1, $2, $3) ON CONFLICT(channel_id) DO NOTHING
    """, int(channel_id), int(owner_id), str(route_kind))
    saved_owner = await conn.fetchval(
        "SELECT owner_id FROM public.gard_channel_routes WHERE channel_id=$1",
        int(channel_id)
    )
    return saved_owner is not None and int(saved_owner) == int(owner_id)


async def _register_invite_route(conn, invite_link, channel_id, route_kind, audience_user_id=None):
    owner_id = current_data_owner_id()
    if owner_id is None:
        raise RuntimeError("Owner context is required to register an invite link.")
    await conn.execute("""
        INSERT INTO public.gard_invite_routes(invite_link, owner_id, channel_id, route_kind, audience_user_id)
        VALUES($1, $2, $3, $4, $5) ON CONFLICT(invite_link) DO NOTHING
    """, str(invite_link), int(owner_id), int(channel_id), str(route_kind),
         int(audience_user_id) if audience_user_id is not None else None)
    saved_owner = await conn.fetchval(
        "SELECT owner_id FROM public.gard_invite_routes WHERE invite_link=$1",
        str(invite_link)
    )
    return saved_owner is not None and int(saved_owner) == int(owner_id)


async def _unregister_invite_route(conn, invite_link):
    owner_id = current_data_owner_id()
    if owner_id is not None:
        await conn.execute(
            "DELETE FROM public.gard_invite_routes WHERE invite_link=$1 AND owner_id=$2",
            str(invite_link), int(owner_id)
        )


async def _refresh_channel_route(conn, channel_id):
    owner_id = current_data_owner_id()
    if owner_id is None:
        return
    exists = await conn.fetchval("""
        SELECT EXISTS (
            SELECT 1 FROM gard_channels WHERE channel_id=$1
            UNION ALL
            SELECT 1 FROM gard_target_channels WHERE channel_id=$1
            UNION ALL
            SELECT 1 FROM gard_request_approval_channels WHERE channel_id=$1
            UNION ALL
            SELECT 1 FROM gard_hourly_channels WHERE channel_id=$1
            UNION ALL
            SELECT 1 FROM gard_hourly_feature_channels WHERE channel_id=$1
            UNION ALL
            SELECT 1 FROM gard_link_rotate_channels WHERE channel_id=$1
            UNION ALL
            SELECT 1 FROM gard_settings WHERE key='main_channel_id' AND value=$1::text
        )
    """, int(channel_id))
    if not exists:
        await conn.execute(
            "DELETE FROM public.gard_channel_routes WHERE channel_id=$1 AND owner_id=$2",
            int(channel_id), int(owner_id)
        )


async def is_channel_route_available(channel_id):
    owner_id = current_data_owner_id()
    async with tenant_context(None, None):
        async with acquire() as c:
            saved_owner = await c.fetchval(
                "SELECT owner_id FROM public.gard_channel_routes WHERE channel_id=$1",
                int(channel_id)
            )
    return saved_owner is None or (owner_id is not None and int(saved_owner) == int(owner_id))


async def claim_channel_route(channel_id, route_kind):
    async with acquire() as c:
        return await _register_channel_route(c, channel_id, route_kind)


async def release_channel_route(channel_id):
    async with acquire() as c:
        await _refresh_channel_route(c, channel_id)


async def get_owner_for_channel(channel_id):
    async with tenant_context(None, None):
        async with acquire() as c:
            value = await c.fetchval("""
                SELECT r.owner_id
                FROM public.gard_channel_routes r
                JOIN public.gard_owner_share_tokens t ON t.owner_id=r.owner_id AND t.active=TRUE
                WHERE r.channel_id=$1
            """, int(channel_id))
            return int(value) if value is not None else None


async def get_owner_for_message(chat_id, message_id, user_id=None):
    async with tenant_context(None, None):
        async with acquire() as c:
            value = await c.fetchval("""
                SELECT owner_id FROM public.gard_message_routes
                WHERE chat_id=$1 AND message_id=$2
            """, int(chat_id), int(message_id))
            return int(value) if value is not None else None


async def is_owner_link_active(owner_id):
    async with tenant_context(None, None):
        async with acquire() as c:
            return bool(await c.fetchval(
                "SELECT 1 FROM public.gard_owner_share_tokens WHERE owner_id=$1 AND active=TRUE",
                int(owner_id)
            ))


async def get_owner_for_invite(invite_link):
    if not invite_link:
        return None
    async with tenant_context(None, None):
        async with acquire() as c:
            value = await c.fetchval("""
                SELECT r.owner_id
                FROM public.gard_invite_routes r
                JOIN public.gard_owner_share_tokens t ON t.owner_id=r.owner_id AND t.active=TRUE
                WHERE r.invite_link=$1
            """, str(invite_link))
            return int(value) if value is not None else None


async def rebuild_owner_routes(owner_id, tenant_id=None):
    """Backfill exclusive channel and invite routing for the existing owner schema."""
    owner_id = int(owner_id)
    async with tenant_context(tenant_id, owner_id):
        async with acquire() as c:
            async with c.transaction():
                channels = await c.fetch("""
                    SELECT channel_id, route_kind FROM (
                        SELECT channel_id, channel_type AS route_kind FROM gard_channels
                        UNION
                        SELECT channel_id, 'target' AS route_kind FROM gard_target_channels
                        UNION
                        SELECT channel_id, 'request_approval' AS route_kind FROM gard_request_approval_channels
                        UNION
                        SELECT channel_id, 'hourly_post' AS route_kind FROM gard_hourly_channels
                        UNION
                        SELECT channel_id, 'hourly_post' AS route_kind FROM gard_hourly_feature_channels
                        UNION
                        SELECT channel_id, 'link_rotate' AS route_kind FROM gard_link_rotate_channels
                    ) configured
                """)
                main_channel_value = await c.fetchval(
                    "SELECT value FROM gard_settings WHERE key='main_channel_id'"
                )
                if main_channel_value:
                    try:
                        channels.append({"channel_id": int(main_channel_value), "route_kind": "main"})
                    except (TypeError, ValueError):
                        raise RuntimeError("Saved Main Channel ID is invalid; fix it before starting GarD.")

                invites = await c.fetch("""
                    SELECT channel_id, invite_link, route_kind, audience_user_id FROM (
                        SELECT channel_id, invite_link, channel_type AS route_kind,
                               NULL::bigint AS audience_user_id FROM gard_channels
                        UNION
                        SELECT channel_id, invite_link, 'request_approval' AS route_kind,
                               NULL::bigint AS audience_user_id FROM gard_request_approval_channels
                        UNION
                        SELECT channel_id, invite_link, 'target_invite' AS route_kind,
                               user_id AS audience_user_id FROM gard_target_invites
                        UNION
                        SELECT channel_id, invite_link, 'main_invite' AS route_kind,
                               user_id AS audience_user_id FROM gard_main_invites
                    ) configured
                """)
                messages = await c.fetch(
                    "SELECT user_id, chat_id, message_id FROM gard_user_posts"
                )

                await c.execute("DELETE FROM public.gard_channel_routes WHERE owner_id=$1", owner_id)
                await c.execute("DELETE FROM public.gard_invite_routes WHERE owner_id=$1", owner_id)

                for item in channels:
                    await c.execute("""
                        INSERT INTO public.gard_channel_routes(channel_id, owner_id, route_kind)
                        VALUES($1, $2, $3) ON CONFLICT(channel_id) DO NOTHING
                    """, item["channel_id"], owner_id, item["route_kind"])
                    saved_owner = await c.fetchval(
                        "SELECT owner_id FROM public.gard_channel_routes WHERE channel_id=$1",
                        item["channel_id"]
                    )
                    if saved_owner is None or int(saved_owner) != owner_id:
                        raise RuntimeError(
                            f"Channel {item['channel_id']} is configured by more than one GarD owner. "
                            "Resolve the duplicate channel assignment before starting the bot."
                        )

                for item in invites:
                    await c.execute("""
                        INSERT INTO public.gard_invite_routes(
                            invite_link, owner_id, channel_id, route_kind, audience_user_id
                        ) VALUES($1, $2, $3, $4, $5)
                        ON CONFLICT(invite_link) DO NOTHING
                    """, item["invite_link"], owner_id, item["channel_id"],
                         item["route_kind"], item["audience_user_id"])
                    saved_owner = await c.fetchval(
                        "SELECT owner_id FROM public.gard_invite_routes WHERE invite_link=$1",
                        item["invite_link"]
                    )
                    if saved_owner is None or int(saved_owner) != owner_id:
                        raise RuntimeError(
                            "An invite link is configured in more than one GarD workspace. "
                            "Resolve the duplicate invite link before starting the bot."
                        )

                for item in messages:
                    await c.execute("""
                        INSERT INTO public.gard_message_routes(chat_id, message_id, user_id, owner_id)
                        VALUES($1, $2, $3, $4)
                        ON CONFLICT(chat_id, message_id) DO NOTHING
                    """, item["chat_id"], item["message_id"], item["user_id"], owner_id)
                    saved_owner = await c.fetchval(
                        "SELECT owner_id FROM public.gard_message_routes WHERE chat_id=$1 AND message_id=$2",
                        item["chat_id"], item["message_id"]
                    )
                    if saved_owner is None or int(saved_owner) != owner_id:
                        raise RuntimeError(
                            "Telegram message {} is mapped to multiple workspaces.".format(item["message_id"])
                        )


async def get_all_started_user_ids():
    """Return only the personal Main Owner audience for broadcasts."""
    main_owner_id = current_data_owner_id()
    if main_owner_id is None or current_tenant_id() is not None or current_owner_id() != main_owner_id:
        raise PermissionError("Only the Main Owner can broadcast to the personal audience.")
    async with tenant_context(None, main_owner_id):
        async with acquire() as c:
            rows = await c.fetch("""
                SELECT user_id FROM gard_users
                WHERE started_bot=TRUE AND is_blocked=FALSE AND user_id <> $1
                ORDER BY user_id
            """, int(main_owner_id))
            return [int(row["user_id"]) for row in rows]


async def mark_user_blocked_for_all(user_id):
    """Mark a blocked recipient only in the Main Owner audience records."""
    main_owner_id = current_data_owner_id()
    if main_owner_id is None or current_tenant_id() is not None or current_owner_id() != main_owner_id:
        raise PermissionError("Only the Main Owner can update audience status.")
    async with tenant_context(None, main_owner_id):
        async with acquire() as c:
            await c.execute(
                "UPDATE gard_users SET is_blocked=TRUE WHERE user_id=$1",
                int(user_id)
            )


async def get_all_audience_users():
    """Return audience records from the personal Main Owner workspace only."""
    main_owner_id = current_data_owner_id()
    if main_owner_id is None or current_tenant_id() is not None or current_owner_id() != main_owner_id:
        raise PermissionError("Only the Main Owner can inspect the personal audience.")
    async with tenant_context(None, main_owner_id):
        async with acquire() as c:
            rows = await c.fetch("""
                SELECT user_id, username, first_name, joined_at, last_seen, is_blocked, started_bot
                FROM gard_users WHERE user_id <> $1
                ORDER BY joined_at DESC, user_id DESC
            """, int(main_owner_id))
            result = [dict(row) for row in rows]
            for item in result:
                item["owner_id"] = main_owner_id
            return result


async def get_audience_user_page(page=1, page_size=10):
    main_owner_id = current_data_owner_id()
    if main_owner_id is None or current_tenant_id() is not None or current_owner_id() != main_owner_id:
        raise PermissionError("Only the Main Owner can inspect the personal audience.")
    page = max(1, int(page))
    page_size = max(1, min(50, int(page_size)))
    offset = (page - 1) * page_size
    async with tenant_context(None, main_owner_id):
        async with acquire() as c:
            total = int(await c.fetchval(
                "SELECT COUNT(*) FROM gard_users WHERE user_id <> $1",
                int(main_owner_id)
            ) or 0)
            rows = await c.fetch("""
                SELECT user_id, username, first_name, joined_at, last_seen,
                       is_blocked, started_bot
                FROM gard_users WHERE user_id <> $1
                ORDER BY joined_at DESC, user_id DESC
                LIMIT $2 OFFSET $3
            """, int(main_owner_id), page_size, offset)
            pages = max(1, (total + page_size - 1) // page_size)
            return {
                "total": total, "page": min(page, pages),
                "pages": pages, "users": [dict(row) for row in rows]
            }


async def get_owner_workspace_snapshot(owner_id):
    main_owner_id = current_data_owner_id()
    if main_owner_id is None or current_tenant_id() is not None or current_owner_id() != main_owner_id:
        raise PermissionError("Only the Main Owner can inspect workspace settings.")
    owner_id = int(owner_id)
    if owner_id != main_owner_id and owner_id not in await get_all_admin_ids():
        return None
    tenant_id = None if owner_id == main_owner_id else owner_id
    async with tenant_context(tenant_id, owner_id):
        async with acquire() as c:
            force_channels = await c.fetch("""
                SELECT channel_id, channel_name, invite_link
                FROM gard_channels WHERE channel_type='force'
                ORDER BY position, channel_id
            """)
            request_channels = await c.fetch("""
                SELECT channel_id, channel_name, invite_link
                FROM gard_request_approval_channels ORDER BY added_at, channel_id
            """)
            link_channels = await c.fetch("""
                SELECT channel_id, channel_name, channel_type, current_invite_link
                FROM gard_link_rotate_channels ORDER BY added_at, channel_id
            """)
            hourly_channels = await c.fetch("""
                SELECT DISTINCT channel_id, channel_name
                FROM (
                    SELECT channel_id, channel_name FROM gard_hourly_channels
                    UNION
                    SELECT channel_id, channel_name FROM gard_hourly_feature_channels
                ) channels ORDER BY channel_id
            """)
            settings_rows = await c.fetch("SELECT key, value FROM gard_settings ORDER BY key")
            audience_count = await c.fetchval(
                "SELECT COUNT(*) FROM gard_users WHERE user_id <> $1",
                owner_id
            )
            hourly_post_count = await c.fetchval("SELECT COUNT(*) FROM gard_hourly_posts")
            link_post_count = await c.fetchval("SELECT COUNT(*) FROM gard_link_rotate_posts")
            request_count = await c.fetchval("SELECT COUNT(*) FROM gard_requests")
            return {
                "owner_id": owner_id,
                "audience_count": int(audience_count or 0),
                "force_channels": [dict(row) for row in force_channels],
                "request_channels": [dict(row) for row in request_channels],
                "link_channels": [dict(row) for row in link_channels],
                "hourly_channels": [dict(row) for row in hourly_channels],
                "settings": {row["key"]: row["value"] for row in settings_rows},
                "hourly_post_count": int(hourly_post_count or 0),
                "link_post_count": int(link_post_count or 0),
                "request_count": int(request_count or 0),
            }


async def get_audience_user_for_owner(owner_id, user_id):
    main_owner_id = current_data_owner_id()
    if main_owner_id is None or current_tenant_id() is not None or current_owner_id() != main_owner_id:
        raise PermissionError("Only the Main Owner can inspect another owner's audience.")
    tenant_id = None if int(owner_id) == main_owner_id else int(owner_id)
    async with tenant_context(tenant_id, int(owner_id)):
        return await get_user(int(user_id))

            ON CONFLICT(channel_id) DO NOTHING
        """)

        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_request_approval_channels (
                channel_id BIGINT PRIMARY KEY,
                channel_name TEXT NOT NULL,
                invite_link TEXT NOT NULL,
                added_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_request_approval_joins (
                channel_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY(channel_id, user_id)
            )
        """)
        await c.execute("ALTER TABLE gard_main_invites ADD COLUMN IF NOT EXISTS invite_mode TEXT NOT NULL DEFAULT 'legacy'")
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_scheduled_posts (
                id BIGSERIAL PRIMARY KEY,
                source_chat BIGINT NOT NULL,
                source_message BIGINT NOT NULL,
                links JSONB NOT NULL DEFAULT '[]'::jsonb,
                scheduled_at TIMESTAMPTZ NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled'
                    CHECK(status IN ('scheduled','sending','sent','cancelled','failed')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                sent_at TIMESTAMPTZ,
                total INTEGER NOT NULL DEFAULT 0,
                success INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0,
                error TEXT
            )
        """)

    await init_hourly_post_tables()

async def close_db():
    global _pool
    if _pool:
        await _pool.close()
        _pool = None


async def save_user(user_id, username=None, first_name=None, started=False):
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_users(user_id, username, first_name, started_bot)
            VALUES($1, $2, $3, $4)
            ON CONFLICT(user_id) DO UPDATE SET
                username=EXCLUDED.username,
                first_name=EXCLUDED.first_name,
                last_seen=NOW(),
                is_blocked=FALSE,
                started_bot=gard_users.started_bot OR EXCLUDED.started_bot
        """, user_id, username, first_name, bool(started))


async def get_user_stats():
    async with acquire() as c:
        r = await c.fetchrow("""
            SELECT COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE is_blocked=FALSE) AS active,
                   COUNT(*) FILTER (WHERE is_blocked=TRUE) AS blocked,
                   COUNT(*) FILTER (WHERE joined_at >= NOW()-INTERVAL '24 hours') AS new_24h
            FROM gard_users
            WHERE ($1::bigint IS NULL OR user_id <> $1)
        """, current_owner_id())
        return dict(r)


async def get_all_user_ids():
    async with acquire() as c:
        rows = await c.fetch("SELECT user_id FROM gard_users ORDER BY joined_at, user_id")
        return [r["user_id"] for r in rows]


async def get_started_user_ids():
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT user_id FROM gard_users
            WHERE started_bot=TRUE AND is_blocked=FALSE
              AND ($1::bigint IS NULL OR user_id <> $1)
            ORDER BY joined_at,user_id
        """, current_owner_id())
        return [r["user_id"] for r in rows]


async def mark_user_blocked(user_id):
    async with acquire() as c:
        await c.execute("UPDATE gard_users SET is_blocked=TRUE WHERE user_id=$1", user_id)


async def get_force_channels():
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT channel_id, channel_name, invite_link, position
            FROM gard_channels WHERE channel_type='force' ORDER BY position
        """)
        return [dict(r) for r in rows]


async def add_force_channel(channel_id, channel_name, invite_link):
    async with acquire() as c:
        async with c.transaction():
            count = await c.fetchval("SELECT COUNT(*) FROM gard_channels WHERE channel_type='force'")
            if count >= 4:
                return False, "Maximum 4 force channels allowed."
            exists = await c.fetchval("SELECT 1 FROM gard_channels WHERE channel_id=$1", channel_id)
            if exists:
                return False, "This channel is already configured."
            if not await _register_channel_route(c, channel_id, "force"):
                return False, "This channel is already assigned to another GarD user."
            if not await _register_invite_route(c, invite_link, channel_id, "force"):
                await _refresh_channel_route(c, channel_id)
                return False, "This invite link is already assigned to another GarD user."
            await c.execute("""
                INSERT INTO gard_channels(channel_id, channel_name, invite_link, channel_type, position)
                VALUES($1, $2, $3, 'force', $4)
            """, channel_id, channel_name, invite_link, count + 1)
        return True, "Channel added successfully."


async def update_force_channel(channel_id, channel_name, invite_link):
    async with acquire() as c:
        async with c.transaction():
            old_link = await c.fetchval(
                "SELECT invite_link FROM gard_channels WHERE channel_id=$1 AND channel_type='force'",
                channel_id
            )
            if not old_link:
                return False
            if not await _register_channel_route(c, channel_id, "force"):
                return False
            if not await _register_invite_route(c, invite_link, channel_id, "force"):
                return False
            result = await c.execute("""
                UPDATE gard_channels SET channel_name=$1, invite_link=$2
                WHERE channel_id=$3 AND channel_type='force'
            """, channel_name, invite_link, channel_id)
            if result.endswith("1") and old_link != invite_link:
                await _unregister_invite_route(c, old_link)
            return result.endswith("1")


async def remove_force_channel(channel_id):
    async with acquire() as c:
        async with c.transaction():
            old_link = await c.fetchval(
                "SELECT invite_link FROM gard_channels WHERE channel_id=$1 AND channel_type='force'",
                channel_id
            )
            await c.execute("DELETE FROM gard_channels WHERE channel_id=$1 AND channel_type='force'", channel_id)
            await c.execute("DELETE FROM gard_requests WHERE channel_id=$1", channel_id)
            if old_link:
                await _unregister_invite_route(c, old_link)
            await _refresh_channel_route(c, channel_id)
            rows = await c.fetch("SELECT channel_id FROM gard_channels WHERE channel_type='force' ORDER BY position, channel_id")
            for i, r in enumerate(rows, 1):
                await c.execute("UPDATE gard_channels SET position=$1 WHERE channel_id=$2", i, r["channel_id"])


async def save_main_channel_config(channel_id, link):
    async with acquire() as c:
        async with c.transaction():
            old_value = await c.fetchval("SELECT value FROM gard_settings WHERE key='main_channel_id'")
            if not await _register_channel_route(c, channel_id, "main"):
                return False
            await c.execute("""
                INSERT INTO gard_settings(key, value) VALUES('main_channel_id', $1)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value
            """, str(channel_id))
            await c.execute("""
                INSERT INTO gard_settings(key, value) VALUES('main_link', $1)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value
            """, link)
            await c.execute("DELETE FROM public.gard_invite_routes WHERE owner_id=$1 AND route_kind='main_invite'",
                            current_data_owner_id())
            await c.execute("DELETE FROM gard_main_invites")
            await c.execute("DELETE FROM gard_main_requests")
            if old_value and old_value != str(channel_id):
                await _refresh_channel_route(c, int(old_value))
            return True


async def get_main_channel_id():
    async with acquire() as c:
        value = await c.fetchval("SELECT value FROM gard_settings WHERE key='main_channel_id'")
        try:
            return int(value) if value else None
        except (TypeError, ValueError):
            return None


async def get_main_channel_link():
    async with acquire() as c:
        return await c.fetchval("SELECT value FROM gard_settings WHERE key='main_link'")


async def remove_main_channel_link():
    async with acquire() as c:
        async with c.transaction():
            old_value = await c.fetchval("SELECT value FROM gard_settings WHERE key='main_channel_id'")
            owner_id = current_data_owner_id()
            await c.execute("DELETE FROM gard_settings WHERE key IN ('main_link','main_channel_id')")
            await c.execute("DELETE FROM public.gard_invite_routes WHERE owner_id=$1 AND route_kind='main_invite'", owner_id)
            await c.execute("DELETE FROM gard_main_invites")
            await c.execute("DELETE FROM gard_main_requests")
            if old_value:
                await _refresh_channel_route(c, int(old_value))


async def get_all_main_invites():
    async with acquire() as c:
        rows = await c.fetch("SELECT user_id, channel_id, invite_link, invite_mode FROM gard_main_invites")
        return [dict(r) for r in rows]


async def get_legacy_main_invites():
    async with acquire() as c:
        rows = await c.fetch("SELECT user_id, channel_id, invite_link FROM gard_main_invites WHERE invite_mode='legacy'")
        return [dict(r) for r in rows]


async def get_user_main_invite(user_id, channel_id):
    async with acquire() as c:
        return await c.fetchval(
            "SELECT invite_link FROM gard_main_invites WHERE user_id=$1 AND channel_id=$2",
            user_id, channel_id
        )


async def get_user_main_invite_mode(user_id, channel_id):
    async with acquire() as c:
        return await c.fetchval(
            "SELECT invite_mode FROM gard_main_invites WHERE user_id=$1 AND channel_id=$2",
            user_id, channel_id
        )


async def save_user_main_invite(user_id, channel_id, invite_link, mode="request"):
    async with acquire() as c:
        async with c.transaction():
            old_link = await c.fetchval("SELECT invite_link FROM gard_main_invites WHERE user_id=$1", user_id)
            if not await _register_invite_route(c, invite_link, channel_id, "main_invite", audience_user_id=user_id):
                raise RuntimeError("This Main Channel invite link is already assigned to another owner.")
            await c.execute("""
                INSERT INTO gard_main_invites(user_id, channel_id, invite_link, invite_mode)
                VALUES($1, $2, $3, $4)
                ON CONFLICT(user_id) DO UPDATE SET
                    channel_id=EXCLUDED.channel_id,
                    invite_link=EXCLUDED.invite_link,
                    invite_mode=EXCLUDED.invite_mode,
                    created_at=NOW()
            """, user_id, channel_id, invite_link, mode)
            if old_link and old_link != invite_link:
                await _unregister_invite_route(c, old_link)


async def delete_user_main_invite(user_id):
    async with acquire() as c:
        async with c.transaction():
            old_link = await c.fetchval("SELECT invite_link FROM gard_main_invites WHERE user_id=$1", user_id)
            await c.execute("DELETE FROM gard_main_invites WHERE user_id=$1", user_id)
            if old_link:
                await _unregister_invite_route(c, old_link)


async def save_instructions(value):
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_settings(key, value) VALUES('instructions', $1)
            ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value
        """, value)


async def get_instructions():
    async with acquire() as c:
        return await c.fetchval("SELECT value FROM gard_settings WHERE key='instructions'") or ""


_NOTIFY_KEYS = {"hourly_post": "hourly_post_notify", "link_rotate": "link_rotate_notify"}


async def get_notify_setting(feature):
    key = _NOTIFY_KEYS.get(str(feature))
    if not key:
        raise ValueError("Unknown notification feature.")
    async with acquire() as c:
        value = await c.fetchval("SELECT value FROM gard_settings WHERE key=$1", key)
        return str(value).lower() not in ("0", "false", "off", "no") if value is not None else True


async def set_notify_setting(feature, enabled):
    key = _NOTIFY_KEYS.get(str(feature))
    if not key:
        raise ValueError("Unknown notification feature.")
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_settings(key, value) VALUES($1, $2)
            ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value
        """, key, "true" if enabled else "false")


async def save_user_request(user_id, channel_id):
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_requests(user_id, channel_id) VALUES($1, $2)
            ON CONFLICT(user_id, channel_id) DO NOTHING
        """, user_id, channel_id)


async def delete_user_request(user_id, channel_id):
    async with acquire() as c:
        result = await c.execute("DELETE FROM gard_requests WHERE user_id=$1 AND channel_id=$2", user_id, channel_id)
        return result.endswith("1")


async def has_user_request(user_id, channel_id):
    async with acquire() as c:
        return bool(await c.fetchval(
            "SELECT 1 FROM gard_requests WHERE user_id=$1 AND channel_id=$2", user_id, channel_id
        ))


async def get_user_requests(user_id):
    async with acquire() as c:
        rows = await c.fetch("SELECT channel_id FROM gard_requests WHERE user_id=$1", user_id)
        return [r["channel_id"] for r in rows]


async def get_users_with_request(channel_id):
    """Users whose verification page references a specific Backup Channel."""
    async with acquire() as c:
        rows = await c.fetch(
            "SELECT user_id FROM gard_requests WHERE channel_id=$1",
            channel_id
        )
        return [int(r["user_id"]) for r in rows]


async def save_user_message(user_id, chat_id, message_id):
    owner_id = current_data_owner_id()
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_user_posts(user_id, chat_id, message_id) VALUES($1, $2, $3)
            ON CONFLICT(user_id) DO UPDATE SET chat_id=EXCLUDED.chat_id, message_id=EXCLUDED.message_id
        """, user_id, chat_id, message_id)
        if owner_id is not None:
            await c.execute("""
                INSERT INTO public.gard_message_routes(chat_id, message_id, user_id, owner_id)
                VALUES($1, $2, $3, $4)
                ON CONFLICT(chat_id, message_id) DO NOTHING
            """, int(chat_id), int(message_id), int(user_id), int(owner_id))
            saved_owner = await c.fetchval(
                "SELECT owner_id FROM public.gard_message_routes WHERE chat_id=$1 AND message_id=$2",
                int(chat_id), int(message_id)
            )
            if saved_owner is None or int(saved_owner) != int(owner_id):
                raise RuntimeError("Telegram message is already bound to another GarD workspace.")


async def get_user_message(user_id):
    async with acquire() as c:
        r = await c.fetchrow("SELECT chat_id, message_id FROM gard_user_posts WHERE user_id=$1", user_id)
        return (r["chat_id"], r["message_id"]) if r else None


async def record_broadcast(total, success, failed):
    async with acquire() as c:
        await c.execute("INSERT INTO gard_broadcasts(total, success, failed) VALUES($1, $2, $3)", total, success, failed)


async def get_broadcast_stats():
    async with acquire() as c:
        r = await c.fetchrow("""
            SELECT COUNT(*) AS count,
                   COALESCE(SUM(success), 0) AS success,
                   COALESCE(SUM(failed), 0) AS failed
            FROM gard_broadcasts
        """)
        return dict(r)


async def get_user(user_id):
    async with acquire() as c:
        row = await c.fetchrow("""
            SELECT user_id, username, first_name, joined_at, last_seen, is_blocked, started_bot
            FROM gard_users WHERE user_id=$1
        """, user_id)
        return dict(row) if row else None


async def save_main_request(user_id, channel_id, invite_link=None):
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_main_requests(user_id, channel_id, invite_link)
            VALUES($1, $2, $3)
            ON CONFLICT(user_id) DO UPDATE SET
                channel_id=EXCLUDED.channel_id,
                invite_link=EXCLUDED.invite_link,
                requested_at=NOW()
        """, user_id, channel_id, invite_link)


async def get_main_request(user_id):
    async with acquire() as c:
        row = await c.fetchrow("""
            SELECT user_id, channel_id, invite_link, requested_at
            FROM gard_main_requests WHERE user_id=$1
        """, user_id)
        return dict(row) if row else None


async def delete_main_request(user_id):
    async with acquire() as c:
        await c.execute("DELETE FROM gard_main_requests WHERE user_id=$1", user_id)


async def get_users_with_main_requests():
    async with acquire() as c:
        rows = await c.fetch("SELECT user_id FROM gard_main_requests ORDER BY requested_at")
        return [r["user_id"] for r in rows]


async def save_ending_text(value):
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_settings(key, value) VALUES('ending_text', $1)
            ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value
        """, value)


async def get_ending_text():
    async with acquire() as c:
        return await c.fetchval("SELECT value FROM gard_settings WHERE key='ending_text'") or "Thanks for visiting!\n\nStay tuned for more updates.\n/start"


# USER MANAGEMENT, GROWTH ANALYTICS, AND BROADCAST SCHEDULING

async def get_user_page(page=1, page_size=10):
    page = max(1, int(page))
    page_size = max(1, min(20, int(page_size)))
    offset = (page - 1) * page_size
    async with acquire() as c:
        owner_id = current_owner_id()
        tenant_filter = " AND started_bot=TRUE" if current_tenant_id() is not None else ""
        count_where = " WHERE ($1::bigint IS NULL OR user_id <> $1)" + tenant_filter
        where = " WHERE ($3::bigint IS NULL OR user_id <> $3)" + tenant_filter
        total = await c.fetchval("SELECT COUNT(*) FROM gard_users" + count_where, owner_id)
        rows = await c.fetch("""
            SELECT user_id, username, first_name, joined_at, last_seen, is_blocked
            FROM gard_users
        """ + where + """
            ORDER BY joined_at DESC, user_id DESC
            LIMIT $1 OFFSET $2
        """, page_size, offset, owner_id)
        return {"total": total, "page": page, "page_size": page_size,
                "pages": max(1, (total + page_size - 1) // page_size),
                "users": [dict(r) for r in rows]}


async def search_user_by_id(user_id):
    return await get_user(user_id)


async def get_growth_stats(period="day", limit=14):
    intervals = {"day": ("1 day", "1 day"), "week": ("1 week", "1 week"), "month": ("1 month", "1 month")}
    if period not in intervals:
        period = "day"
    step = intervals[period][0]
    limit = max(1, min(90, int(limit)))
    async with acquire() as c:
        rows = await c.fetch("""
            WITH buckets AS (
                SELECT date_trunc($1, NOW() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE 'Asia/Kolkata' - (n * ($2::interval)) AS bucket
                FROM generate_series($3::int - 1, 0, -1) AS n
            )
            SELECT buckets.bucket,
                   COUNT(g.user_id)::int AS new_users,
                   (SELECT COUNT(*)::int FROM gard_users u
             WHERE u.joined_at < buckets.bucket + $2::interval
               AND u.user_id <> $5
               AND ($4::boolean=FALSE OR u.started_bot=TRUE)) AS total_users
            FROM buckets
            LEFT JOIN gard_users g
              ON g.joined_at >= buckets.bucket
             AND g.joined_at < buckets.bucket + $2::interval
             AND g.user_id <> $5
             AND ($4::boolean=FALSE OR g.started_bot=TRUE)
            GROUP BY buckets.bucket
            ORDER BY buckets.bucket
        """, "day" if period == "day" else ("week" if period == "week" else "month"), step, limit, current_tenant_id() is not None, current_owner_id())
        return [{"label": r["bucket"].strftime("%d %b"), "new": r["new_users"], "total": r["total_users"]} for r in rows]


async def get_user_overview():
    async with acquire() as c:
        row = await c.fetchrow("""
            SELECT COUNT(*)::int AS total,
                   COUNT(*) FILTER (WHERE NOT is_blocked)::int AS active,
                   COUNT(*) FILTER (WHERE is_blocked)::int AS blocked,
                   COUNT(*) FILTER (WHERE joined_at >= (date_trunc('day', NOW() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE 'Asia/Kolkata'))::int AS today,
                   COUNT(*) FILTER (WHERE joined_at >= (date_trunc('week', NOW() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE 'Asia/Kolkata'))::int AS week,
                   COUNT(*) FILTER (WHERE joined_at >= (date_trunc('month', NOW() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE 'Asia/Kolkata'))::int AS month
            FROM gard_users
            WHERE user_id <> $2
              AND ($1::boolean=FALSE OR started_bot=TRUE)
        """, current_tenant_id() is not None, current_owner_id())
        return dict(row)


async def create_scheduled_table():
    async with acquire() as c:
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_scheduled_posts (
                id BIGSERIAL PRIMARY KEY,
                source_chat BIGINT NOT NULL,
                source_message BIGINT NOT NULL,
                links JSONB NOT NULL DEFAULT '[]'::jsonb,
                scheduled_at TIMESTAMPTZ NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled'
                    CHECK(status IN ('scheduled','sending','sent','cancelled','failed')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                sent_at TIMESTAMPTZ,
                total INTEGER NOT NULL DEFAULT 0,
                success INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0,
                error TEXT
            )
        """)


async def add_scheduled_post(source_chat, source_message, links, scheduled_at):
    import json
    async with acquire() as c:
        return await c.fetchval("""
            INSERT INTO gard_scheduled_posts(source_chat, source_message, links, scheduled_at)
            VALUES($1, $2, $3::jsonb, $4) RETURNING id
        """, source_chat, source_message, json.dumps(links), scheduled_at)


async def get_scheduled_posts(limit=10):
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT * FROM gard_scheduled_posts
            WHERE status='scheduled'
            ORDER BY scheduled_at LIMIT $1
        """, max(1, min(20, int(limit))))
        return [dict(r) for r in rows]


async def get_scheduled_post(post_id):
    async with acquire() as c:
        row = await c.fetchrow("SELECT * FROM gard_scheduled_posts WHERE id=$1", post_id)
        return dict(row) if row else None


async def cancel_scheduled_post(post_id):
    async with acquire() as c:
        result = await c.execute("""
            UPDATE gard_scheduled_posts SET status='cancelled'
            WHERE id=$1 AND status='scheduled'
        """, post_id)
        return result.endswith("1")


async def claim_due_scheduled_posts():
    async with acquire() as c:
        async with c.transaction():
            rows = await c.fetch("""
                SELECT id FROM gard_scheduled_posts
                WHERE status='scheduled' AND scheduled_at <= NOW()
                ORDER BY scheduled_at
                FOR UPDATE SKIP LOCKED LIMIT 5
            """)
            ids = [r["id"] for r in rows]
            if not ids:
                return []
            await c.execute("""
                UPDATE gard_scheduled_posts SET status='sending'
                WHERE id = ANY($1::bigint[])
            """, ids)
            result = await c.fetch("SELECT * FROM gard_scheduled_posts WHERE id = ANY($1::bigint[])", ids)
            return [dict(r) for r in result]


async def finish_scheduled_post(post_id, total, success, failed, error=None):
    async with acquire() as c:
        await c.execute("""
            UPDATE gard_scheduled_posts
            SET status=$2, total=$3, success=$4, failed=$5,
                error=$6, sent_at=NOW()
            WHERE id=$1
        """, post_id, "sent" if error is None else "failed", total, success, failed, error)
        await c.execute("""
            INSERT INTO gard_broadcasts(total, success, failed)
            VALUES($1, $2, $3)
        """, total, success, failed)


async def get_broadcast_history(limit=10):
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT id, sent_at, total, success, failed
            FROM gard_broadcasts ORDER BY sent_at DESC LIMIT $1
        """, max(1, min(20, int(limit))))
        return [dict(r) for r in rows]


async def get_broadcast_overview():
    return await get_broadcast_stats()


async def get_broadcast_history_item(broadcast_id):
    async with acquire() as c:
        row = await c.fetchrow("""
            SELECT id, sent_at, total, success, failed
            FROM gard_broadcasts WHERE id=$1
        """, broadcast_id)
        return dict(row) if row else None


# Isolated storage for the Request Approval feature.
async def add_request_approval_channel(channel_id, channel_name, invite_link):
    async with acquire() as c:
        async with c.transaction():
            exists = await c.fetchval("SELECT 1 FROM gard_request_approval_channels WHERE channel_id=$1", channel_id)
            if exists:
                return False
            if not await _register_channel_route(c, channel_id, "request_approval"):
                return False
            if not await _register_invite_route(c, invite_link, channel_id, "request_approval"):
                await _refresh_channel_route(c, channel_id)
                return False
            await c.execute("""
                INSERT INTO gard_request_approval_channels(channel_id, channel_name, invite_link)
                VALUES($1, $2, $3)
            """, channel_id, channel_name, invite_link)
            return True


async def get_request_approval_channels():
    async with acquire() as c:
        rows = await c.fetch("SELECT channel_id, channel_name, invite_link, added_at FROM gard_request_approval_channels ORDER BY added_at, channel_id")
        return [dict(row) for row in rows]


async def get_request_approval_channel(channel_id):
    async with acquire() as c:
        row = await c.fetchrow("SELECT channel_id, channel_name, invite_link FROM gard_request_approval_channels WHERE channel_id=$1", channel_id)
        return dict(row) if row else None


async def remove_request_approval_channel(channel_id):
    async with acquire() as c:
        async with c.transaction():
            row = await c.fetchrow("SELECT channel_id, invite_link FROM gard_request_approval_channels WHERE channel_id=$1 FOR UPDATE", channel_id)
            if not row:
                return None
            await c.execute("DELETE FROM gard_request_approval_joins WHERE channel_id=$1", channel_id)
            await c.execute("DELETE FROM gard_request_approval_channels WHERE channel_id=$1", channel_id)
            await _unregister_invite_route(c, row["invite_link"])
            await _refresh_channel_route(c, channel_id)
            return dict(row)


async def record_request_approval_join(channel_id, user_id):
    async with acquire() as c:
        await c.execute("""
            INSERT INTO gard_request_approval_joins(channel_id, user_id)
            VALUES($1, $2) ON CONFLICT(channel_id, user_id) DO NOTHING
        """, channel_id, user_id)


async def get_request_approval_joined_count(channel_id):
    async with acquire() as c:
        return await c.fetchval("SELECT COUNT(*) FROM gard_request_approval_joins WHERE channel_id=$1", channel_id) or 0


# ISOLATED HOURLY POST STORAGE
async def init_hourly_post_tables():
    async with acquire() as c:
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_hourly_channels (
                channel_id BIGINT PRIMARY KEY,
                channel_name TEXT NOT NULL,
                added_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_hourly_settings (
                channel_id BIGINT PRIMARY KEY REFERENCES gard_hourly_channels(channel_id) ON DELETE CASCADE,
                interval_minutes INTEGER NOT NULL DEFAULT 60,
                interval_enabled BOOLEAN NOT NULL DEFAULT FALSE,
                schedule_times JSONB NOT NULL DEFAULT '[]'::jsonb,
                schedule_enabled BOOLEAN NOT NULL DEFAULT FALSE,
                next_run TIMESTAMPTZ,
                mode TEXT NOT NULL DEFAULT 'auto' CHECK(mode IN ('auto','queue')),
                source_chat BIGINT,
                message_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
                link_buttons JSONB NOT NULL DEFAULT '[]'::jsonb,
                queue_index INTEGER NOT NULL DEFAULT 0
            )
        """)
        await c.execute("ALTER TABLE gard_hourly_settings ADD COLUMN IF NOT EXISTS link_buttons JSONB NOT NULL DEFAULT '[]'::jsonb")
    await init_hourly_post_v2_tables()


async def add_hourly_channel(channel_id, channel_name):
    async with acquire() as c:
        async with c.transaction():
            if not await _register_channel_route(c, channel_id, "hourly_post"):
                return False
            result = await c.execute("""
                INSERT INTO gard_hourly_channels(channel_id, channel_name)
                VALUES($1, $2) ON CONFLICT(channel_id) DO NOTHING
            """, channel_id, channel_name)
            await c.execute("""
                INSERT INTO gard_hourly_settings(channel_id) VALUES($1)
                ON CONFLICT(channel_id) DO NOTHING
            """, channel_id)
            return result.endswith("1")


def _decode_hourly_row(row):
    import json
    data = dict(row)
    for key in ("schedule_times", "message_ids", "link_buttons"):
        if isinstance(data.get(key), str):
            data[key] = json.loads(data[key])
    return data


async def get_hourly_channels():
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT ch.channel_id, ch.channel_name, s.interval_minutes,
                   s.interval_enabled, s.schedule_times, s.schedule_enabled,
                   s.mode, s.message_ids, s.queue_index, s.next_run
            FROM gard_hourly_channels ch
            JOIN gard_hourly_settings s USING(channel_id)
            ORDER BY ch.added_at, ch.channel_id
        """)
        return [_decode_hourly_row(r) for r in rows]


async def remove_hourly_channel(channel_id):
    async with acquire() as c:
        result = await c.execute("DELETE FROM gard_hourly_channels WHERE channel_id=$1", channel_id)
    await release_channel_route(channel_id)
    return result.endswith("1")


async def get_hourly_channel(channel_id):
    async with acquire() as c:
        row = await c.fetchrow("""
            SELECT ch.channel_id, ch.channel_name, s.*
            FROM gard_hourly_channels ch JOIN gard_hourly_settings s USING(channel_id)
            WHERE ch.channel_id=$1
        """, channel_id)
        return _decode_hourly_row(row) if row else None


async def set_hourly_interval(channel_id, minutes):
    async with acquire() as c:
        await c.execute("""
            UPDATE gard_hourly_settings
            SET interval_minutes=$2, next_run=CASE WHEN interval_enabled THEN NOW()+($2 * INTERVAL '1 minute') ELSE next_run END
            WHERE channel_id=$1
        """, channel_id, minutes)


async def toggle_hourly_mode(channel_id, mode, enabled, scheduled_start=None):
    async with acquire() as c:
        if mode == "interval":
            await c.execute("""
                UPDATE gard_hourly_settings SET interval_enabled=$2,
                schedule_enabled=CASE WHEN $2 THEN FALSE ELSE schedule_enabled END,
                next_run=CASE WHEN $2 THEN NOW()+ (interval_minutes * INTERVAL '1 minute') ELSE NULL END
                WHERE channel_id=$1
            """, channel_id, enabled)
        else:
            await c.execute("""
                UPDATE gard_hourly_settings SET schedule_enabled=$2,
                interval_enabled=CASE WHEN $2 THEN FALSE ELSE interval_enabled END,
                next_run=CASE WHEN $2 THEN $3 ELSE NULL END
                WHERE channel_id=$1
            """, channel_id, enabled, scheduled_start)


async def set_hourly_schedule(channel_id, times):
    import json
    async with acquire() as c:
        await c.execute("""
            UPDATE gard_hourly_settings SET schedule_times=$2::jsonb
            WHERE channel_id=$1
        """, channel_id, json.dumps(times))


async def set_hourly_content(channel_id, mode, source_chat, message_ids, link_buttons=None):
    import json
    async with acquire() as c:
        await c.execute("""
            UPDATE gard_hourly_settings
            SET mode=$2, source_chat=$3, message_ids=$4::jsonb, link_buttons=$5::jsonb, queue_index=0
            WHERE channel_id=$1
        """, channel_id, mode, source_chat, json.dumps(message_ids), json.dumps(link_buttons or []))


async def get_due_hourly_channels():
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT ch.channel_id, ch.channel_name, s.*
            FROM gard_hourly_channels ch
            JOIN gard_hourly_settings s USING(channel_id)
            WHERE (s.interval_enabled OR s.schedule_enabled)
              AND s.next_run IS NOT NULL AND s.next_run <= NOW()
              AND jsonb_array_length(s.message_ids) > 0
            ORDER BY s.next_run
            FOR UPDATE OF s SKIP LOCKED
        """)
        return [_decode_hourly_row(r) for r in rows]


async def advance_hourly_channel(channel_id, next_run, queue_index=None, disable=False):
    async with acquire() as c:
        await c.execute("""
            UPDATE gard_hourly_settings SET
                next_run=$2,
                queue_index=COALESCE($3, queue_index),
                interval_enabled=CASE WHEN $4 THEN FALSE ELSE interval_enabled END,
                schedule_enabled=CASE WHEN $4 THEN FALSE ELSE schedule_enabled END
            WHERE channel_id=$1
        """, channel_id, next_run, queue_index, disable)


# HOURLY POST — isolated per-channel storage

# HOURLY POST V2 — independent Interval and Schedule services.
async def init_hourly_post_v2_tables():
    async with acquire() as c:
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_hourly_features (
                feature TEXT PRIMARY KEY CHECK (feature IN ('interval', 'schedule')),
                enabled BOOLEAN NOT NULL DEFAULT FALSE,
                paused_at TIMESTAMPTZ
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_hourly_feature_channels (
                feature TEXT NOT NULL REFERENCES gard_hourly_features(feature) ON DELETE CASCADE,
                channel_id BIGINT NOT NULL,
                channel_name TEXT NOT NULL,
                added_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (feature, channel_id)
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS gard_hourly_posts (
                post_id BIGSERIAL PRIMARY KEY,
                feature TEXT NOT NULL CHECK (feature IN ('interval', 'schedule')),
                channel_id BIGINT NOT NULL,
                source_chat BIGINT NOT NULL,
                message_ids JSONB NOT NULL,
                link_buttons JSONB NOT NULL DEFAULT '[]'::jsonb,
                interval_minutes INTEGER,
                scheduled_at TIMESTAMPTZ,
                next_run TIMESTAMPTZ,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'stopped', 'sent')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await c.execute("""
            CREATE INDEX IF NOT EXISTS gard_hourly_posts_due_idx
            ON gard_hourly_posts(feature, status, next_run)
        """)
        await c.execute("ALTER TABLE gard_hourly_features ALTER COLUMN paused_at SET DEFAULT NOW()")
        await c.execute("""
            INSERT INTO gard_hourly_features(feature) VALUES ('interval'), ('schedule')
            ON CONFLICT(feature) DO NOTHING
        """)
        await c.execute("""
            UPDATE gard_hourly_features SET paused_at=NOW()
            WHERE enabled=FALSE AND paused_at IS NULL
        """)


async def get_hourly_feature_state(feature):
    async with acquire() as c:
        row = await c.fetchrow(
            "SELECT feature, enabled, paused_at FROM gard_hourly_features WHERE feature=$1",
            feature
        )
        return dict(row) if row else {"feature": feature, "enabled": False, "paused_at": None}


async def toggle_hourly_feature(feature, enabled):
    async with acquire() as c:
        async with c.transaction():
            if enabled:
                await c.execute("""
                    UPDATE gard_hourly_posts p
                    SET next_run = p.next_run + (NOW() - GREATEST(f.paused_at, p.created_at))
                    FROM gard_hourly_features f
                    WHERE p.feature=$1 AND p.status='active'
                      AND p.next_run IS NOT NULL AND f.feature=$1
                      AND f.paused_at IS NOT NULL
                """, feature)
                await c.execute("""
                    UPDATE gard_hourly_features
                    SET enabled=TRUE, paused_at=NULL WHERE feature=$1
                """, feature)
            else:
                await c.execute("""
                    UPDATE gard_hourly_features
                    SET enabled=FALSE, paused_at=COALESCE(paused_at, NOW())
                    WHERE feature=$1
                """, feature)


async def get_hourly_feature_channels(feature):
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT feature, channel_id, channel_name, added_at
            FROM gard_hourly_feature_channels
            WHERE feature=$1 ORDER BY added_at, channel_id
        """, feature)
        return [dict(row) for row in rows]


async def add_hourly_feature_channel(feature, channel_id, channel_name):
    async with acquire() as c:
        async with c.transaction():
            if not await _register_channel_route(c, channel_id, "hourly_post"):
                return False
            await c.execute(
                "INSERT INTO gard_hourly_features(feature) VALUES($1) ON CONFLICT DO NOTHING",
                feature
            )
            result = await c.execute("""
                INSERT INTO gard_hourly_feature_channels(feature, channel_id, channel_name)
                VALUES($1, $2, $3) ON CONFLICT(feature, channel_id) DO NOTHING
            """, feature, channel_id, channel_name)
            return result.endswith("1")


async def remove_hourly_feature_channel(feature, channel_id):
    async with acquire() as c:
        async with c.transaction():
            await c.execute(
                "DELETE FROM gard_hourly_posts WHERE feature=$1 AND channel_id=$2",
                feature, channel_id
            )
            result = await c.execute("""
                DELETE FROM gard_hourly_feature_channels
                WHERE feature=$1 AND channel_id=$2
            """, feature, channel_id)
    await release_channel_route(channel_id)
    return result.endswith("1")


async def create_hourly_post(feature, channel_id, source_chat, message_ids,
                             link_buttons, interval_minutes=None, scheduled_at=None):
    import json
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    first_run = (
        scheduled_at if feature == "schedule"
        else datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(minutes=interval_minutes)
    )
    async with acquire() as c:
        row = await c.fetchrow("""
            INSERT INTO gard_hourly_posts(
                feature, channel_id, source_chat, message_ids, link_buttons,
                interval_minutes, scheduled_at, next_run, status
            )
            VALUES($1, $2, $3, $4::jsonb, $5::jsonb, $6, $7, $8, 'active')
            RETURNING post_id
        """, feature, channel_id, source_chat, json.dumps(message_ids),
             json.dumps(link_buttons or []), interval_minutes, scheduled_at, first_run)
        return int(row["post_id"])


async def get_hourly_feature_posts(feature, channel_id):
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT * FROM gard_hourly_posts
            WHERE feature=$1 AND channel_id=$2
            ORDER BY created_at DESC, post_id DESC
        """, feature, channel_id)
        return [_decode_hourly_v2_post(row) for row in rows]


async def get_due_hourly_posts():
    async with acquire() as c:
        rows = await c.fetch("""
            SELECT p.*
            FROM gard_hourly_posts p
            JOIN gard_hourly_features f ON f.feature=p.feature
            WHERE f.enabled=TRUE AND p.status='active'
              AND p.next_run IS NOT NULL AND p.next_run <= NOW()
            ORDER BY p.next_run, p.post_id
        """)
        return [_decode_hourly_v2_post(row) for row in rows]


def _decode_hourly_v2_post(row):
    import json
    data = dict(row)
    for key in ("message_ids", "link_buttons"):
        if isinstance(data.get(key), str):
            data[key] = json.loads(data[key])
    return data


async def finish_hourly_post(post_id, next_run=None):
    async with acquire() as c:
        if next_run is None:
            await c.execute("""
                UPDATE gard_hourly_posts SET status='sent', next_run=NULL
                WHERE post_id=$1 AND status='active'
            """, post_id)
        else:
            await c.execute("""
                UPDATE gard_hourly_posts SET next_run=$2
                WHERE post_id=$1 AND status='active'
            """, post_id, next_run)


async def set_hourly_post_status(post_id, status):
    async with acquire() as c:
        row = await c.fetchrow("""
            UPDATE gard_hourly_posts
            SET status=$2,
                next_run=CASE
                    WHEN $2='stopped' THEN NULL
                    WHEN feature='interval' THEN NOW() + (interval_minutes * INTERVAL '1 minute')
                    WHEN scheduled_at > NOW() THEN scheduled_at
                    ELSE NOW() + INTERVAL '1 minute'
                END
            WHERE post_id=$1 AND status <> 'sent'
            RETURNING post_id
        """, post_id, status)
        return bool(row)


# OWNER ACCESS, AUDIENCE ROUTING, AND CROSS-TENANT ISOLATION
async def init_access_tables():
    async with tenant_context(None, None):
        async with acquire() as c:
            await c.execute("""
                CREATE TABLE IF NOT EXISTS public.gard_admin_access (
                    user_id BIGINT PRIMARY KEY,
                    username TEXT,
                    first_name TEXT,
                    active BOOLEAN NOT NULL DEFAULT TRUE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            await c.execute("""
                CREATE TABLE IF NOT EXISTS public.gard_owner_share_tokens (
                    owner_id BIGINT PRIMARY KEY,
                    token TEXT NOT NULL UNIQUE,
                    active BOOLEAN NOT NULL DEFAULT TRUE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            await c.execute("""
                CREATE TABLE IF NOT EXISTS public.gard_audience_routes (
                    user_id BIGINT PRIMARY KEY,
                    owner_id BIGINT NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            await c.execute("""
                CREATE TABLE IF NOT EXISTS public.gard_audience_owners (
                    user_id BIGINT NOT NULL,
                    owner_id BIGINT NOT NULL,
                    first_seen TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    last_seen TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY(user_id, owner_id)
                )
            """)
            await c.execute("""
                CREATE TABLE IF NOT EXISTS public.gard_message_routes (
                    chat_id BIGINT NOT NULL,
                    message_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    owner_id BIGINT NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY(chat_id, message_id)
                )
            """)
            await c.execute("""
                CREATE TABLE IF NOT EXISTS public.gard_channel_routes (
                    channel_id BIGINT PRIMARY KEY,
                    owner_id BIGINT NOT NULL,
                    route_kind TEXT NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            await c.execute("""
                CREATE TABLE IF NOT EXISTS public.gard_invite_routes (
                    invite_link TEXT PRIMARY KEY,
                    owner_id BIGINT NOT NULL,
                    channel_id BIGINT NOT NULL,
                    route_kind TEXT NOT NULL,
                    audience_user_id BIGINT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            await c.execute("CREATE INDEX IF NOT EXISTS gard_audience_routes_owner_idx ON public.gard_audience_routes(owner_id)")
            await c.execute("CREATE INDEX IF NOT EXISTS gard_audience_owners_owner_idx ON public.gard_audience_owners(owner_id)")
            await c.execute("CREATE INDEX IF NOT EXISTS gard_invite_routes_owner_idx ON public.gard_invite_routes(owner_id, channel_id)")


async def ensure_owner_share_token(owner_id, token):
    async with tenant_context(None, None):
        async with acquire() as c:
            await c.execute("""
                INSERT INTO public.gard_owner_share_tokens(owner_id, token, active)
                VALUES($1, $2, TRUE)
                ON CONFLICT(owner_id) DO UPDATE SET active=TRUE
            """, int(owner_id), token)
            return await c.fetchval(
                "SELECT token FROM public.gard_owner_share_tokens WHERE owner_id=$1 AND active=TRUE",
                int(owner_id)
            )


async def add_admin_access(user_id, username, first_name, token):
    async with tenant_context(None, None):
        async with acquire() as c:
            async with c.transaction():
                await c.execute("""
                    INSERT INTO public.gard_admin_access(user_id, username, first_name, active)
                    VALUES($1, $2, $3, TRUE)
                    ON CONFLICT(user_id) DO UPDATE SET
                        username=EXCLUDED.username, first_name=EXCLUDED.first_name,
                        active=TRUE, updated_at=NOW()
                """, int(user_id), username, first_name)
                await c.execute("""
                    INSERT INTO public.gard_owner_share_tokens(owner_id, token, active)
                    VALUES($1, $2, TRUE)
                    ON CONFLICT(owner_id) DO UPDATE SET active=TRUE
                """, int(user_id), token)
                return True


async def deactivate_admin_access(user_id):
    async with tenant_context(None, None):
        async with acquire() as c:
            async with c.transaction():
                result = await c.execute(
                    "UPDATE public.gard_admin_access SET active=FALSE, updated_at=NOW() WHERE user_id=$1",
                    int(user_id)
                )
                await c.execute(
                    "UPDATE public.gard_owner_share_tokens SET active=FALSE WHERE owner_id=$1",
                    int(user_id)
                )
                return result.endswith("1")


async def deactivate_all_admin_access(main_owner_id):
    """Disable all legacy New User access without deleting their saved data."""
    main_owner_id = int(main_owner_id)
    async with tenant_context(None, None):
        async with acquire() as c:
            async with c.transaction():
                await c.execute("""
                    UPDATE public.gard_admin_access
                    SET active=FALSE, updated_at=NOW()
                    WHERE user_id <> $1
                """, main_owner_id)
                await c.execute("""
                    UPDATE public.gard_owner_share_tokens
                    SET active=FALSE
                    WHERE owner_id <> $1
                """, main_owner_id)
                await c.execute("""
                    DELETE FROM public.gard_audience_routes
                    WHERE owner_id <> $1
                """, main_owner_id)
                # These are routing indexes, not workspace data. Remove disabled
                # tenants' indexes so their old channels cannot block this owner's setup.
                for table in (
                    "gard_message_routes",
                    "gard_invite_routes",
                    "gard_channel_routes",
                ):
                    await c.execute(
                        f"DELETE FROM public.{table} WHERE owner_id <> $1",
                        main_owner_id
                    )


async def is_admin_access(user_id):
    async with tenant_context(None, None):
        async with acquire() as c:
            return bool(await c.fetchval(
                "SELECT 1 FROM public.gard_admin_access WHERE user_id=$1 AND active=TRUE",
                int(user_id)
            ))


async def get_admin_access_users():
    async with tenant_context(None, None):
        async with acquire() as c:
            rows = await c.fetch("""
                SELECT a.user_id, a.username, a.first_name, a.active,
                       t.token, t.active AS link_active
                FROM public.gard_admin_access a
                LEFT JOIN public.gard_owner_share_tokens t ON t.owner_id=a.user_id
                ORDER BY a.created_at, a.user_id
            """)
            return [dict(row) for row in rows]


async def get_active_admin_ids():
    async with tenant_context(None, None):
        async with acquire() as c:
            rows = await c.fetch("SELECT user_id FROM public.gard_admin_access WHERE active=TRUE ORDER BY user_id")
            return [int(row["user_id"]) for row in rows]


async def get_all_admin_ids():
    async with tenant_context(None, None):
        async with acquire() as c:
            rows = await c.fetch("SELECT user_id FROM public.gard_admin_access ORDER BY user_id")
            return [int(row["user_id"]) for row in rows]


async def get_owner_for_share_token(token):
    if not token:
        return None
    async with tenant_context(None, None):
        async with acquire() as c:
            value = await c.fetchval(
                "SELECT owner_id FROM public.gard_owner_share_tokens WHERE token=$1 AND active=TRUE",
                str(token)
            )
            return int(value) if value is not None else None


async def get_owner_share_token(owner_id):
    async with tenant_context(None, None):
        async with acquire() as c:
            return await c.fetchval(
                "SELECT token FROM public.gard_owner_share_tokens WHERE owner_id=$1 AND active=TRUE",
                int(owner_id)
            )


async def set_audience_route(user_id, owner_id):
    async with tenant_context(None, None):
        async with acquire() as c:
            async with c.transaction():
                await c.execute("""
                    INSERT INTO public.gard_audience_routes(user_id, owner_id)
                    VALUES($1, $2)
                    ON CONFLICT(user_id) DO UPDATE SET owner_id=EXCLUDED.owner_id, updated_at=NOW()
                """, int(user_id), int(owner_id))
                await c.execute("""
                    INSERT INTO public.gard_audience_owners(user_id, owner_id)
                    VALUES($1, $2)
                    ON CONFLICT(user_id, owner_id) DO UPDATE SET last_seen=NOW()
                """, int(user_id), int(owner_id))


async def get_audience_route(user_id):
    async with tenant_context(None, None):
        async with acquire() as c:
            value = await c.fetchval("""
                SELECT r.owner_id
                FROM public.gard_audience_routes r
                JOIN public.gard_owner_share_tokens t ON t.owner_id=r.owner_id AND t.active=TRUE
                WHERE r.user_id=$1
            """, int(user_id))
            return int(value) if value is not None else None


async def _register_channel_route(conn, channel_id, route_kind):
    owner_id = current_data_owner_id()
    if owner_id is None:
        raise RuntimeError("Owner context is required to register a channel.")
    await conn.execute("""
        INSERT INTO public.gard_channel_routes(channel_id, owner_id, route_kind)
        VALUES($1, $2, $3) ON CONFLICT(channel_id) DO NOTHING
    """, int(channel_id), int(owner_id), str(route_kind))
    saved_owner = await conn.fetchval(
        "SELECT owner_id FROM public.gard_channel_routes WHERE channel_id=$1",
        int(channel_id)
    )
    return saved_owner is not None and int(saved_owner) == int(owner_id)


async def _register_invite_route(conn, invite_link, channel_id, route_kind, audience_user_id=None):
    owner_id = current_data_owner_id()
    if owner_id is None:
        raise RuntimeError("Owner context is required to register an invite link.")
    await conn.execute("""
        INSERT INTO public.gard_invite_routes(invite_link, owner_id, channel_id, route_kind, audience_user_id)
        VALUES($1, $2, $3, $4, $5) ON CONFLICT(invite_link) DO NOTHING
    """, str(invite_link), int(owner_id), int(channel_id), str(route_kind),
         int(audience_user_id) if audience_user_id is not None else None)
    saved_owner = await conn.fetchval(
        "SELECT owner_id FROM public.gard_invite_routes WHERE invite_link=$1",
        str(invite_link)
    )
    return saved_owner is not None and int(saved_owner) == int(owner_id)


async def _unregister_invite_route(conn, invite_link):
    owner_id = current_data_owner_id()
    if owner_id is not None:
        await conn.execute(
            "DELETE FROM public.gard_invite_routes WHERE invite_link=$1 AND owner_id=$2",
            str(invite_link), int(owner_id)
        )


async def _refresh_channel_route(conn, channel_id):
    owner_id = current_data_owner_id()
    if owner_id is None:
        return
    exists = await conn.fetchval("""
        SELECT EXISTS (
            SELECT 1 FROM gard_channels WHERE channel_id=$1
            UNION ALL
            SELECT 1 FROM gard_request_approval_channels WHERE channel_id=$1
            UNION ALL
            SELECT 1 FROM gard_hourly_channels WHERE channel_id=$1
            UNION ALL
            SELECT 1 FROM gard_hourly_feature_channels WHERE channel_id=$1
            UNION ALL
            SELECT 1 FROM gard_link_rotate_channels WHERE channel_id=$1
            UNION ALL
            SELECT 1 FROM gard_settings WHERE key='main_channel_id' AND value=$1::text
        )
    """, int(channel_id))
    if not exists:
        await conn.execute(
            "DELETE FROM public.gard_channel_routes WHERE channel_id=$1 AND owner_id=$2",
            int(channel_id), int(owner_id)
        )


async def is_channel_route_available(channel_id):
    owner_id = current_data_owner_id()
    async with tenant_context(None, None):
        async with acquire() as c:
            saved_owner = await c.fetchval(
                "SELECT owner_id FROM public.gard_channel_routes WHERE channel_id=$1",
                int(channel_id)
            )
    return saved_owner is None or (owner_id is not None and int(saved_owner) == int(owner_id))


async def claim_channel_route(channel_id, route_kind):
    async with acquire() as c:
        return await _register_channel_route(c, channel_id, route_kind)


async def release_channel_route(channel_id):
    async with acquire() as c:
        await _refresh_channel_route(c, channel_id)


async def get_owner_for_channel(channel_id):
    async with tenant_context(None, None):
        async with acquire() as c:
            value = await c.fetchval("""
                SELECT r.owner_id
                FROM public.gard_channel_routes r
                JOIN public.gard_owner_share_tokens t ON t.owner_id=r.owner_id AND t.active=TRUE
                WHERE r.channel_id=$1
            """, int(channel_id))
            return int(value) if value is not None else None


async def get_owner_for_message(chat_id, message_id, user_id=None):
    async with tenant_context(None, None):
        async with acquire() as c:
            value = await c.fetchval("""
                SELECT owner_id FROM public.gard_message_routes
                WHERE chat_id=$1 AND message_id=$2
            """, int(chat_id), int(message_id))
            return int(value) if value is not None else None


async def is_owner_link_active(owner_id):
    async with tenant_context(None, None):
        async with acquire() as c:
            return bool(await c.fetchval(
                "SELECT 1 FROM public.gard_owner_share_tokens WHERE owner_id=$1 AND active=TRUE",
                int(owner_id)
            ))


async def get_owner_for_invite(invite_link):
    if not invite_link:
        return None
    async with tenant_context(None, None):
        async with acquire() as c:
            value = await c.fetchval("""
                SELECT r.owner_id
                FROM public.gard_invite_routes r
                JOIN public.gard_owner_share_tokens t ON t.owner_id=r.owner_id AND t.active=TRUE
                WHERE r.invite_link=$1
            """, str(invite_link))
            return int(value) if value is not None else None


async def rebuild_owner_routes(owner_id, tenant_id=None):
    """Backfill exclusive channel and invite routing for the existing owner schema."""
    owner_id = int(owner_id)
    async with tenant_context(tenant_id, owner_id):
        async with acquire() as c:
            async with c.transaction():
                channels = await c.fetch("""
                    SELECT channel_id, route_kind FROM (
                        SELECT channel_id, channel_type AS route_kind FROM gard_channels
                        UNION
                        SELECT channel_id, 'request_approval' AS route_kind FROM gard_request_approval_channels
                        UNION
                        SELECT channel_id, 'hourly_post' AS route_kind FROM gard_hourly_channels
                        UNION
                        SELECT channel_id, 'hourly_post' AS route_kind FROM gard_hourly_feature_channels
                        UNION
                        SELECT channel_id, 'link_rotate' AS route_kind FROM gard_link_rotate_channels
                    ) configured
                """)
                main_channel_value = await c.fetchval(
                    "SELECT value FROM gard_settings WHERE key='main_channel_id'"
                )
                if main_channel_value:
                    try:
                        channels.append({"channel_id": int(main_channel_value), "route_kind": "main"})
                    except (TypeError, ValueError):
                        raise RuntimeError("Saved Main Channel ID is invalid; fix it before starting GarD.")

                invites = await c.fetch("""
                    SELECT channel_id, invite_link, route_kind, audience_user_id FROM (
                        SELECT channel_id, invite_link, channel_type AS route_kind,
                               NULL::bigint AS audience_user_id FROM gard_channels
                        UNION
                        SELECT channel_id, invite_link, 'request_approval' AS route_kind,
                               NULL::bigint AS audience_user_id FROM gard_request_approval_channels
                        UNION
                        SELECT channel_id, invite_link, 'main_invite' AS route_kind,
                               user_id AS audience_user_id FROM gard_main_invites
                    ) configured
                """)
                messages = await c.fetch(
                    "SELECT user_id, chat_id, message_id FROM gard_user_posts"
                )

                await c.execute("DELETE FROM public.gard_channel_routes WHERE owner_id=$1", owner_id)
                await c.execute("DELETE FROM public.gard_invite_routes WHERE owner_id=$1", owner_id)

                for item in channels:
                    await c.execute("""
                        INSERT INTO public.gard_channel_routes(channel_id, owner_id, route_kind)
                        VALUES($1, $2, $3) ON CONFLICT(channel_id) DO NOTHING
                    """, item["channel_id"], owner_id, item["route_kind"])
                    saved_owner = await c.fetchval(
                        "SELECT owner_id FROM public.gard_channel_routes WHERE channel_id=$1",
                        item["channel_id"]
                    )
                    if saved_owner is None or int(saved_owner) != owner_id:
                        raise RuntimeError(
                            f"Channel {item['channel_id']} is configured by more than one GarD owner. "
                            "Resolve the duplicate channel assignment before starting the bot."
                        )

                for item in invites:
                    await c.execute("""
                        INSERT INTO public.gard_invite_routes(
                            invite_link, owner_id, channel_id, route_kind, audience_user_id
                        ) VALUES($1, $2, $3, $4, $5)
                        ON CONFLICT(invite_link) DO NOTHING
                    """, item["invite_link"], owner_id, item["channel_id"],
                         item["route_kind"], item["audience_user_id"])
                    saved_owner = await c.fetchval(
                        "SELECT owner_id FROM public.gard_invite_routes WHERE invite_link=$1",
                        item["invite_link"]
                    )
                    if saved_owner is None or int(saved_owner) != owner_id:
                        raise RuntimeError(
                            "An invite link is configured in more than one GarD workspace. "
                            "Resolve the duplicate invite link before starting the bot."
                        )

                for item in messages:
                    await c.execute("""
                        INSERT INTO public.gard_message_routes(chat_id, message_id, user_id, owner_id)
                        VALUES($1, $2, $3, $4)
                        ON CONFLICT(chat_id, message_id) DO NOTHING
                    """, item["chat_id"], item["message_id"], item["user_id"], owner_id)
                    saved_owner = await c.fetchval(
                        "SELECT owner_id FROM public.gard_message_routes WHERE chat_id=$1 AND message_id=$2",
                        item["chat_id"], item["message_id"]
                    )
                    if saved_owner is None or int(saved_owner) != owner_id:
                        raise RuntimeError(
                            f"Telegram message {item['message_id']} is mapped to multiple workspaces."
                        )


async def get_all_started_user_ids():
    """Return only the personal Main Owner audience for broadcasts."""
    main_owner_id = current_data_owner_id()
    if main_owner_id is None or current_tenant_id() is not None or current_owner_id() != main_owner_id:
        raise PermissionError("Only the Main Owner can broadcast to the personal audience.")
    async with tenant_context(None, main_owner_id):
        async with acquire() as c:
            rows = await c.fetch("""
                SELECT user_id FROM gard_users
                WHERE started_bot=TRUE AND is_blocked=FALSE AND user_id <> $1
                ORDER BY user_id
            """, int(main_owner_id))
            return [int(row["user_id"]) for row in rows]


async def mark_user_blocked_for_all(user_id):
    """Mark a blocked recipient only in the Main Owner's audience records."""
    main_owner_id = current_data_owner_id()
    if main_owner_id is None or current_tenant_id() is not None or current_owner_id() != main_owner_id:
        raise PermissionError("Only the Main Owner can update audience status.")
    async with tenant_context(None, main_owner_id):
        async with acquire() as c:
            await c.execute(
                "UPDATE gard_users SET is_blocked=TRUE WHERE user_id=$1",
                int(user_id)
            )


async def get_all_audience_users():
    """Return audience records from the personal Main Owner workspace only."""
    main_owner_id = current_data_owner_id()
    if main_owner_id is None or current_tenant_id() is not None or current_owner_id() != main_owner_id:
        raise PermissionError("Only the Main Owner can inspect the personal audience.")
    async with tenant_context(None, main_owner_id):
        async with acquire() as c:
            rows = await c.fetch("""
                SELECT user_id, username, first_name, joined_at, last_seen, is_blocked, started_bot
                FROM gard_users WHERE user_id <> $1
                ORDER BY joined_at DESC, user_id DESC
            """, int(main_owner_id))
            result = [dict(row) for row in rows]
            for item in result:
                item["owner_id"] = main_owner_id
            return result


async def get_owner_workspace_snapshot(owner_id):
    main_owner_id = current_data_owner_id()
    if main_owner_id is None or current_tenant_id() is not None or current_owner_id() != main_owner_id:
        raise PermissionError("Only the Main Owner can inspect workspace settings.")
    owner_id = int(owner_id)
    if owner_id != main_owner_id and owner_id not in await get_all_admin_ids():
        return None
    tenant_id = None if owner_id == main_owner_id else owner_id
    async with tenant_context(tenant_id, owner_id):
        async with acquire() as c:
            force_channels = await c.fetch("""
                SELECT channel_id, channel_name, invite_link
                FROM gard_channels WHERE channel_type='force'
                ORDER BY position, channel_id
            """)
            request_channels = await c.fetch("""
                SELECT channel_id, channel_name, invite_link
                FROM gard_request_approval_channels ORDER BY added_at, channel_id
            """)
            link_channels = await c.fetch("""
                SELECT channel_id, channel_name, channel_type, current_invite_link
                FROM gard_link_rotate_channels ORDER BY added_at, channel_id
            """)
            hourly_channels = await c.fetch("""
                SELECT DISTINCT channel_id, channel_name
                FROM (
                    SELECT channel_id, channel_name FROM gard_hourly_channels
                    UNION
                    SELECT channel_id, channel_name FROM gard_hourly_feature_channels
                ) channels ORDER BY channel_id
            """)
            settings_rows = await c.fetch("SELECT key, value FROM gard_settings ORDER BY key")
            audience_count = await c.fetchval(
                "SELECT COUNT(*) FROM gard_users WHERE user_id <> $1",
                owner_id
            )
            hourly_post_count = await c.fetchval("SELECT COUNT(*) FROM gard_hourly_posts")
            link_post_count = await c.fetchval("SELECT COUNT(*) FROM gard_link_rotate_posts")
            request_count = await c.fetchval("SELECT COUNT(*) FROM gard_requests")
            return {
                "owner_id": owner_id,
                "audience_count": int(audience_count or 0),
                "force_channels": [dict(row) for row in force_channels],
                "request_channels": [dict(row) for row in request_channels],
                "link_channels": [dict(row) for row in link_channels],
                "hourly_channels": [dict(row) for row in hourly_channels],
                "settings": {row["key"]: row["value"] for row in settings_rows},
                "hourly_post_count": int(hourly_post_count or 0),
                "link_post_count": int(link_post_count or 0),
                "request_count": int(request_count or 0),
            }


async def get_audience_user_for_owner(owner_id, user_id):
    main_owner_id = current_data_owner_id()
    if main_owner_id is None or current_tenant_id() is not None or current_owner_id() != main_owner_id:
        raise PermissionError("Only the Main Owner can inspect another owner's audience.")
    tenant_id = None if int(owner_id) == main_owner_id else int(owner_id)
    async with tenant_context(tenant_id, int(owner_id)):
        return await get_user(int(user_id))
