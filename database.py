
import os
import aiosqlite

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


async def save_user(user_id, username, first_name):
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
            "SELECT COUNT(*) FROM users WHERE is_blocked = 0"
        )
        result = await cursor.fetchone()
        return result[0]

async def get_force_channels():
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row

        cursor = await db.execute("""
            SELECT * FROM channels
            WHERE channel_type = 'force'
            ORDER BY position ASC
        """)

        return await cursor.fetchall()


async def add_force_channel(channel_id, channel_name, invite_link):
    async with aiosqlite.connect(DATABASE_PATH) as db:

        cursor = await db.execute("""
            SELECT COUNT(*) FROM channels
            WHERE channel_type = 'force'
        """)

        count = (await cursor.fetchone())[0]

        if count >= 4:
            return False, "Maximum 4 channels allowed."

        cursor = await db.execute("""
            SELECT 1 FROM channels WHERE channel_id = ?
        """, (channel_id,))

        if await cursor.fetchone():
            return False, "This channel is already configured."

        position = count + 1

        await db.execute("""
            INSERT INTO channels
            (channel_id, channel_name, invite_link, channel_type, position)
            VALUES (?, ?, ?, 'force', ?)
        """, (channel_id, channel_name, invite_link, position))

        await db.commit()

        return True, "Channel added successfully."


async def remove_force_channel(channel_id):
    async with aiosqlite.connect(DATABASE_PATH) as db:

        await db.execute("""
            DELETE FROM channels
            WHERE channel_id = ? AND channel_type = 'force'
        """, (channel_id,))

        await db.execute("""
            UPDATE channels
            SET position = (
                SELECT COUNT(*)
                FROM channels AS c2
                WHERE c2.channel_type = 'force'
                AND c2.position <= channels.position
            )
            WHERE channel_type = 'force'
        """)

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
