import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

import database as db

log = logging.getLogger("gard.link_rotate")
IST = ZoneInfo("Asia/Kolkata")
ROTATION_MINUTES = 5
WORKER_POLL_SECONDS = 5
RETRY_SECONDS = 30
ROTATION_LOCKS = {}


class LinkRotateFlow(StatesGroup):
    add_channel = State()
    upload_content = State()
    upload_button = State()
    upload_confirm = State()


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def btn(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def link_rotate_home_keyboard():
    # Keep the controls simple: Channel, Upload Post, Notify, then Back.
    return kb([
        [btn("Channel", "lr:channels"), btn("Upload Post", "lr:upload")],
        [btn("Notify", "lr:notify")],
        [btn("Back", "owner_back")],
    ])


async def init_link_rotate_tables():
    """Create isolated Link Rotate tables using GarD's shared PostgreSQL pool."""
    async with db.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS gard_link_rotate_channels (
                channel_id BIGINT PRIMARY KEY,
                channel_name TEXT NOT NULL,
                channel_type TEXT NOT NULL CHECK(channel_type IN ('public','private')),
                current_invite_link TEXT NOT NULL,
                pending_invite_link TEXT,
                added_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_rotated_at TIMESTAMPTZ,
                next_rotation_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '5 minutes'),
                source TEXT NOT NULL DEFAULT 'channel' CHECK(source IN ('channel','upload'))
            )
        """)
        await conn.execute("""
            ALTER TABLE gard_link_rotate_channels
            ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'channel'
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS gard_link_rotate_upload_destinations (
                channel_id BIGINT PRIMARY KEY,
                added_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS gard_link_rotate_posts (
                post_id BIGSERIAL PRIMARY KEY,
                channel_id BIGINT NOT NULL
                    REFERENCES gard_link_rotate_channels(channel_id) ON DELETE CASCADE,
                message_chat_id BIGINT NOT NULL,
                message_id BIGINT NOT NULL,
                button_text TEXT NOT NULL,
                content_type TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(channel_id, message_id)
            )
        """)
        await conn.execute("""
            DELETE FROM gard_link_rotate_upload_destinations u
            WHERE NOT EXISTS (
                SELECT 1 FROM gard_link_rotate_channels c
                WHERE c.channel_id=u.channel_id
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS gard_link_rotate_due_idx
            ON gard_link_rotate_channels(next_rotation_at)
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS gard_link_rotate_posts_channel_idx
            ON gard_link_rotate_posts(channel_id)
        """)


async def get_link_rotate_channels():
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT channel_id, channel_name, channel_type, current_invite_link,
                   pending_invite_link, added_at, last_rotated_at, next_rotation_at
            FROM gard_link_rotate_channels
            WHERE source='channel'
            ORDER BY added_at, channel_id
        """)
        return [dict(row) for row in rows]


async def get_upload_destination_channels():
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT c.channel_id, c.channel_name, c.channel_type, c.current_invite_link,
                   c.pending_invite_link, c.added_at, c.last_rotated_at, c.next_rotation_at,
                   c.source
            FROM gard_link_rotate_upload_destinations u
            JOIN gard_link_rotate_channels c ON c.channel_id=u.channel_id
            ORDER BY u.added_at, c.channel_id
        """)
        return [dict(row) for row in rows]


async def add_upload_destination(channel_id):
    async with db.acquire() as conn:
        result = await conn.execute("""
            INSERT INTO gard_link_rotate_upload_destinations(channel_id)
            VALUES($1) ON CONFLICT(channel_id) DO NOTHING
        """, channel_id)
        return result.endswith("1")


async def remove_upload_destination(channel_id):
    async with db.acquire() as conn:
        result = await conn.fetchrow("""
            DELETE FROM gard_link_rotate_upload_destinations
            WHERE channel_id=$1
            RETURNING channel_id
        """, channel_id)
        return dict(result) if result else None

async def get_link_rotate_channel(channel_id):
    async with db.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT channel_id, channel_name, channel_type, current_invite_link,
                   pending_invite_link, added_at, last_rotated_at, next_rotation_at, source
            FROM gard_link_rotate_channels
            WHERE channel_id=$1
        """, channel_id)
        return dict(row) if row else None


async def add_link_rotate_channel(channel_id, channel_name, channel_type, invite_link, source='channel'):
    async with db.acquire() as conn:
        async with conn.transaction():
            if not await db._register_channel_route(conn, channel_id, "link_rotate"):
                return False
            result = await conn.execute("""
                INSERT INTO gard_link_rotate_channels(
                    channel_id, channel_name, channel_type, current_invite_link,
                    next_rotation_at, source
                )
                VALUES($1, $2, $3, $4, NOW() + INTERVAL '5 minutes', $5)
                ON CONFLICT(channel_id) DO NOTHING
            """, channel_id, channel_name, channel_type, invite_link, source)
            return result.endswith("1")


async def remove_link_rotate_channel(channel_id):
    async with db.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow("""
                SELECT channel_id, channel_name, current_invite_link, pending_invite_link
                FROM gard_link_rotate_channels
                WHERE channel_id=$1
                FOR UPDATE
            """, channel_id)
            if not row:
                return None
            await conn.execute(
                "DELETE FROM gard_link_rotate_channels WHERE channel_id=$1",
                channel_id
            )
    await db.release_channel_route(channel_id)
    return dict(row)


async def get_link_rotate_posts(channel_id):
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT post_id, channel_id, message_chat_id, message_id,
                   button_text, content_type, created_at
            FROM gard_link_rotate_posts
            WHERE channel_id=$1
            ORDER BY created_at DESC, post_id DESC
        """, channel_id)
        return [dict(row) for row in rows]


async def add_link_rotate_post(channel_id, message_chat_id, message_id, button_text, content_type):
    async with db.acquire() as conn:
        return await conn.fetchval("""
            INSERT INTO gard_link_rotate_posts(
                channel_id, message_chat_id, message_id, button_text, content_type
            )
            VALUES($1, $2, $3, $4, $5)
            ON CONFLICT(channel_id, message_id) DO UPDATE SET
                button_text=EXCLUDED.button_text,
                content_type=EXCLUDED.content_type
            RETURNING post_id
        """, channel_id, message_chat_id, message_id, button_text, content_type)


async def delete_link_rotate_post(post_id):
    async with db.acquire() as conn:
        await conn.execute(
            "DELETE FROM gard_link_rotate_posts WHERE post_id=$1",
            post_id
        )


async def set_pending_link(channel_id, invite_link):
    async with db.acquire() as conn:
        await conn.execute("""
            UPDATE gard_link_rotate_channels
            SET pending_invite_link=$2
            WHERE channel_id=$1
        """, channel_id, invite_link)


async def schedule_link_rotate_retry(channel_id):
    async with db.acquire() as conn:
        await conn.execute("""
            UPDATE gard_link_rotate_channels
            SET next_rotation_at=NOW() + ($2 * INTERVAL '1 second')
            WHERE channel_id=$1
        """, channel_id, RETRY_SECONDS)


async def commit_link_rotation(channel_id):
    async with db.acquire() as conn:
        await conn.execute("""
            UPDATE gard_link_rotate_channels
            SET current_invite_link=pending_invite_link,
                pending_invite_link=NULL,
                last_rotated_at=NOW(),
                next_rotation_at=NOW() + ($2 * INTERVAL '1 minute')
            WHERE channel_id=$1 AND pending_invite_link IS NOT NULL
        """, channel_id, ROTATION_MINUTES)


async def due_link_rotate_channels():
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT channel_id
            FROM gard_link_rotate_channels
            WHERE next_rotation_at <= NOW()
            ORDER BY next_rotation_at, channel_id
            LIMIT 25
        """)
        return [row["channel_id"] for row in rows]


def invite_keyboard(button_text, invite_link):
    return kb([[InlineKeyboardButton(text=button_text, url=invite_link)]])


def _already_revoked_error(exc):
    value = str(exc).lower()
    return any(term in value for term in (
        "invite_hash_invalid",
        "invite_hash_expired",
        "invite link is not valid",
        "invite link has expired",
        "already revoked",
    ))


def _missing_post_error(exc):
    value = str(exc).lower()
    return any(term in value for term in (
        "message to edit not found",
        "message can't be edited",
        "message_id_invalid",
        "message not found",
    ))


async def rotate_channel_now(bot: Bot, channel_id: int):
    """Rotate one channel safely; keep the old link valid until posts are synced."""
    lock = ROTATION_LOCKS.setdefault(channel_id, asyncio.Lock())
    async with lock:
        channel = await get_link_rotate_channel(channel_id)
        if not channel:
            return False, "Channel is no longer configured."

        pending = channel.get("pending_invite_link")
        if not pending:
            try:
                created = await db.current_bot(bot).create_chat_invite_link(
                    chat_id=channel_id,
                    name="GarD Link Rotate",
                )
                pending = created.invite_link
                await set_pending_link(channel_id, pending)
            except Exception as exc:
                log.exception("Could not create a new invite link for channel %s", channel_id)
                await schedule_link_rotate_retry(channel_id)
                return False, f"Could not create a new invite link: {exc}"

        posts = await get_link_rotate_posts(channel_id)
        failed = False

        for post in posts:
            try:
                await db.current_bot(bot).edit_message_reply_markup(
                    chat_id=post["message_chat_id"],
                    message_id=post["message_id"],
                    reply_markup=invite_keyboard(post["button_text"], pending),
                )
            except TelegramBadRequest as exc:
                if "message is not modified" in str(exc).lower():
                    continue
                if _missing_post_error(exc):
                    # A deleted or no-longer-editable Telegram post should not block
                    # rotation for every other post in this channel.
                    await delete_link_rotate_post(post["post_id"])
                    log.info("Removed stale Link Rotate post record %s", post["post_id"])
                    continue
                failed = True
                log.warning("Could not update Link Rotate post %s: %s", post["post_id"], exc)
            except TelegramForbiddenError as exc:
                failed = True
                log.warning("Permission error updating Link Rotate post %s: %s", post["post_id"], exc)
            except Exception:
                failed = True
                log.exception("Unexpected error updating Link Rotate post %s", post["post_id"])

        if failed:
            # The old link stays active while failed post updates are retried.
            await schedule_link_rotate_retry(channel_id)
            return False, "Some posts could not be updated. The old link remains active; retry scheduled."

        old_link = channel.get("current_invite_link")
        if old_link and old_link != pending:
            try:
                await db.current_bot(bot).revoke_chat_invite_link(
                    chat_id=channel_id,
                    invite_link=old_link,
                )
            except TelegramBadRequest as exc:
                if not _already_revoked_error(exc):
                    log.warning("Could not revoke previous invite link for channel %s: %s", channel_id, exc)
                    await schedule_link_rotate_retry(channel_id)
                    return False, "Posts were updated, but the previous link could not be revoked. Retry scheduled."
            except Exception:
                log.exception("Could not revoke previous invite link for channel %s", channel_id)
                await schedule_link_rotate_retry(channel_id)
                return False, "Posts were updated, but revoking the previous link failed. Retry scheduled."

        await commit_link_rotation(channel_id)
        log.info("Rotated invite link for channel %s", channel_id)
        return True, "Invite link rotated and mapped posts updated."


def _fmt_time(value):
    if not value:
        return "Not yet"
    return value.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")


def link_rotate_router(bot: Bot, owner_id: int, owner_ids=None) -> Router:
    authorized_owner_ids = {int(owner_id)}
    if owner_ids:
        authorized_owner_ids.update(int(value) for value in owner_ids)
    router = Router(name="gard-link-rotate")

    def is_owner(user_id):
        return int(user_id) in authorized_owner_ids and db.current_tenant_id() is None

    async def show_home(target):
        await target.edit_text(
            "LINK ROTATE\n\n"
            "Automatically refresh Telegram invite buttons on your published posts.\n"
            "Each configured destination receives a fresh invite link every 5 minutes.\n\n"
            "CHANNEL\nManage rotation channels here: add, view, remove, or rotate a link manually.\n\n"
            "UPLOAD POST\nMaintain a separate destination list, prepare a post, review its preview, and confirm before publishing.\n\n"
            "NOTIFY\nChoose whether new Link Rotate posts notify channel subscribers. Open Notify and select ON or OFF.\n\n"
            "SETUP REQUIREMENTS\nThe bot must be an administrator with Post Messages and Invite Users permissions. Keep the bot running for automatic updates.",
            reply_markup=link_rotate_home_keyboard(),
        )

    async def show_notify(target):
        current = "ON" if await db.get_notify_setting("link_rotate") else "OFF"
        await target.edit_text(
            "NOTIFY\n\n"
            f"Current setting: {current}\n\n"
            "Choose whether Telegram should send a notification when Link Rotate publishes a post.\n\n"
            "ON: Notify channel subscribers.\nOFF: Publish silently without a notification.",
            reply_markup=kb([
                [btn("ON", "lr:notify:set:on"), btn("OFF", "lr:notify:set:off")],
                [btn("Back", "lr:home")]
            ])
        )

    async def show_channels(target):
        channels = await get_link_rotate_channels()
        rows = [
            [btn(ch["channel_name"][:32], f"lr:channel:{ch['channel_id']}")]
            for ch in channels
        ]
        rows.append([btn("Add Channel", "lr:add")])
        rows.append([btn("Back", "lr:home")])
        text = "CHANNELS\n\nSelect a channel to view its settings or remove it."
        if not channels:
            text = (
                "CHANNELS\n\nNo channels added yet.\n\n"
                "Select Add Channel to connect your first public or private channel."
            )
        text += (
            "\n\nSETUP GUIDE\n\n"
            "1. Select Add Channel.\n"
            "2. Send @channelname for a public channel or the numeric ID for a private channel.\n"
            "3. Make GarD an administrator with Post Messages and Invite Users permissions.\n"
            "4. Open a channel to review its status or remove it."
        )
        await target.edit_text(text, reply_markup=kb(rows))

    async def show_channel(target, channel_id):
        channel = await get_link_rotate_channel(channel_id)
        if not channel:
            await target.edit_text(
                "Channel not found.",
                reply_markup=kb([[btn("Back", "lr:channels")]]),
            )
            return
        posts = await get_link_rotate_posts(channel_id)
        text = (
            f"CHANNEL: {channel['channel_name']}\n"
            f"Type: {channel['channel_type'].title()}\n"
            f"Rotation: Every {ROTATION_MINUTES} minutes\n"
            f"Posts linked: {len(posts)}\n"
            f"Last rotation: {_fmt_time(channel['last_rotated_at'])}\n"
            f"Next rotation: {_fmt_time(channel['next_rotation_at'])}\n\n"
            f"Current invite link:\n{channel['current_invite_link']}"
        )
        if channel.get("pending_invite_link"):
            text += "\n\nA link update is pending. The old link remains valid until all posts are synchronized."
        await target.edit_text(
            text,
            reply_markup=kb([
                [btn("Rotate Now", f"lr:rotate:{channel_id}")],
                [btn("Remove Channel", f"lr:remove_confirm:{channel_id}")],
                [btn("Back", "lr:channels")],
            ]),
            disable_web_page_preview=True,
        )

    async def show_upload_selection(target, selected_ids):
        channels = await get_upload_destination_channels()
        selected = set(selected_ids or [])
        rows = []
        for channel in channels:
            mark = "✓ " if channel["channel_id"] in selected else ""
            rows.append([
                btn(
                    f"{mark}{channel['channel_name']}"[:32],
                    f"lr:select:{channel['channel_id']}",
                )
            ])
        rows.append([btn("Add Channel", "lr:upload_add"), btn("Manage Channels", "lr:upload_channels")])
        rows.append([btn("Continue", "lr:upload_continue")])
        rows.append([btn("Back", "lr:home")])
        await target.edit_text(
            "UPLOAD POST — DESTINATIONS\n\n"
            "Choose the channels where this post should be published.\n\n"
            "• Tap a channel to select or deselect it.\n"
            "• You can select more than one destination.\n"
            "• Select Continue when your selection is ready.\n\n"
            "The post will not be published until you review the preview and confirm.",
            reply_markup=kb(rows),
        )

    @router.callback_query(F.data == "lr:home")
    async def home(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await state.clear()
        await show_home(call.message)
        await call.answer()

    @router.callback_query(F.data == "lr:notify")
    async def notify_menu(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await show_notify(call.message)
        await call.answer()

    @router.callback_query(F.data.startswith("lr:notify:set:"))
    async def notify_set(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        value = call.data.rsplit(":", 1)[1]
        if value not in ("on", "off"):
            return await call.answer("Invalid notification setting.", show_alert=True)
        await db.set_notify_setting("link_rotate", value == "on")
        await show_notify(call.message)
        await call.answer(f"Notify {value.upper()}")

    @router.callback_query(F.data == "lr:channels")
    async def channels(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await state.clear()
        await show_channels(call.message)
        await call.answer()

    @router.callback_query(F.data == "lr:add")
    async def add_channel_start(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await state.clear()
        await state.set_state(LinkRotateFlow.add_channel)
        await call.message.edit_text(
            "ADD CHANNEL\n\n"
            "Send the public channel username (for example, @mychannel) "
            "or the private channel ID (for example, -1001234567890).\n\n"
            "The bot must already be an administrator with permission to invite users and post messages.",
            reply_markup=kb([[btn("Back", "lr:channels")]]),
        )
        await call.answer()

    @router.message(LinkRotateFlow.add_channel)
    async def add_channel_save(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        raw = (message.text or "").strip()
        if not raw:
            return await message.answer("Send a channel username or numeric channel ID.")
        try:
            chat_ref = int(raw) if raw.lstrip("-").isdigit() else raw
            channel = await db.current_bot(bot).get_chat(chat_ref)
            if channel.type != "channel":
                return await message.answer("This is not a Telegram channel. Send a channel username or channel ID.")
            member = await db.current_bot(bot).get_chat_member(channel.id, db.current_bot(bot).id)
            if member.status not in ("administrator", "creator"):
                return await message.answer("Please make the bot an administrator in this channel first.")
            if member.status != "creator" and not getattr(member, "can_invite_users", False):
                return await message.answer("The bot needs the Invite Users permission to rotate invite links.")
            if member.status != "creator" and not getattr(member, "can_post_messages", False):
                return await message.answer("The bot needs the Post Messages permission to publish channel posts.")
            add_source = (await state.get_data()).get("lr_add_source", "channel")
            channel_type = "public" if channel.username else "private"
            existing = await get_link_rotate_channel(channel.id)

            if add_source == "upload":
                if existing:
                    # Reuse the existing rotation record without changing the Channel list.
                    added = await add_upload_destination(channel.id)
                    if not added:
                        await state.clear()
                        return await message.answer(
                            "This channel is already in the Upload Post destination list.",
                            reply_markup=kb([[btn("Back", "lr:upload_channels")]]),
                        )
                else:
                    invite = await db.current_bot(bot).create_chat_invite_link(
                        chat_id=channel.id,
                        name="GarD Upload Post",
                    )
                    created = await add_link_rotate_channel(
                        channel.id,
                        channel.title or str(channel.id),
                        channel_type,
                        invite.invite_link,
                        source="upload",
                    )
                    if not created:
                        with suppress(Exception):
                            await db.current_bot(bot).revoke_chat_invite_link(chat_id=channel.id, invite_link=invite.invite_link)
                        return await message.answer("Could not register this destination. Please try again.")
                    await add_upload_destination(channel.id)
            else:
                if existing:
                    await state.clear()
                    return await message.answer(
                        "This channel is already added.",
                        reply_markup=kb([[btn("Back to Channels", "lr:channels")]]),
                    )
                invite = await db.current_bot(bot).create_chat_invite_link(
                    chat_id=channel.id,
                    name="GarD Link Rotate",
                )
                added = await add_link_rotate_channel(
                    channel.id,
                    channel.title or str(channel.id),
                    channel_type,
                    invite.invite_link,
                    source="channel",
                )
                if not added:
                    with suppress(Exception):
                        await db.current_bot(bot).revoke_chat_invite_link(chat_id=channel.id, invite_link=invite.invite_link)
                    return await message.answer(
                        "This channel is already added.",
                        reply_markup=kb([[btn("Back to Channels", "lr:channels")]]),
                    )
        except Exception as exc:
            log.exception("Could not add Link Rotate channel")
            return await message.answer(
                "Could not add this channel. Check the channel ID and bot administrator permissions, then try again."
            )

        await state.clear()
        await message.answer(
            f"Channel added successfully.\n\n"
            f"Name: {channel.title or channel.id}\n"
            f"Type: {channel_type.title()}\n"
            f"Automatic invite-link rotation starts within {ROTATION_MINUTES} minutes.",
            reply_markup=kb([[btn("Back", "lr:upload_channels" if add_source == "upload" else "lr:channels")]]),
        )

    @router.callback_query(F.data.startswith("lr:channel:"))
    async def channel_detail(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await state.clear()
        try:
            channel_id = int(call.data.split(":", 2)[2])
        except (ValueError, IndexError):
            return await call.answer("Invalid channel.", show_alert=True)
        await show_channel(call.message, channel_id)
        await call.answer()

    @router.callback_query(F.data.startswith("lr:rotate:"))
    async def rotate_now(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            channel_id = int(call.data.split(":", 2)[2])
        except (ValueError, IndexError):
            return await call.answer("Invalid channel.", show_alert=True)
        ok, result = await rotate_channel_now(bot, channel_id)
        await show_channel(call.message, channel_id)
        if not ok:
            log.warning("Manual Link Rotate did not complete for %s: %s", channel_id, result)
        await call.answer(result, show_alert=not ok)

    @router.callback_query(F.data.startswith("lr:remove_confirm:"))
    async def remove_confirm(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            channel_id = int(call.data.split(":", 2)[2])
        except (ValueError, IndexError):
            return await call.answer("Invalid channel.", show_alert=True)
        channel = await get_link_rotate_channel(channel_id)
        if not channel:
            return await call.answer("Channel not found.", show_alert=True)
        posts = await get_link_rotate_posts(channel_id)
        await call.message.edit_text(
            f"REMOVE CHANNEL?\n\n"
            f"{channel['channel_name']}\n\n"
            f"This stops rotation and removes the channel from Link Rotate. "
            f"The {len(posts)} Telegram post(s) will remain in the channel, but their managed invite buttons will no longer work after the invite link is revoked.\n\n"
            "Do you want to continue?",
            reply_markup=kb([
                [btn("Confirm Remove", f"lr:remove_yes:{channel_id}"), btn("Cancel", f"lr:channel:{channel_id}")],
            ]),
        )
        await call.answer()

    @router.callback_query(F.data.startswith("lr:remove_yes:"))
    async def remove_yes(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            channel_id = int(call.data.split(":", 2)[2])
        except (ValueError, IndexError):
            return await call.answer("Invalid channel.", show_alert=True)
        channel = await get_link_rotate_channel(channel_id)
        if not channel:
            return await call.answer("Channel not found.", show_alert=True)
        revoke_failed = False
        for invite_link in (channel.get("pending_invite_link"), channel.get("current_invite_link")):
            if not invite_link:
                continue
            try:
                await db.current_bot(bot).revoke_chat_invite_link(chat_id=channel_id, invite_link=invite_link)
            except TelegramBadRequest as exc:
                if not _already_revoked_error(exc):
                    revoke_failed = True
                    log.warning("Could not revoke invite link while removing channel %s: %s", channel_id, exc)
            except Exception:
                revoke_failed = True
                log.exception("Could not revoke invite link while removing channel %s", channel_id)
        if revoke_failed:
            return await call.answer(
                "One or more invite links could not be revoked. Channel was NOT removed; fix bot permissions and retry.",
                show_alert=True,
            )
        await remove_link_rotate_channel(channel_id)
        await show_channels(call.message)
        await call.answer("Channel removed.")

    @router.callback_query(F.data == "lr:upload_channels")
    async def upload_channels(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await state.clear()
        channels = await get_upload_destination_channels()
        rows = [[btn(ch["channel_name"][:32], f"lr:upload_channel:{ch['channel_id']}")] for ch in channels]
        rows.append([btn("Add Channel", "lr:upload_add")])
        rows.append([btn("Back", "lr:upload")])
        text = "UPLOAD DESTINATION CHANNELS\n\nThis list is independent from Channel. Add destinations here to make them available for Upload Post."
        if not channels:
            text += "\n\nNo upload destinations have been added yet."
        await call.message.edit_text(text, reply_markup=kb(rows))
        await call.answer()

    @router.callback_query(F.data == "lr:upload_add")
    async def upload_add_start(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await state.clear()
        await state.set_state(LinkRotateFlow.add_channel)
        await state.update_data(lr_add_source="upload")
        await call.message.edit_text(
            "ADD UPLOAD DESTINATION\n\nSend a public channel username (for example, @mychannel) or a private channel ID (for example, -1001234567890).\n\nThe bot must be an administrator with Post Messages and Invite Users permissions. This list is separate from Channel.",
            reply_markup=kb([[btn("Back", "lr:upload_channels")]]),
        )
        await call.answer()

    @router.callback_query(F.data.startswith("lr:upload_channel:"))
    async def upload_channel_detail(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            channel_id = int(call.data.split(":", 2)[2])
        except (ValueError, IndexError):
            return await call.answer("Invalid channel.", show_alert=True)
        channel = next((ch for ch in await get_upload_destination_channels() if ch["channel_id"] == channel_id), None)
        if not channel:
            return await call.answer("Upload destination not found.", show_alert=True)
        posts = await get_link_rotate_posts(channel_id)
        removal_note = (
            "Removing this destination only removes it from Upload Post. The Channel section and its rotation settings will remain active."
            if channel.get("source") == "channel"
            else "Removing this destination stops its rotation and revokes its managed invite link. Existing Telegram posts are not deleted."
        )
        await call.message.edit_text(
            f"UPLOAD DESTINATION\n\nName: {channel['channel_name']}\nType: {channel['channel_type'].title()}\nPublished posts: {len(posts)}\nRotation: Every {ROTATION_MINUTES} minutes\n\n{removal_note}",
            reply_markup=kb([[btn("Remove Destination", f"lr:upload_remove_confirm:{channel_id}")], [btn("Back", "lr:upload_channels")]]),
        )
        await call.answer()

    @router.callback_query(F.data.startswith("lr:upload_remove_confirm:"))
    async def upload_remove_confirm(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            channel_id = int(call.data.split(":", 2)[2])
        except (ValueError, IndexError):
            return await call.answer("Invalid channel.", show_alert=True)
        channel = next((ch for ch in await get_upload_destination_channels() if ch["channel_id"] == channel_id), None)
        if not channel:
            return await call.answer("Upload destination not found.", show_alert=True)
        removal_note = (
            "The Channel section will remain unchanged and automatic rotation will continue there."
            if channel.get("source") == "channel"
            else "Its dedicated rotation record and invite links will be removed. Existing Telegram posts will remain, but their managed invite button will stop working."
        )
        await call.message.edit_text(
            f"CONFIRM DESTINATION REMOVAL\n\n{channel['channel_name']}\n\nThis removes the destination from Upload Post only. {removal_note}\n\nContinue?",
            reply_markup=kb([[btn("Confirm Remove", f"lr:upload_remove_yes:{channel_id}"), btn("Cancel", f"lr:upload_channel:{channel_id}")]]),
        )
        await call.answer()

    @router.callback_query(F.data.startswith("lr:upload_remove_yes:"))
    async def upload_remove_yes(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            channel_id = int(call.data.split(":", 2)[2])
        except (ValueError, IndexError):
            return await call.answer("Invalid channel.", show_alert=True)
        channel = next((ch for ch in await get_upload_destination_channels() if ch["channel_id"] == channel_id), None)
        if not channel:
            return await call.answer("Upload destination not found.", show_alert=True)
        if channel.get("source") == "upload":
            revoke_failed = False
            for invite_link in (channel.get("pending_invite_link"), channel.get("current_invite_link")):
                if not invite_link:
                    continue
                try:
                    await db.current_bot(bot).revoke_chat_invite_link(
                        chat_id=channel_id, invite_link=invite_link
                    )
                except TelegramBadRequest as exc:
                    if not _already_revoked_error(exc):
                        revoke_failed = True
                        log.warning("Could not revoke upload destination link for %s: %s", channel_id, exc)
                except Exception:
                    revoke_failed = True
                    log.exception("Could not revoke upload destination link for %s", channel_id)
            if revoke_failed:
                return await call.answer(
                    "Invite links could not be revoked. Destination was NOT removed; fix permissions and retry.",
                    show_alert=True,
                )
            await remove_link_rotate_channel(channel_id)
        await remove_upload_destination(channel_id)
        await call.message.edit_text("Upload destination removed. The Channel section was not changed.", reply_markup=kb([[btn("Back to Upload Destinations", "lr:upload_channels")]]))
        await call.answer("Destination removed.")

    @router.callback_query(F.data == "lr:upload")
    async def upload_start(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await state.clear()
        channels_list = await get_upload_destination_channels()
        if not channels_list:
            await call.message.edit_text(
                "UPLOAD POST — DESTINATION CHANNELS\n\nNo upload destinations have been added yet. This list is separate from the Channel section.\n\nSelect Add Channel to create your upload destination list. The Channel section and its settings will remain unchanged.",
                reply_markup=kb([
                    [btn("Add Channel", "lr:upload_channels")],
                    [btn("Back", "lr:home")],
                ]),
            )
        else:
            await state.update_data(lr_selected_channels=[])
            await show_upload_selection(call.message, [])
        await call.answer()

    @router.callback_query(F.data.startswith("lr:select:"))
    async def upload_select_channel(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            channel_id = int(call.data.split(":", 2)[2])
        except (ValueError, IndexError):
            return await call.answer("Invalid channel.", show_alert=True)
        if not any(ch["channel_id"] == channel_id for ch in await get_upload_destination_channels()):
            return await call.answer("This channel is no longer in Upload Post destinations.", show_alert=True)
        data = await state.get_data()
        selected = set(data.get("lr_selected_channels", []))
        if channel_id in selected:
            selected.remove(channel_id)
        else:
            selected.add(channel_id)
        selected_ids = sorted(selected)
        await state.update_data(lr_selected_channels=selected_ids)
        await show_upload_selection(call.message, selected_ids)
        await call.answer("Selection updated.")

    @router.callback_query(F.data == "lr:upload_continue")
    async def upload_continue(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        data = await state.get_data()
        selected = data.get("lr_selected_channels", [])
        if not selected:
            return await call.answer("Select at least one channel.", show_alert=True)
        await state.set_state(LinkRotateFlow.upload_content)
        await call.message.edit_text(
            "UPLOAD POST — CONTENT\n\n"
            "Send one message containing text, a photo, or a video.\n"
            "The bot will prepare it for every selected destination.\n\n"
            "Next, enter the inline button label. You will receive a preview and must confirm before anything is published.",
            reply_markup=kb([[btn("Cancel", "lr:home")]]),
        )
        await call.answer()

    @router.message(LinkRotateFlow.upload_content)
    async def upload_content(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        if message.content_type not in ("text", "photo", "video"):
            return await message.answer("Unsupported content. Send one text message, photo, or video.")
        await state.update_data(
            lr_source_chat=message.chat.id,
            lr_source_message=message.message_id,
            lr_content_type=message.content_type,
        )
        await state.set_state(LinkRotateFlow.upload_button)
        await message.answer(
            "INLINE BUTTON LABEL\n\n"
            "Enter the text users will see on the invite button.\nExample: JOIN CHANNEL\nMaximum 64 characters.\n\n"
            "Next, GarD will show you a preview. Nothing is published until you confirm."
        )

    @router.message(LinkRotateFlow.upload_button)
    async def upload_button(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        button_text = (message.text or "").strip()
        if not button_text:
            return await message.answer("Send a text label for the inline button.")
        if len(button_text) > 64:
            return await message.answer("Button name must be 64 characters or fewer.")
        data = await state.get_data()
        selected_ids = data.get("lr_selected_channels", [])
        if not selected_ids or not data.get("lr_source_message"):
            await state.clear()
            return await message.answer(
                "Upload session expired. Start again from Link Rotate → Upload Post.",
                reply_markup=link_rotate_home_keyboard(),
            )

        channels = [ch for ch in await get_upload_destination_channels() if ch["channel_id"] in selected_ids]
        if len(channels) != len(selected_ids):
            await state.clear()
            return await message.answer("One or more selected destinations are no longer available. Please start again.")

        await state.update_data(lr_button_text=button_text)
        await state.set_state(LinkRotateFlow.upload_confirm)

        # Show the actual content with a sample invite button and explicit actions.
        first_channel = channels[0]
        invite_link = first_channel.get("pending_invite_link") or first_channel["current_invite_link"]
        preview_markup = kb([
            [InlineKeyboardButton(text=button_text, url=invite_link)],
            [btn("Confirm Publish", "lr:publish_confirm"), btn("Cancel", "lr:publish_cancel")],
        ])
        try:
            preview = await db.current_bot(bot).copy_message(
                chat_id=message.chat.id,
                from_chat_id=data["lr_source_chat"],
                message_id=data["lr_source_message"],
                reply_markup=preview_markup,
            )
        except Exception:
            log.exception("Could not create Link Rotate upload preview")
            await state.clear()
            return await message.answer("Preview could not be created. Nothing was published. Please start again.")

        await state.update_data(lr_preview_message_id=preview.message_id)
        channel_names = "\n".join(f"• {ch['channel_name']}" for ch in channels)
        await message.answer(
            "REVIEW BEFORE PUBLISHING\n\n"
            f"Destinations ({len(channels)}):\n{channel_names}\n\n"
            f"Button label: {button_text}\n"
            "Rotation: Every 5 minutes\n\n"
            "Check the preview above. Press Confirm Publish to send the post to every listed destination. "
            "Press Cancel to discard it. Nothing is published before confirmation."
        )

    @router.callback_query(F.data == "lr:publish_cancel")
    async def upload_publish_cancel(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        data = await state.get_data()
        preview_id = data.get("lr_preview_message_id")
        if preview_id:
            try:
                await db.current_bot(bot).delete_message(call.message.chat.id, preview_id)
            except Exception:
                pass
        await state.clear()
        await call.message.answer(
            "Upload cancelled. No destination channel received the post.",
            reply_markup=kb([
                [btn("Upload Another Post", "lr:upload")],
                [btn("Back", "lr:home")],
            ]),
        )
        await call.answer("Cancelled.")

    @router.callback_query(F.data == "lr:publish_confirm")
    async def upload_publish_confirm(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        data = await state.get_data()
        if data.get("lr_publishing"):
            return await call.answer("Publishing is already in progress.", show_alert=True)
        if not data.get("lr_source_message") or not data.get("lr_selected_channels") or not data.get("lr_button_text"):
            await state.clear()
            return await call.answer("Upload session expired. Please prepare the post again.", show_alert=True)
        await state.update_data(lr_publishing=True)

        selected_ids = data["lr_selected_channels"]
        button_text = data["lr_button_text"]
        await call.message.edit_reply_markup(reply_markup=None)
        await call.answer("Publishing confirmed.")

        # The preview carries a Confirm Publish button. Remove it once the
        # decision is made so a second tap cannot show a stale confirmation.
        preview_id = data.get("lr_preview_message_id")
        if preview_id:
            try:
                await db.current_bot(bot).delete_message(call.message.chat.id, preview_id)
            except Exception:
                log.debug("Could not remove stale Link Rotate preview %s", preview_id)

        notify = await db.get_notify_setting("link_rotate")
        sent_count = 0
        failed_channels = []
        upload_destination_ids = {
            ch["channel_id"] for ch in await get_upload_destination_channels()
        }
        for channel_id in selected_ids:
            channel = await get_link_rotate_channel(channel_id)
            if not channel or channel_id not in upload_destination_ids:
                failed_channels.append(str(channel_id))
                continue
            invite_link = channel.get("pending_invite_link") or channel["current_invite_link"]
            try:
                sent = await db.current_bot(bot).copy_message(
                    chat_id=channel_id,
                    from_chat_id=data["lr_source_chat"],
                    message_id=data["lr_source_message"],
                    reply_markup=invite_keyboard(button_text, invite_link),
                    disable_notification=not notify,
                )
                await add_link_rotate_post(
                    channel_id,
                    channel_id,
                    sent.message_id,
                    button_text,
                    data["lr_content_type"],
                )
                sent_count += 1
            except Exception:
                log.exception("Could not publish Link Rotate post to channel %s", channel_id)
                failed_channels.append(str(channel_id))

        await state.clear()
        result = (
            "PUBLISHING COMPLETE\n\n"
            f"Successfully published: {sent_count}/{len(selected_ids)}"
        )
        if failed_channels:
            result += f"\nFailed destinations: {len(failed_channels)}"
        result += "\n\nPublished posts are now connected to automatic 5-minute invite-link rotation."
        await call.message.answer(
            result,
            reply_markup=kb([
                [btn("Upload Another Post", "lr:upload")],
                [btn("Manage Upload Channels", "lr:upload_channels")],
                [btn("Back", "lr:home")],
            ]),
        )

    return router


async def link_rotate_worker(bot: Bot):
    """Rotate links only for the personal Main Owner workspace."""
    while True:
        try:
            main_owner_id = db.current_data_owner_id()
            if main_owner_id is None:
                await asyncio.sleep(WORKER_POLL_SECONDS)
                continue
            async with db.tenant_context(None, main_owner_id, bot):
                channel_ids = await due_link_rotate_channels()
                for channel_id in channel_ids:
                    try:
                        await rotate_channel_now(bot, channel_id)
                        await asyncio.sleep(0.15)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        log.exception(
                            "Link Rotate worker failed for owner %s, channel %s",
                            main_owner_id, channel_id
                        )
                        await schedule_link_rotate_retry(channel_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Link Rotate worker error")
        await asyncio.sleep(WORKER_POLL_SECONDS)
