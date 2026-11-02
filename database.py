
import os
import aiosqlite
from dotenv import load_dotenv

load_dotenv()

DATABASE_PATH = os.getenv("DATABASE_PATH", "data/gard.db")


async def init_db():
    os.makedirs(os.path.dirname(DATABASE_PATH) or ".", exist_ok=True)

    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                is_blocked INTEGER DEFAULT 0
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id INTEGER UNIQUE NOT NULL,
                channel_name TEXT,
                invite_link TEXT NOT NULL,
                channel_type TEXT NOT NULL,
                position INTEGER
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS user_requests (
                user_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                request_received INTEGER DEFAULT 0,
                received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, channel_id)
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)

        await db.commit()


# ---------------- USERS ----------------

async def save_user(user_id, username=None, first_name=None):
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("""
            INSERT INTO users (user_id, username, first_name)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name
        """, (user_id, username, first_name))

        await db.commit()


async def get_total_users():
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            "SELECT COUNT(*) FROM users"
        )
        result = await cursor.fetchone()
        return result[0]


async def get_all_user_ids():
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            "SELECT user_id FROM users WHERE is_blocked = 0"
        )
        rows = await cursor.fetchall()
        return [row[0] for row in rows]


async def mark_user_blocked(user_id):
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "UPDATE users SET is_blocked = 1 WHERE user_id = ?",
            (user_id,)
        )
        await db.commit()


async def mark_user_active(user_id):
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "UPDATE users SET is_blocked = 0 WHERE user_id = ?",
            (user_id,)
        )
        await db.commit()


async def get_user_stats():
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute("""
            SELECT
                COUNT(*),
                SUM(CASE WHEN is_blocked = 0 THEN 1 ELSE 0 END),
                SUM(CASE WHEN is_blocked = 1 THEN 1 ELSE 0 END),
                SUM(
                    CASE
                        WHEN joined_at >= datetime('now', '-1 day')
                        THEN 1 ELSE 0
                    END
                )
            FROM users
        """)

        row = await cursor.fetchone()

        return {
            "total": row[0] or 0,
            "active": row[1] or 0,
            "blocked": row[2] or 0,
            "new_24h": row[3] or 0
        }


# ---------------- FORCE CHANNELS ----------------

async def get_force_channels():
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row

        cursor = await db.execute("""
            SELECT channel_id, channel_name, invite_link, position
            FROM channels
            WHERE channel_type = 'force'
            ORDER BY position ASC
        """)

        return await cursor.fetchall()


async def add_force_channel(channel_id, channel_name, invite_link):
    async with aiosqlite.connect(DATABASE_PATH) as db:

        cursor = await db.execute("""
            SELECT COUNT(*)
            FROM channels
            WHERE channel_type = 'force'
        """)

        count = (await cursor.fetchone())[0]

        if count >= 4:
            return False, "Maximum 4 force channels allowed."

        cursor = await db.execute("""
            SELECT channel_id
            FROM channels
            WHERE channel_id = ?
        """, (channel_id,))

        if await cursor.fetchone():
            return False, "This channel already exists."

        await db.execute("""
            INSERT INTO channels (
                channel_id,
                channel_name,
                invite_link,
                channel_type,
                position
            )
            VALUES (?, ?, ?, 'force', ?)
        """, (channel_id, channel_name, invite_link, count + 1))

        await db.commit()

        return True, "Channel added successfully."


async def remove_force_channel(channel_id):
    async with aiosqlite.connect(DATABASE_PATH) as db:

        await db.execute("""
            DELETE FROM channels
            WHERE channel_id = ? AND channel_type = 'force'
        """, (channel_id,))

        cursor = await db.execute("""
            SELECT channel_id
            FROM channels
            WHERE channel_type = 'force'
            ORDER BY position ASC
        """)

        rows = await cursor.fetchall()

        for position, row in enumerate(rows, start=1):
            await db.execute("""
                UPDATE channels
                SET position = ?
                WHERE channel_id = ?
            """, (position, row[0]))

        await db.commit()


async def update_force_channel(channel_id, channel_name, invite_link):
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute("""
            UPDATE channels
            SET channel_name = ?, invite_link = ?
            WHERE channel_id = ? AND channel_type = 'force'
        """, (channel_name, invite_link, channel_id))

        await db.commit()

        return cursor.rowcount > 0


# ---------------- MAIN CHANNEL ----------------

async def save_main_channel_link(invite_link):
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("""
            INSERT INTO settings (key, value)
            VALUES ('main_channel_invite', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """, (invite_link,))

        await db.commit()


async def get_main_channel_link():
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute("""
            SELECT value
            FROM settings
            WHERE key = 'main_channel_invite'
        """)

        row = await cursor.fetchone()
        return row[0] if row else None


async def remove_main_channel_link():
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("""
            DELETE FROM settings
            WHERE key = 'main_channel_invite'
        """)

        await db.commit()


# ---------------- INSTRUCTIONS ----------------

async def save_instructions(instructions):
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("""
            INSERT INTO settings (key, value)
            VALUES ('instructions', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """, (instructions,))

        await db.commit()


async def get_instructions():
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute("""
            SELECT value
            FROM settings
            WHERE key = 'instructions'
        """)

        row = await cursor.fetchone()
        return row[0] if row else ""


# ---------------- JOIN REQUEST TRACKING ----------------

async def save_user_request(user_id, channel_id):
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("""
            INSERT INTO user_requests (
                user_id,
                channel_id,
                request_received
            )
            VALUES (?, ?, 1)
            ON CONFLICT(user_id, channel_id)
            DO UPDATE SET
                request_received = 1,
                received_at = CURRENT_TIMESTAMP
        """, (user_id, channel_id))

        await db.commit()


async def get_user_requests(user_id):
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute("""
            SELECT channel_id
            FROM user_requests
            WHERE user_id = ? AND request_received = 1
        """, (user_id,))

        rows = await cursor.fetchall()
        return [row[0] for row in rows]


# ---------------- USER MESSAGE TRACKING ----------------

async def save_user_message(user_id, chat_id, message_id):
    key = f"user_message_{user_id}"
    value = f"{chat_id}:{message_id}"

    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("""
            INSERT INTO settings (key, value)
            VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """, (key, value))

        await db.commit()


async def get_user_message(user_id):
    key = f"user_message_{user_id}"

    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute("""
            SELECT value
            FROM settings
            WHERE key = ?
        """, (key,))

        row = await cursor.fetchone()

        if not row:
            return None

        try:
            chat_id, message_id = row[0].split(":")
            return int(chat_id), int(message_id)
        except (ValueError, AttributeError):
            return None
