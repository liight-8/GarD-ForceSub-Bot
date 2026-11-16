import asyncio
import csv
import io
import json
import logging
import os
from contextlib import suppress
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken
from aiogram import Bot, Router, F
from aiogram.filters import Command
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
    BufferedInputFile, MessageEntity
)
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.exceptions import (
    TelegramRetryAfter, TelegramForbiddenError, TelegramBadRequest,
    TelegramNetworkError, TelegramUnauthorizedError
)

import database as db
from keyboards import owner_main_keyboard

log = logging.getLogger("gard.master")
IST = ZoneInfo("Asia/Kolkata")
FEATURES = {
    "strict_entry": "Strict Entry",
    "link_rotate": "Link Rotate",
    "hourly_post": "Hourly Post",
    "request_approval": "Request Approval",
    "statistics": "Statistics",
}
FEATURE_TEXT = {
    "strict_entry": {
        "en": "STRICT ENTRY\n\nPurpose: Require users to complete configured channel requirements before they can access the destination channel.\n\nHow it works:\n1. Add the bot as an administrator in each required channel.\n2. Configure Backup Channels and the Target Channel.\n3. Users open the bot and join or submit join requests for the required channels.\n4. The bot checks membership and unlocks the Target Channel when all requirements are complete.\n\nControls: Add, edit, view and remove channels; customize the intro and outro; review or decline requests.\n\nRequirements: The bot must have the channel permissions needed to check membership and create invite links.\n\nTroubleshooting: If a user remains Pending, verify the channel ID, confirm the bot is an administrator in every required channel, and ask the user to join then press /start again.",
        "hi": "STRICT ENTRY\n\nउद्देश्य: यूज़र को Target Channel तक पहुँचने से पहले तय किए गए सभी चैनल की शर्तें पूरी करवाना।\n\nकैसे काम करता है:\n1. Bot को हर ज़रूरी चैनल में Admin बनाएं।\n2. Backup Channels और Target Channel सेट करें।\n3. यूज़र Bot खोलकर सभी ज़रूरी चैनल Join करेंगे या Join Request भेजेंगे।\n4. सभी शर्तें पूरी होने पर Bot Target Channel Unlock करेगा।\n\nकंट्रोल: चैनल Add, Edit, View और Remove करें। Intro/Outro बदलें और Requests manage करें।\n\nज़रूरत: Membership check और invite link बनाने की आवश्यक channel permissions।\n\nसमस्या का समाधान: अगर यूज़र Pending दिखे, तो Channel ID जाँचें, Bot को सभी ज़रूरी channels में Admin बनाएं और यूज़र से Join करने के बाद /start दोबारा दबाने को कहें।"
    },
    "link_rotate": {
        "en": "LINK ROTATE\n\nPurpose: Automatically refresh invite links and update buttons on configured channel posts.\n\nHow it works:\n1. Add the destination channel and make the bot an administrator.\n2. Choose Channel or Upload Post.\n3. The bot creates replacement invite links and updates saved post buttons on its rotation cycle.\n\nControls: Manage channels, upload posts, preview before publishing, and remove saved posts.\n\nRequirements: Admin access with Invite Users and, for published posts, Post Messages permission.\n\nTroubleshooting: If a link does not refresh, confirm the bot is still an administrator and can manage invite links. Check that the destination channel is accessible and retry after any Telegram API error.",
        "hi": "LINK ROTATE\n\nउद्देश्य: Invite links को अपने आप बदलना और configured posts के buttons update करना।\n\nकैसे काम करता है:\n1. Destination channel add करें और Bot को Admin बनाएं।\n2. Channel या Upload Post चुनें।\n3. Bot नए invite links बनाकर तय समय पर पुराने links और post buttons update करेगा।\n\nकंट्रोल: Channels manage करें, post upload करें, publish से पहले preview देखें और posts remove करें।\n\nज़रूरत: Invite Users और posts update करने के लिए Post Messages permission।\n\nसमस्या का समाधान: Link refresh न हो तो जाँचें कि Bot अभी भी Admin है और invite links manage कर सकता है। Destination channel सही होना चाहिए। Telegram API error आने पर retry करें।"
    },
    "hourly_post": {
        "en": "HOURLY POST\n\nPurpose: Automatically publish saved content to selected channels.\n\nHow it works:\n1. Add channels separately under Interval or Schedule.\n2. Upload text, photos, videos, documents or multiple message items.\n3. Set a repeat interval or a one-time date and time.\n4. Turn the service ON to publish. Turn it OFF to pause delivery.\n\nImportant: Turning a service OFF does not delete saved posts. You can resume it later.\n\nRequirements: The bot must be an administrator with Post Messages permission.\n\nTroubleshooting: If a post is not delivered, check that the service is ON, the channel still has the bot as an administrator, the saved content exists, and the scheduled time is correct in IST.",
        "hi": "HOURLY POST\n\nउद्देश्य: Saved content को चुने हुए channels में अपने आप publish करना।\n\nकैसे काम करता है:\n1. Interval या Schedule में channels add करें।\n2. Text, photo, video, document या कई message items upload करें।\n3. Repeat interval या एक बार की date और time सेट करें।\n4. Publish करने के लिए Service ON करें। रोकने के लिए OFF करें।\n\nज़रूरी बात: Service OFF करने से saved posts delete नहीं होतीं। बाद में फिर ON कर सकते हैं।\n\nज़रूरत: Bot को Post Messages permission के साथ Admin बनाएं।\n\nसमस्या का समाधान: Post न जाए तो Service ON है या नहीं, Bot channel में Admin है या नहीं, saved content मौजूद है या नहीं और IST में Schedule सही है या नहीं—ये जाँचें।"
    },
    "request_approval": {
        "en": "REQUEST APPROVAL\n\nPurpose: Automatically approve channel join requests received through links created by this feature.\n\nHow it works:\n1. Add the bot as an administrator in the channel.\n2. Grant Invite Users permission.\n3. Add the channel in Request Approval.\n4. Share the generated Join Request link. Requests received through that link are processed automatically.\n\nControls: Add, view, inspect join statistics and remove channels.\n\nRequirements: The bot must remain an administrator with Invite Users permission.\n\nTroubleshooting: If requests are not approved, make sure users opened the link generated by this feature, the bot is still an administrator, and Invite Users permission is enabled.",
        "hi": "REQUEST APPROVAL\n\nउद्देश्य: इस Feature से बने invite link के ज़रिए आने वाली channel join requests को अपने आप approve करना।\n\nकैसे काम करता है:\n1. Bot को channel में Admin बनाएं।\n2. Invite Users permission दें।\n3. Request Approval में channel add करें।\n4. बना हुआ Join Request link share करें। उस link से आई requests अपने आप process होंगी।\n\nकंट्रोल: Channel Add, View, Join Statistics और Remove करें।\n\nज़रूरत: Bot के पास Invite Users permission होनी चाहिए।\n\nसमस्या का समाधान: Request approve न हो तो जाँचें कि यूज़र ने इसी Feature का बनाया हुआ link खोला है, Bot Admin है और Invite Users permission चालू है।"
    },
    "statistics": {
        "en": "STATISTICS\n\nPurpose: Review the users who have started this Child Bot and monitor audience activity.\n\nAvailable information: Total registered users, active and blocked users, user details, Telegram User ID, username when available, and daily, weekly and monthly growth.\n\nUse the Statistics buttons in your Owner Panel to browse user records and reports. Only users who press /start are included in the Child Bot audience; Telegram usernames may be unavailable for some users.",
        "hi": "STATISTICS\n\nउद्देश्य: इस Child Bot को Start करने वाले users और उनकी activity की जानकारी देखना।\n\nउपलब्ध जानकारी: कुल registered users, active और blocked users, user details, Telegram User ID, उपलब्ध होने पर username और daily, weekly तथा monthly growth।\n\nUsers और reports देखने के लिए Owner Panel में Statistics खोलें। Child Bot की audience में वही users शामिल होंगे जिन्होंने /start दबाया है। कुछ users का Telegram username उपलब्ध नहीं हो सकता।"
    }
}

class MasterFlow(StatesGroup):
    child_token = State()
    customer_search = State()
    support_edit = State()
    broadcast_content = State()
    broadcast_links = State()
    broadcast_time = State()

_cipher = None
_owner_id = None
_dispatcher = None
_master_bot = None
_child_tasks = {}
_child_workers = {}
_child_bots = {}
_broadcast_locks = {}
BROADCAST_BATCH_SIZE = max(1, min(100, int(os.getenv("MASTER_BROADCAST_BATCH_SIZE", "20"))))
BROADCAST_BATCH_DELAY = max(0.5, float(os.getenv("MASTER_BROADCAST_BATCH_DELAY", "2")))
BROADCAST_MESSAGE_DELAY = max(0.05, float(os.getenv("MASTER_BROADCAST_MESSAGE_DELAY", "0.1")))

def _fernet():
    global _cipher
    if _cipher is None:
        key = os.getenv("CHILD_BOT_ENCRYPTION_KEY", "").strip()
        if not key:
            raise RuntimeError("CHILD_BOT_ENCRYPTION_KEY is missing; Child Bot tokens will not be stored without encryption.")
        try:
            _cipher = Fernet(key.encode())
        except Exception as exc:
            raise RuntimeError("CHILD_BOT_ENCRYPTION_KEY is invalid.") from exc
    return _cipher

def encrypt_token(token):
    return _fernet().encrypt(token.encode()).decode()

def decrypt_token(value):
    try:
        return _fernet().decrypt(value.encode()).decode()
    except (InvalidToken, ValueError) as exc:
        raise RuntimeError("Child Bot token could not be decrypted. Check the encryption key.") from exc

def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)

def btn(label, data):
    return InlineKeyboardButton(text=label, callback_data=data)

async def child_owner_keyboard():
    async with db.tenant_context(None, None, _master_bot):
        published = await get_published_features()
    mapping = {
        "strict_entry": btn("Strict Entry", "owner_strict"),
        "link_rotate": btn("Link Rotate", "owner_link_rotate"),
        "hourly_post": btn("Hourly Post", "hp:home"),
        "request_approval": btn("Request Approval", "owner_join_request"),
        "statistics": btn("Statistics", "owner_stats"),
    }
    buttons = [mapping[x["slug"]] for x in published if x["slug"] in mapping]
    rows = [buttons[i:i+2] for i in range(0, len(buttons), 2)]
    rows.append([btn("Help", "child:support")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def master_dashboard_keyboard():
    return kb([
        [btn("Broadcast", "master:broadcast")],
        [btn("Manage Bots", "master:bots"), btn("Customers", "master:customers")],
        [btn("Channels", "master:channels"), btn("Activity Logs", "master:activity")],
        [btn("Security", "master:security"), btn("Feature Manage", "master:features")],
        [btn("Statistics", "master:stats")],
        [btn("Back to Owner Panel", "master:back")],
    ])

def broadcast_keyboard():
    return kb([
        [btn("New Broadcast", "master:broadcast_new"), btn("Scheduled Broadcast", "master:broadcast_schedule")],
        [btn("All Bots", "master:broadcast_all"), btn("Select Bot", "master:broadcast_select")],
        [btn("Broadcast Stats", "master:broadcast_stats")],
        [btn("Back", "master:dashboard")],
    ])

async def _log(actor_id, action, details=None):
    async with db.acquire() as c:
        await c.execute(
            "INSERT INTO master_activity_logs(actor_id, action, details) VALUES($1,$2,$3::jsonb)",
            actor_id, action, json.dumps(details or {})
        )

async def init_master_tables():
    async with db.acquire() as c:
        await c.execute("""
            CREATE TABLE IF NOT EXISTS master_customers(
                owner_id BIGINT PRIMARY KEY,
                username TEXT,
                max_bots INTEGER NOT NULL DEFAULT 3 CHECK(max_bots >= 0),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS master_child_bots(
                bot_id BIGINT PRIMARY KEY,
                owner_id BIGINT NOT NULL REFERENCES master_customers(owner_id) ON DELETE CASCADE,
                username TEXT NOT NULL,
                first_name TEXT,
                token_encrypted TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','inactive','error')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_started_at TIMESTAMPTZ,
                last_error TEXT
            )
        """)
        await c.execute("CREATE INDEX IF NOT EXISTS master_child_bots_owner_idx ON master_child_bots(owner_id)")
        await c.execute("""
            CREATE TABLE IF NOT EXISTS master_features(
                slug TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                is_published BOOLEAN NOT NULL DEFAULT FALSE,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS master_settings(
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS master_user_language(
                user_id BIGINT PRIMARY KEY,
                language TEXT NOT NULL DEFAULT 'en' CHECK(language IN ('en','hi'))
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS master_channel_history(
                id BIGSERIAL PRIMARY KEY,
                bot_id BIGINT NOT NULL,
                owner_id BIGINT NOT NULL,
                bot_username TEXT NOT NULL,
                feature TEXT NOT NULL,
                feature_key TEXT NOT NULL DEFAULT '',
                channel_id BIGINT NOT NULL,
                channel_name TEXT NOT NULL,
                channel_link TEXT,
                connected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                disconnected_at TIMESTAMPTZ
            )
        """)
        await c.execute("CREATE INDEX IF NOT EXISTS master_channel_history_active_idx ON master_channel_history(bot_id,disconnected_at)")
        await c.execute("""
            CREATE TABLE IF NOT EXISTS master_activity_logs(
                id BIGSERIAL PRIMARY KEY,
                actor_id BIGINT,
                action TEXT NOT NULL,
                details JSONB NOT NULL DEFAULT '{}'::jsonb,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS master_broadcasts(
                id BIGSERIAL PRIMARY KEY,
                content JSONB NOT NULL,
                links JSONB NOT NULL DEFAULT '[]'::jsonb,
                target_bot_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
                status TEXT NOT NULL DEFAULT 'scheduled'
                    CHECK(status IN ('scheduled','preparing','sending','completed','failed')),
                scheduled_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                started_at TIMESTAMPTZ,
                finished_at TIMESTAMPTZ,
                total INTEGER NOT NULL DEFAULT 0,
                delivered INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0,
                error TEXT
            )
        """)
        await c.execute("""
            CREATE TABLE IF NOT EXISTS master_broadcast_targets(
                id BIGSERIAL PRIMARY KEY,
                broadcast_id BIGINT NOT NULL REFERENCES master_broadcasts(id) ON DELETE CASCADE,
                bot_id BIGINT NOT NULL REFERENCES master_child_bots(bot_id) ON DELETE CASCADE,
                recipients JSONB NOT NULL DEFAULT '[]'::jsonb,
                next_index INTEGER NOT NULL DEFAULT 0,
                delivered INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending','sending','completed','failed')),
                next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_error TEXT,
                UNIQUE(broadcast_id, bot_id)
            )
        """)
        await c.execute("CREATE INDEX IF NOT EXISTS master_broadcast_targets_due_idx ON master_broadcast_targets(status,next_attempt_at)")
        for slug, title in FEATURES.items():
            await c.execute(
                "INSERT INTO master_features(slug,title,is_published) VALUES($1,$2,FALSE) ON CONFLICT(slug) DO NOTHING",
                slug, title
            )
        await c.execute(
            "INSERT INTO master_settings(key,value) VALUES('customer_support','Customer Support\\n\\nAdd your support instructions and contact details here.') ON CONFLICT(key) DO NOTHING"
        )
        published = await c.fetch("SELECT slug FROM master_features WHERE is_published=TRUE")
        db.set_published_features([r["slug"] for r in published])

async def get_setting(key, default=""):
    async with db.acquire() as c:
        value = await c.fetchval("SELECT value FROM master_settings WHERE key=$1", key)
        return value if value is not None else default

async def set_setting(key, value):
    async with db.acquire() as c:
        await c.execute("""
            INSERT INTO master_settings(key,value) VALUES($1,$2)
            ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=NOW()
        """, key, value)

async def get_published_features():
    async with db.acquire() as c:
        rows = await c.fetch("""
            SELECT slug,title FROM master_features WHERE is_published=TRUE
            ORDER BY CASE slug
                WHEN 'strict_entry' THEN 1
                WHEN 'link_rotate' THEN 2
                WHEN 'hourly_post' THEN 3
                WHEN 'request_approval' THEN 4
                WHEN 'statistics' THEN 5
                ELSE 99 END, title
        """)
        return [dict(r) for r in rows]

async def _bot_records(active_only=False):
    async with db.acquire() as c:
        sql = "SELECT bot_id,owner_id,username,first_name,token_encrypted,status,created_at,last_error FROM master_child_bots"
        if active_only:
            sql += " WHERE status='active'"
        sql += " ORDER BY created_at DESC"
        return [dict(r) for r in await c.fetch(sql)]

async def _bot_user_ids(bot_id, owner_id, child_bot=None):
    async with db.tenant_context(bot_id, owner_id, child_bot):
        try:
            return await db.get_started_user_ids()
        except Exception:
            log.exception("Could not read Child Bot users for %s", bot_id)
            return []

async def _bot_user_count(bot_id, owner_id, child_bot=None):
    return len(await _bot_user_ids(bot_id, owner_id, child_bot))

async def _start_child_worker(bot, owner_id, worker):
    async def run():
        async with db.tenant_context(bot.id, owner_id, bot):
            await worker(bot)
    return asyncio.create_task(run())

async def _child_polling_loop(bot, owner_id):
    offset = None
    allowed = _dispatcher.resolve_used_update_types()
    while True:
        try:
            async with db.tenant_context(bot.id, owner_id, bot):
                updates = await bot.get_updates(
                    offset=offset, timeout=25, allowed_updates=allowed
                )
                for update in updates:
                    offset = update.update_id + 1
                    await _dispatcher.feed_update(bot, update)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Child Bot polling error for %s: %s", bot.id, exc)
            await asyncio.sleep(5)

async def start_child_runtime(bot_id, owner_id, token=None):
    if bot_id in _child_tasks and not _child_tasks[bot_id].done():
        return True
    if token is None:
        async with db.acquire() as c:
            encrypted = await c.fetchval("SELECT token_encrypted FROM master_child_bots WHERE bot_id=$1", bot_id)
        if not encrypted:
            return False
        token = decrypt_token(encrypted)
    child = Bot(token)
    try:
        me = await child.get_me()
        await child.delete_webhook(drop_pending_updates=False)
        if me.id != int(bot_id):
            raise RuntimeError("Saved Child Bot token does not match its registered bot ID.")
        await db.ensure_tenant_schema(bot_id, owner_id, child)
        _child_bots[bot_id] = child
        async with db.acquire() as c:
            await c.execute("UPDATE master_child_bots SET status='active',last_started_at=NOW(),last_error=NULL WHERE bot_id=$1", bot_id)
        _child_tasks[bot_id] = asyncio.create_task(_child_polling_loop(child, owner_id))
        from hourly_post import hourly_post_worker
        from link_rotate import link_rotate_worker
        _child_workers[bot_id] = [
            await _start_child_worker(child, owner_id, hourly_post_worker),
            await _start_child_worker(child, owner_id, link_rotate_worker),
        ]
        log.info("Child Bot runtime started: @%s (%s)", me.username, bot_id)
        return True
    except Exception as exc:
        await child.session.close()
        async with db.acquire() as c:
            await c.execute("UPDATE master_child_bots SET status='error',last_error=$2 WHERE bot_id=$1", bot_id, str(exc)[:500])
        log.exception("Could not start Child Bot %s", bot_id)
        return False

async def stop_child_runtime(bot_id, mark_inactive=True):
    tasks = []
    task = _child_tasks.pop(int(bot_id), None)
    if task:
        task.cancel()
        tasks.append(task)
    tasks.extend(_child_workers.pop(int(bot_id), []))
    for item in tasks:
        item.cancel()
    for item in tasks:
        try:
            await item
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("Child Bot worker shutdown failed: %s", bot_id)
    child = _child_bots.pop(int(bot_id), None)
    if child:
        await child.session.close()
    if mark_inactive:
        async with db.acquire() as c:
            await c.execute("UPDATE master_child_bots SET status='inactive' WHERE bot_id=$1", int(bot_id))

async def stop_all_child_bots():
    ids = list(_child_tasks.keys())
    for bot_id in ids:
        await stop_child_runtime(bot_id, mark_inactive=False)

async def init_master_system(owner_id, dispatcher, master_bot):
    global _owner_id, _dispatcher, _master_bot
    _owner_id, _dispatcher, _master_bot = int(owner_id), dispatcher, master_bot
    await init_master_tables()
    _fernet()
    for record in await _bot_records(active_only=True):
        try:
            await start_child_runtime(record["bot_id"], record["owner_id"], decrypt_token(record["token_encrypted"]))
        except Exception:
            log.exception("Could not restore Child Bot runtime for %s", record["bot_id"])

def _is_master_owner(user_id):
    return _owner_id is not None and int(user_id) == _owner_id and db.current_tenant_id() is None

async def master_start(message: Message, state: FSMContext = None):
    if db.current_tenant_id() is not None or _is_master_owner(message.from_user.id):
        return False
    if message.chat.type != "private":
        await message.reply("Open the Master Bot in a private chat to browse features or create a Child Bot.")
        return True
    if state:
        await state.clear()
    await message.answer(
        "WELCOME\n\nExplore the available features, get help, or create your own bot.",
        reply_markup=kb([
            [btn("Features", "catalog:features"), btn("Help", "catalog:support")],
            [btn("✨ Create ✨", "catalog:create")],
        ])
    )
    return True

async def _language(user_id):
    async with db.acquire() as c:
        await c.execute("INSERT INTO master_user_language(user_id,language) VALUES($1,'en') ON CONFLICT(user_id) DO NOTHING", user_id)
        return await c.fetchval("SELECT language FROM master_user_language WHERE user_id=$1", user_id) or "en"

async def _show_feature_list(target, user_id):
    features = await get_published_features()
    lang = await _language(user_id)
    descriptions = {
        "strict_entry": {
            "en": "Strict Entry — Makes users join the required channels before they can access your target channel.",
            "hi": "Strict Entry — यूज़र को Target Channel का access मिलने से पहले ज़रूरी channels join करवाता है।",
        },
        "link_rotate": {
            "en": "Link Rotate — Automatically changes invite links and updates the buttons in your configured posts.",
            "hi": "Link Rotate — Invite links को अपने आप बदलता है और आपके चुने हुए posts के buttons update करता है।",
        },
        "hourly_post": {
            "en": "Hourly Post — Automatically posts your saved text, photos, videos or files to selected channels on a schedule.",
            "hi": "Hourly Post — आपके saved text, photos, videos या files को तय समय पर selected channels में अपने आप post करता है।",
        },
        "request_approval": {
            "en": "Request Approval — Automatically handles join requests sent through the join-request links created by this feature.",
            "hi": "Request Approval — इस feature से बने Join Request links के ज़रिए आने वाली channel requests को अपने आप handle करता है।",
        },
    }
    lines = ["FEATURES", ""]
    for feature in features:
        slug = feature["slug"]
        if slug in descriptions:
            lines.extend([descriptions[slug][lang], ""])
    if len(lines) == 2:
        lines.append("No features are currently available.")
    await target.edit_text(
        "\n".join(lines).strip(),
        reply_markup=kb([
            [btn("Language - 🇬🇧" if lang == "en" else "Language - 🇮🇳", "catalog:features_language")],
            [btn("Back", "catalog:home")],
        ])
    )

async def _show_feature_page(target, user_id, slug):
    if slug not in FEATURES:
        return
    async with db.acquire() as c:
        published = await c.fetchval("SELECT is_published FROM master_features WHERE slug=$1", slug)
    if not published:
        await target.edit_text("This feature is not currently available.", reply_markup=kb([[btn("Back", "catalog:features")]]))
        return
    lang = await _language(user_id)
    body = FEATURE_TEXT[slug]["hi" if lang == "hi" else "en"]
    await target.edit_text(
        body,
        reply_markup=kb([
            [btn("Language - 🇬🇧" if lang == "en" else "Language - 🇮🇳", f"catalog:language:{slug}")],
            [btn("Back", "catalog:features")],
        ])
    )

async def _show_create_instructions(target, user_id):
    lang = await _language(user_id)
    if lang == "hi":
        body = (
            "नया CHILD BOT बनाएं\n\n"
            "1. Telegram में @BotFather खोलें।\n"
            "2. /newbot भेजकर नया Bot बनाएं।\n"
            "3. BotFather द्वारा दिया गया HTTP API Token कॉपी करें।\n"
            "4. पूरा Token यहाँ भेजें।\n\n"
            "सुरक्षा: अपना Token किसी के साथ साझा न करें। GarD इसे encrypted रूप में store करता है।"
        )
    else:
        body = (
            "CREATE CHILD BOT\n\n"
            "1. Open @BotFather in Telegram.\n"
            "2. Create a new bot using /newbot.\n"
            "3. Copy the HTTP API token provided by BotFather.\n"
            "4. Send the complete token here.\n\n"
            "Security: Never share your token with anyone else. GarD stores it encrypted."
        )
    await target.edit_text(
        body,
        reply_markup=kb([
            [btn("Language - 🇬🇧" if lang == "en" else "Language - 🇮🇳", "catalog:create_language")],
            [btn("Cancel", "catalog:home")],
        ])
    )

async def _catalog_page(target, user_id):
    await target.edit_text(
        "WELCOME\n\nExplore the available features, get help, or create your own bot.",
        reply_markup=kb([
            [btn("Features", "catalog:features"), btn("Help", "catalog:support")],
            [btn("✨ Create ✨", "catalog:create")],
        ])
    )

async def _customer_bot_limit(owner_id, username=None):
    async with db.acquire() as c:
        await c.execute("""
            INSERT INTO master_customers(owner_id,username) VALUES($1,$2)
            ON CONFLICT(owner_id) DO UPDATE SET username=COALESCE(EXCLUDED.username,master_customers.username)
        """, owner_id, username)
        row = await c.fetchrow("""
            SELECT max_bots,(SELECT COUNT(*) FROM master_child_bots b WHERE b.owner_id=master_customers.owner_id) AS used
            FROM master_customers WHERE owner_id=$1
        """, owner_id)
        return dict(row)

async def _save_child_bot(owner_id, owner_username, token, bot_id, first_name, bot_username):
    async with db.acquire() as c:
        async with c.transaction():
            await c.execute(
                "INSERT INTO master_customers(owner_id,username) VALUES($1,$2) ON CONFLICT(owner_id) DO UPDATE SET username=COALESCE(EXCLUDED.username,master_customers.username)",
                owner_id, owner_username
            )
            row = await c.fetchrow("SELECT max_bots FROM master_customers WHERE owner_id=$1 FOR UPDATE", owner_id)
            count = await c.fetchval("SELECT COUNT(*) FROM master_child_bots WHERE owner_id=$1", owner_id)
            if count >= row["max_bots"]:
                raise ValueError(f"Bot limit reached ({row['max_bots']}).")
            exists = await c.fetchval("SELECT 1 FROM master_child_bots WHERE bot_id=$1", bot_id)
            if exists:
                raise ValueError("This bot is already registered.")
            # master_child_bots.username is the Child Bot's username and is NOT NULL.
            # The customer's Telegram username is optional and belongs in master_customers.
            await c.execute("""
                INSERT INTO master_child_bots(bot_id,owner_id,username,first_name,token_encrypted)
                VALUES($1,$2,$3,$4,$5)
            """, bot_id, owner_id, bot_username, first_name, encrypt_token(token))
    await _log(owner_id, "child_bot_created", {"bot_id": bot_id, "username": bot_username})

async def _bot_channels(bot_id, owner_id, child_bot):
    names = []
    async with db.tenant_context(bot_id, owner_id, child_bot):
        async with db.acquire() as c:
            queries = [
                ("SELECT channel_id,channel_name,invite_link AS channel_link FROM gard_channels", "Strict Entry"),
                ("SELECT channel_id,channel_name,invite_link AS channel_link FROM gard_request_approval_channels", "Request Approval"),
                ("SELECT channel_id,channel_name,NULL::text AS channel_link FROM gard_hourly_feature_channels", "Hourly Post"),
                ("SELECT channel_id,channel_name,current_invite_link AS channel_link FROM gard_link_rotate_channels", "Link Rotate"),
            ]
            for query, feature in queries:
                try:
                    rows = await c.fetch(query)
                    for row in rows:
                        names.append(f"{row['channel_name']} ({row['channel_id']}) — {feature}" + (f"\n{row['channel_link']}" if row.get("channel_link") else ""))
                except Exception:
                    pass
            try:
                main_id = await db.get_main_channel_id()
                main_link = await db.get_main_channel_link()
                if main_id and not any(f"({main_id})" in item and "Strict Entry" in item for item in names):
                    names.append(f"Main Channel ({main_id}) — Strict Entry" + (f"\n{main_link}" if main_link else ""))
            except Exception:
                pass
    return names

async def _show_bot_list(target, page=0):
    records = await _bot_records()
    counts = []
    for r in records:
        child = _child_bots.get(r["bot_id"])
        count = await _bot_user_count(r["bot_id"], r["owner_id"], child)
        counts.append((count, r))
    counts.sort(key=lambda x: x[0], reverse=True)
    selected = counts[page*8:(page+1)*8]
    rows = []
    lines = ["MANAGE BOTS", ""]
    for count, r in selected:
        lines.append(f"@{r['username']} | Users: {count} | {r['status'].upper()}")
        rows.append([btn(f"@{r['username']} ({count})", f"master:bot:{r['bot_id']}")])
    if page > 0 or len(counts) > (page+1)*8:
        nav = []
        if page > 0:
            nav.append(btn("Prev", f"master:bots:{page-1}"))
        if len(counts) > (page+1)*8:
            nav.append(btn("Next", f"master:bots:{page+1}"))
        rows.append(nav)
    rows.append([btn("Back", "master:dashboard")])
    await target.edit_text("\n".join(lines) if selected else "MANAGE BOTS\n\nNo Child Bots registered.", reply_markup=kb(rows))

async def _show_bot_detail(target, bot_id):
    async with db.acquire() as c:
        r = await c.fetchrow("SELECT * FROM master_child_bots WHERE bot_id=$1", bot_id)
    if not r:
        return await target.edit_text("Bot not found.", reply_markup=kb([[btn("Back", "master:bots")]]))
    child = _child_bots.get(bot_id)
    count = await _bot_user_count(bot_id, r["owner_id"], child)
    channels = await _bot_channels(bot_id, r["owner_id"], child)
    lines = [
        "CHILD BOT DETAILS", "",
        f"Username: @{r['username']}",
        f"Owner Telegram ID: {r['owner_id']}",
        f"Bot ID: {r['bot_id']}",
        f"Users: {count}",
        f"Status: {r['status']}",
        f"Created: {r['created_at'].astimezone(IST).strftime('%d %b %Y, %I:%M %p IST')}",
        "", "CONNECTED CHANNELS:"
    ]
    lines.extend(channels[:15] if channels else ["No channels connected."])
    toggle = "Deactivate" if r["status"] == "active" else "Activate"
    rows = [
        [btn("Reveal Token", f"master:reveal:{bot_id}")],
        [btn(toggle, f"master:toggle:{bot_id}")],
        [btn("Delete Bot", f"master:delete:{bot_id}")],
        [btn("Back", "master:bots")],
    ]
    await target.edit_text("\n".join(lines), reply_markup=kb(rows))

async def _show_customers(target, page=0):
    page = max(0, int(page))
    page_size = 10
    async with db.acquire() as c:
        total = await c.fetchval("SELECT COUNT(*) FROM master_customers")
        rows = await c.fetch("""
            SELECT c.owner_id,c.username,c.max_bots,c.created_at,
                   COUNT(b.bot_id)::int AS bot_count
            FROM master_customers c LEFT JOIN master_child_bots b ON b.owner_id=c.owner_id
            GROUP BY c.owner_id,c.username,c.max_bots,c.created_at
            ORDER BY bot_count DESC,c.created_at DESC
            LIMIT $1 OFFSET $2
        """, page_size, page * page_size)
    total_pages = max(1, (total + page_size - 1) // page_size)
    buttons = []
    for r in rows:
        buttons.append(btn(
            f"{r['owner_id']} | {r['bot_count']}/{r['max_bots']} bots",
            f"master:customer:{r['owner_id']}:{page}"
        ))
    customer_rows = [buttons[i:i+2] for i in range(0, len(buttons), 2)]
    if rows:
        text = f"CUSTOMERS — {page + 1}/{total_pages}\\n\\nSelect a customer to view details."
    else:
        text = "CUSTOMERS\\n\\nNo customers yet."
    nav = []
    if page > 0:
        nav.append(btn("Back", f"master:customers:{page-1}"))
    if (page + 1) * page_size < total:
        nav.append(btn("Next", f"master:customers:{page+1}"))
    if nav:
        customer_rows.append(nav)
    customer_rows.extend([
        [btn("Search Customer by ID", "master:customer_search")],
        [btn("Help Settings", "master:support")],
        [btn("Back to Dashboard", "master:dashboard")],
    ])
    await target.edit_text(text, reply_markup=kb(customer_rows))

async def _show_customer(target, owner_id, page=0):
    async with db.acquire() as c:
        r = await c.fetchrow("""
            SELECT c.owner_id,c.username,c.max_bots,c.created_at,
                   COUNT(b.bot_id)::int AS bot_count
            FROM master_customers c LEFT JOIN master_child_bots b ON b.owner_id=c.owner_id
            WHERE c.owner_id=$1 GROUP BY c.owner_id,c.username,c.max_bots,c.created_at
        """, owner_id)
    if not r:
        return await target.edit_text("Customer not found.", reply_markup=kb([[btn("Back", f"master:customers:{page}")]]))
    await target.edit_text(
        f"CUSTOMER PROFILE\n\nTelegram ID: {r['owner_id']}\nUsername: @{r['username'] or 'No username'}\nChild Bots: {r['bot_count']}\nBot Limit: {r['max_bots']}\nCreated: {r['created_at'].astimezone(IST).strftime('%d %b %Y')}",
        reply_markup=kb([
            [btn("Increase Limit +1", f"master:limit:+:{owner_id}:{page}"), btn("Decrease Limit -1", f"master:limit:-:{owner_id}:{page}")],
            [btn("Help Settings", "master:support")],
            [btn("Back", f"master:customers:{page}")],
        ])
    )


async def _bot_channel_records(bot_id, owner_id, child_bot=None):
    channels = []
    async with db.tenant_context(bot_id, owner_id, child_bot):
        async with db.acquire() as c:
            try:
                rows = await c.fetch("""
                    SELECT channel_id,channel_name,invite_link,channel_type,NULL::text AS feature_key,NULL::timestamptz AS added_at
                    FROM gard_channels
                """)
                for row in rows:
                    channels.append({
                        "feature": "Strict Entry",
                        "feature_key": row["channel_type"] or "force",
                        "channel_id": row["channel_id"],
                        "channel_name": row["channel_name"],
                        "channel_link": row["invite_link"],
                        "added_at": row["added_at"],
                    })
            except Exception:
                pass
            try:
                rows = await c.fetch("SELECT channel_id,channel_name,invite_link,added_at FROM gard_request_approval_channels")
                for row in rows:
                    channels.append({
                        "feature": "Request Approval", "feature_key": "",
                        "channel_id": row["channel_id"], "channel_name": row["channel_name"],
                        "channel_link": row["invite_link"], "added_at": row["added_at"],
                    })
            except Exception:
                pass
            try:
                rows = await c.fetch("SELECT feature,channel_id,channel_name,added_at FROM gard_hourly_feature_channels")
                for row in rows:
                    channels.append({
                        "feature": "Hourly Post", "feature_key": row["feature"],
                        "channel_id": row["channel_id"], "channel_name": row["channel_name"],
                        "channel_link": None, "added_at": row["added_at"],
                    })
            except Exception:
                pass
            try:
                rows = await c.fetch("SELECT channel_id,channel_name,current_invite_link,added_at FROM gard_link_rotate_channels")
                for row in rows:
                    channels.append({
                        "feature": "Link Rotate", "feature_key": "",
                        "channel_id": row["channel_id"], "channel_name": row["channel_name"],
                        "channel_link": row["current_invite_link"], "added_at": row["added_at"],
                    })
            except Exception:
                pass
            try:
                main_id = await db.get_main_channel_id()
                main_link = await db.get_main_channel_link()
                if main_id and not any(x["feature"] == "Strict Entry" and x["feature_key"] == "main" and int(x["channel_id"]) == int(main_id) for x in channels):
                    channels.append({
                        "feature": "Strict Entry", "feature_key": "main",
                        "channel_id": main_id, "channel_name": "Main Channel",
                        "channel_link": main_link, "added_at": None,
                    })
            except Exception:
                pass
    return channels

async def _sync_channel_history():
    for bot_record in await _bot_records():
        bot_id = bot_record["bot_id"]
        live = await _bot_channel_records(bot_id, bot_record["owner_id"], _child_bots.get(bot_id))
        live_keys = {(x["feature"], x["feature_key"], int(x["channel_id"])) for x in live}
        async with db.acquire() as c:
            active = await c.fetch(
                "SELECT id,feature,feature_key,channel_id FROM master_channel_history WHERE bot_id=$1 AND disconnected_at IS NULL",
                bot_id
            )
            active_keys = {(r["feature"], r["feature_key"], int(r["channel_id"])) for r in active}
            for channel in live:
                key = (channel["feature"], channel["feature_key"], int(channel["channel_id"]))
                existing = await c.fetchval("""
                    SELECT id FROM master_channel_history
                    WHERE bot_id=$1 AND feature=$2 AND feature_key=$3 AND channel_id=$4
                      AND disconnected_at IS NULL
                    ORDER BY id DESC LIMIT 1
                """, bot_id, channel["feature"], channel["feature_key"], channel["channel_id"])
                if existing:
                    await c.execute("""
                        UPDATE master_channel_history
                        SET channel_name=$2,channel_link=$3,owner_id=$4,bot_username=$5
                        WHERE id=$1
                    """, existing, channel["channel_name"], channel["channel_link"], bot_record["owner_id"], bot_record["username"])
                else:
                    await c.execute("""
                        INSERT INTO master_channel_history(
                            bot_id,owner_id,bot_username,feature,feature_key,
                            channel_id,channel_name,channel_link,connected_at
                        ) VALUES($1,$2,$3,$4,$5,$6,$7,$8,COALESCE($9,NOW()))
                    """, bot_id, bot_record["owner_id"], bot_record["username"],
                         channel["feature"], channel["feature_key"], channel["channel_id"],
                         channel["channel_name"], channel["channel_link"], channel["added_at"])
            for old in active:
                key = (old["feature"], old["feature_key"], int(old["channel_id"]))
                if key not in live_keys:
                    await c.execute("UPDATE master_channel_history SET disconnected_at=NOW() WHERE id=$1", old["id"])

async def _show_channel_detail(target, history_id):
    async with db.acquire() as c:
        row = await c.fetchrow("""
            SELECT h.*,b.status AS bot_status
            FROM master_channel_history h
            LEFT JOIN master_child_bots b ON b.bot_id=h.bot_id
            WHERE h.id=$1
        """, history_id)
    if not row:
        return await target.edit_text("Channel record not found.", reply_markup=kb([[btn("Back", "master:channels")]]))
    status = "Connected" if row["disconnected_at"] is None else "Disconnected"
    connected = row["connected_at"].astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")
    lines = [
        "CHANNEL DETAILS", "",
        f"Channel: {row['channel_name']}",
        f"Channel ID: {row['channel_id']}",
        f"Feature: {row['feature']}" + (f" ({row['feature_key']})" if row["feature_key"] else ""),
        f"Child Bot: @{row['bot_username']}",
        f"Owner Telegram ID: {row['owner_id']}",
        f"Connected Since: {connected}",
        f"Channel Configuration: {status}",
        f"Child Bot Status: {row['bot_status'] or 'Deleted'}",
    ]
    if row["channel_link"]:
        lines.extend(["", "Channel Link:", row["channel_link"]])
    if row["disconnected_at"]:
        lines.append(f"Disconnected: {row['disconnected_at'].astimezone(IST).strftime('%d %b %Y, %I:%M %p IST')}")
    rows = []
    if row["disconnected_at"] is None:
        rows.append([btn("Disconnect Channel", f"master:channel_disconnect:{history_id}")])
    rows.append([btn("Back", "master:channels")])
    await target.edit_text("\n".join(lines), reply_markup=kb(rows))

async def _show_channel_history(target):
    await _sync_channel_history()
    async with db.acquire() as c:
        rows = await c.fetch("""
            SELECT id,bot_username,feature,channel_name,channel_id,disconnected_at
            FROM master_channel_history WHERE disconnected_at IS NOT NULL
            ORDER BY disconnected_at DESC LIMIT 30
        """)
    buttons = [[btn(f"@{r['bot_username']} | {r['feature']} | {r['channel_name']}", f"master:channel:{r['id']}")] for r in rows]
    buttons.append([btn("Back", "master:channels")])
    await target.edit_text(
        "CHANNEL HISTORY\n\n" + ("\n".join(f"{r['channel_name']} ({r['channel_id']}) — @{r['bot_username']}" for r in rows) if rows else "No disconnected channel history."),
        reply_markup=kb(buttons)
    )

async def _disconnect_channel(history_id):
    async with db.acquire() as c:
        row = await c.fetchrow("SELECT * FROM master_channel_history WHERE id=$1 AND disconnected_at IS NULL", history_id)
    if not row:
        return False
    bot_id, owner_id = row["bot_id"], row["owner_id"]
    child = _child_bots.get(bot_id)
    async with db.tenant_context(bot_id, owner_id, child):
        channel_id = row["channel_id"]
        if row["feature"] == "Strict Entry":
            if row["feature_key"] == "main":
                await db.remove_main_channel_link()
                async with db.acquire() as c:
                    await c.execute("DELETE FROM gard_channels WHERE channel_id=$1 AND channel_type='main'", channel_id)
            else:
                await db.remove_force_channel(channel_id)
        elif row["feature"] == "Request Approval":
            await db.remove_request_approval_channel(channel_id)
        elif row["feature"] == "Hourly Post":
            await db.remove_hourly_feature_channel(row["feature_key"], channel_id)
        elif row["feature"] == "Link Rotate":
            from link_rotate import remove_link_rotate_channel
            await remove_link_rotate_channel(channel_id)
        else:
            return False
    async with db.acquire() as c:
        await c.execute("UPDATE master_channel_history SET disconnected_at=NOW() WHERE id=$1", history_id)
    await _log(_owner_id, "channel_disconnected", {
        "bot_id": bot_id, "owner_id": owner_id, "feature": row["feature"],
        "channel_id": channel_id, "channel_name": row["channel_name"]
    })
    return True

async def _show_channels(target, page=0):
    await _sync_channel_history()
    page = max(0, int(page))
    async with db.acquire() as c:
        total = await c.fetchval("SELECT COUNT(*) FROM master_channel_history WHERE disconnected_at IS NULL")
        rows = await c.fetch("""
            SELECT id,bot_username,owner_id,feature,channel_name,channel_id
            FROM master_channel_history
            WHERE disconnected_at IS NULL
            ORDER BY bot_username,feature,channel_name
            LIMIT 8 OFFSET $1
        """, page * 8)
    lines = ["CHANNELS — ALL CHILD BOTS", f"Connected channel records: {total}", ""]
    buttons = []
    for row in rows:
        lines.append(
            f"@{row['bot_username']} | Owner: {row['owner_id']} | {row['feature']} | "
            f"{row['channel_name']} ({row['channel_id']})"
        )
        buttons.append([btn(f"@{row['bot_username']} | {row['feature']} | {row['channel_name']}", f"master:channel:{row['id']}")])
    if not rows:
        lines.append("No connected channels found.")
    nav = []
    if page > 0:
        nav.append(btn("Prev", f"master:channels:{page-1}"))
    if total > (page + 1) * 8:
        nav.append(btn("Next", f"master:channels:{page+1}"))
    if nav:
        buttons.append(nav)
    buttons.extend([
        [btn("Channel History", "master:channel_history")],
        [btn("Back", "master:dashboard")],
    ])
    await target.edit_text("\n".join(lines)[:3900], reply_markup=kb(buttons))

async def _show_activity(target):
    async with db.acquire() as c:
        rows = await c.fetch("SELECT actor_id,action,details,created_at FROM master_activity_logs ORDER BY id DESC LIMIT 15")
    lines = ["ACTIVITY LOGS", ""]
    for r in rows:
        lines.append(f"{r['created_at'].astimezone(IST).strftime('%d %b %H:%M')} | {r['action']} | Actor: {r['actor_id']}")
    await target.edit_text("\n".join(lines) if rows else "No activity recorded.", reply_markup=kb([[btn("Back", "master:dashboard")]]))

async def _show_features(target):
    async with db.acquire() as c:
        rows = await c.fetch("SELECT slug,title,is_published FROM master_features ORDER BY title")
    buttons = [[btn(f"{'PUBLISHED' if r['is_published'] else 'UNPUBLISHED'} — {r['title']}", f"master:feature:{r['slug']}")] for r in rows]
    buttons.append([btn("Back", "master:dashboard")])
    await target.edit_text("FEATURE MANAGE\n\nSelect a feature to Publish or Unpublish it for customers. This does not remove it from your personal Owner Panel.", reply_markup=kb(buttons))

async def _show_stats(target, page=0):
    records = await _bot_records()
    total_users = 0
    unique = set()
    channel_count = 0
    feature_usage = {name: 0 for name in ("Strict Entry", "Link Rotate", "Hourly Post", "Request Approval")}
    user_rows = []
    active = sum(1 for r in records if r["status"] == "active")
    for r in records:
        child = _child_bots.get(r["bot_id"])
        try:
            async with db.tenant_context(r["bot_id"], r["owner_id"], child):
                async with db.acquire() as c:
                    users = await c.fetch("SELECT user_id,username,first_name,joined_at FROM gard_users WHERE started_bot=TRUE ORDER BY joined_at DESC")
                    total_users += len(users)
                    for u in users:
                        unique.add(u["user_id"])
                        user_rows.append((r["username"], dict(u)))
            channels = await _bot_channels(r["bot_id"], r["owner_id"], child)
            channel_count += len(channels)
            for item in channels:
                for feature_name in feature_usage:
                    if f"— {feature_name}" in item:
                        feature_usage[feature_name] += 1
        except Exception:
            log.exception("Statistics query failed for Child Bot %s", r["bot_id"])
    user_rows.sort(key=lambda x: x[1]["joined_at"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    async with db.acquire() as c:
        customer_count = await c.fetchval("SELECT COUNT(*) FROM master_customers")
        broadcast = await c.fetchrow("SELECT COUNT(*)::int AS jobs,COALESCE(SUM(delivered),0)::int AS delivered,COALESCE(SUM(failed),0)::int AS failed FROM master_broadcasts")
    lines = [
        "PLATFORM STATISTICS", "",
        f"Total Customers: {customer_count}",
        f"Total Child Bots: {len(records)}",
        f"Active Bots: {active}",
        f"Suspended/Inactive Bots: {len(records)-active}",
        f"Global Unique Users: {len(unique)}",
        f"Total Bot-Member Records: {total_users}",
        f"Connected Channels: {channel_count}",
        "Configured Channels by Feature:",
        *[f"  {name}: {count}" for name, count in feature_usage.items()],
        f"Broadcast Jobs: {broadcast['jobs']}",
        f"Broadcast Delivered: {broadcast['delivered']}",
        f"Broadcast Failed: {broadcast['failed']}",
        "", "USER LIST"
    ]
    subset = user_rows[page*8:(page+1)*8]
    for username, u in subset:
        lines.append(f"@{username} | ID: {u['user_id']} | @{u['username'] or 'No username'}")
    nav = []
    if page > 0:
        nav.append(btn("Prev", f"master:users:{page-1}"))
    if len(user_rows) > (page+1)*8:
        nav.append(btn("Next", f"master:users:{page+1}"))
    rows = [nav] if nav else []
    rows.extend([
        [btn("All Users", "master:users:0")],
        [btn("Download CSV", "master:export:csv"), btn("Download Excel", "master:export:xlsx")],
        [btn("Back", "master:dashboard")],
    ])
    await target.edit_text("\n".join(lines)[:3900], reply_markup=kb(rows))

async def _export_users(target, file_type):
    records = await _bot_records()
    rows = []
    for r in records:
        child = _child_bots.get(r["bot_id"])
        async with db.tenant_context(r["bot_id"], r["owner_id"], child):
            async with db.acquire() as c:
                try:
                    users = await c.fetch("SELECT user_id,username,first_name,joined_at,is_blocked FROM gard_users WHERE started_bot=TRUE ORDER BY joined_at")
                except Exception:
                    users = []
        for u in users:
            rows.append([r["bot_id"], r["username"], r["owner_id"], u["user_id"], u["username"] or "", u["first_name"] or "", u["joined_at"].isoformat() if u["joined_at"] else "", "Blocked" if u["is_blocked"] else "Active"])
    headers = ["Child Bot ID","Child Bot Username","Bot Owner Telegram ID","User Telegram ID","User Username","First Name","Joined At","Status"]
    if file_type == "csv":
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(headers)
        writer.writerows(rows)
        data = stream.getvalue().encode("utf-8-sig")
        filename, mime = "gard-child-bot-users.csv", "text/csv"
    else:
        from openpyxl import Workbook
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Child Bot Users"
        sheet.append(headers)
        for row in rows:
            sheet.append(row)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        stream = io.BytesIO()
        workbook.save(stream)
        data = stream.getvalue()
        filename, mime = "gard-child-bot-users.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    await target.answer_document(BufferedInputFile(data, filename=filename), caption=f"Child Bot user export — {len(rows)} membership records.")

def _broadcast_content(message):
    content = {"type": message.content_type}
    if message.text:
        content["text"] = message.text
        content["entities"] = [e.model_dump(exclude_none=True) for e in (message.entities or [])]
    if message.caption:
        content["caption"] = message.caption
        content["caption_entities"] = [e.model_dump(exclude_none=True) for e in (message.caption_entities or [])]
    media_attrs = ("photo","video","animation","document","audio","voice","sticker")
    for attr in media_attrs:
        value = getattr(message, attr, None)
        if value:
            if attr == "photo":
                value = value[-1]
            content["file_id"] = value.file_id
            filename = getattr(value, "file_name", None)
            if not filename:
                extensions = {
                    "photo": ".jpg", "video": ".mp4", "animation": ".mp4",
                    "audio": ".mp3", "voice": ".ogg", "sticker": (
                        ".webm" if getattr(value, "is_video", False) else
                        ".tgs" if getattr(value, "is_animated", False) else ".webp"
                    ),
                }
                filename = "broadcast" + extensions.get(attr, ".bin")
            content["file_name"] = filename
            content["emoji"] = getattr(value, "emoji", None)
            break
    if not content.get("text") and not content.get("file_id"):
        raise ValueError("Unsupported content. Send text, photo, video, animation, sticker, audio, voice or a document.")
    return content

async def _begin_broadcast_content(state, target, scheduled, bot_ids):
    await state.update_data(broadcast_scheduled=scheduled, broadcast_bot_ids=bot_ids)
    await state.set_state(MasterFlow.broadcast_content)
    await target.edit_text(
        "BROADCAST CONTENT\n\nSend one text, photo, video, animation, sticker, audio, voice message or document. The Master Bot will securely relay the content through each selected Child Bot.",
        reply_markup=kb([[btn("Cancel", "master:broadcast")]])
    )

async def _create_broadcast_job(content, links, bot_ids, scheduled_at=None):
    async with db.acquire() as c:
        job_id = await c.fetchval("""
            INSERT INTO master_broadcasts(content,links,target_bot_ids,status,scheduled_at)
            VALUES($1::jsonb,$2::jsonb,$3::jsonb,$4,$5) RETURNING id
        """, json.dumps(content), json.dumps(links), json.dumps(bot_ids),
             "scheduled" if scheduled_at else "preparing", scheduled_at)
    if not scheduled_at:
        await _prepare_broadcast_targets(job_id, bot_ids)
    return job_id

async def _prepare_broadcast_targets(job_id, bot_ids):
    total = 0
    for bot_id in bot_ids:
        async with db.acquire() as c:
            record = await c.fetchrow("SELECT owner_id FROM master_child_bots WHERE bot_id=$1 AND status='active'", bot_id)
        if not record:
            continue
        ids = await _bot_user_ids(bot_id, record["owner_id"], _child_bots.get(bot_id))
        async with db.acquire() as c:
            await c.execute("""
                INSERT INTO master_broadcast_targets(broadcast_id,bot_id,recipients,status)
                VALUES($1,$2,$3::jsonb,$4) ON CONFLICT(broadcast_id,bot_id) DO NOTHING
            """, job_id, bot_id, json.dumps(ids), "pending" if ids else "completed")
        total += len(ids)
    async with db.acquire() as c:
        await c.execute("UPDATE master_broadcasts SET total=$2,status='sending',started_at=NOW() WHERE id=$1", job_id, total)
        if total == 0:
            await c.execute("UPDATE master_broadcasts SET status='completed',finished_at=NOW() WHERE id=$1", job_id)

async def _download_bytes(master_bot, file_id):
    telegram_file = await master_bot.get_file(file_id)
    stream = await master_bot.download_file(telegram_file.file_path)
    return stream.getvalue() if hasattr(stream, "getvalue") else bytes(stream)

async def _send_payload(child, user_id, content, links, master_bot, file_bytes=None):
    rows = []
    for i in range(0, len(links), 2):
        rows.append([InlineKeyboardButton(text=x[0], url=x[1]) for x in links[i:i+2]])
    markup = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
    entities = [MessageEntity(**e) for e in content.get("entities", [])]
    caption_entities = [MessageEntity(**e) for e in content.get("caption_entities", [])]
    kind = content.get("type")
    if kind == "text":
        return await child.send_message(user_id, content.get("text",""), entities=entities or None, reply_markup=markup)
    if file_bytes is None:
        file_bytes = await _download_bytes(master_bot, content["file_id"])
    file = BufferedInputFile(file_bytes, filename=content.get("file_name") or "broadcast.bin")
    caption = content.get("caption")
    common = {"caption": caption, "caption_entities": caption_entities or None, "reply_markup": markup}
    if kind == "photo":
        return await child.send_photo(user_id, file, **common)
    if kind == "video":
        return await child.send_video(user_id, file, **common)
    if kind == "animation":
        return await child.send_animation(user_id, file, **common)
    if kind == "document":
        return await child.send_document(user_id, file, **common)
    if kind == "audio":
        return await child.send_audio(user_id, file, **common)
    if kind == "voice":
        return await child.send_voice(user_id, file, **common)
    if kind == "sticker":
        return await child.send_sticker(user_id, file, reply_markup=markup)
    raise ValueError(f"Unsupported broadcast content type: {kind}")

async def _process_target_unlocked(target_row):
    target_id = target_row["id"]
    job_id = target_row["broadcast_id"]
    bot_id = target_row["bot_id"]
    async with db.acquire() as c:
        job = await c.fetchrow("SELECT content,links FROM master_broadcasts WHERE id=$1", job_id)
        record = await c.fetchrow("SELECT owner_id,token_encrypted,status FROM master_child_bots WHERE bot_id=$1", bot_id)
    if not job or not record or record["status"] != "active":
        async with db.acquire() as c:
            await c.execute("UPDATE master_broadcast_targets SET status='failed',last_error='Child Bot inactive or unavailable' WHERE id=$1", target_id)
        return
    content = job["content"] if isinstance(job["content"], dict) else json.loads(job["content"])
    links = job["links"] if isinstance(job["links"], list) else json.loads(job["links"])
    recipients = target_row["recipients"] if isinstance(target_row["recipients"], list) else json.loads(target_row["recipients"])
    child = _child_bots.get(bot_id)
    close_after = False
    if child is None:
        child = Bot(decrypt_token(record["token_encrypted"]))
        close_after = True
    delivered = target_row["delivered"]
    failed = target_row["failed"]
    index = target_row["next_index"]
    async with db.tenant_context(bot_id, record["owner_id"], child):
        file_bytes = await _download_bytes(_master_bot, content["file_id"]) if content.get("file_id") else None
        for pos in range(index, len(recipients)):
            user_id = int(recipients[pos])
            attempt = 0
            while True:
                try:
                    await _send_payload(child, user_id, content, links, _master_bot, file_bytes)
                    delivered += 1
                    break
                except TelegramRetryAfter as exc:
                    wait = max(1, int(exc.retry_after)) + 1
                    log.warning("Broadcast rate limited by Child Bot %s; waiting %s seconds", bot_id, wait)
                    await asyncio.sleep(wait)
                except TelegramForbiddenError:
                    failed += 1
                    try:
                        async with db.acquire() as c:
                            await c.execute("UPDATE gard_users SET is_blocked=TRUE WHERE user_id=$1", user_id)
                    except Exception:
                        pass
                    break
                except TelegramNetworkError:
                    attempt += 1
                    if attempt <= 5:
                        await asyncio.sleep(min(60, 2 ** attempt))
                        continue
                    failed += 1
                    break
                except TelegramBadRequest as exc:
                    failed += 1
                    log.info("Broadcast skipped user %s for Child Bot %s: %s", user_id, bot_id, exc)
                    break
                except Exception:
                    attempt += 1
                    if attempt <= 3:
                        await asyncio.sleep(min(30, 2 ** attempt))
                        continue
                    failed += 1
                    log.exception("Broadcast delivery failed for user %s via Child Bot %s", user_id, bot_id)
                    break
            async with db.tenant_context(None, None, _master_bot):
                async with db.acquire() as c:
                    await c.execute("""
                        UPDATE master_broadcast_targets
                        SET next_index=$2,delivered=$3,failed=$4,status=$5,next_attempt_at=NOW()
                        WHERE id=$1
                    """, target_id, pos+1, delivered, failed, "completed" if pos+1 >= len(recipients) else "sending")
            if (pos + 1) % BROADCAST_BATCH_SIZE == 0:
                await asyncio.sleep(BROADCAST_BATCH_DELAY)
            else:
                await asyncio.sleep(BROADCAST_MESSAGE_DELAY)
    if close_after:
        await child.session.close()

async def _process_target(target_row):
    bot_id = int(target_row["bot_id"])
    lock = _broadcast_locks.setdefault(bot_id, asyncio.Lock())
    async with lock:
        await _process_target_unlocked(target_row)

async def _refresh_broadcast_totals(job_id):
    async with db.acquire() as c:
        row = await c.fetchrow("""
            SELECT COUNT(*)::int AS targets,
                   COUNT(*) FILTER(WHERE status IN ('completed','failed'))::int AS finished,
                   COALESCE(SUM(delivered),0)::int AS delivered,
                   COALESCE(SUM(failed),0)::int AS failed
            FROM master_broadcast_targets WHERE broadcast_id=$1
        """, job_id)
        if row["targets"] and row["targets"] == row["finished"]:
            await c.execute("UPDATE master_broadcasts SET status='completed',delivered=$2,failed=$3,finished_at=NOW() WHERE id=$1", job_id, row["delivered"], row["failed"])
        else:
            await c.execute("UPDATE master_broadcasts SET delivered=$2,failed=$3 WHERE id=$1", job_id, row["delivered"], row["failed"])

async def master_broadcast_worker(master_bot):
    while True:
        try:
            # Claim due schedules and recover jobs interrupted while preparing.
            async with db.acquire() as c:
                async with c.transaction():
                    due = await c.fetch("""
                        SELECT id,target_bot_ids FROM master_broadcasts
                        WHERE (status='scheduled' AND scheduled_at<=NOW())
                           OR status='preparing'
                        ORDER BY scheduled_at NULLS FIRST,id
                        LIMIT 5 FOR UPDATE SKIP LOCKED
                    """)
                    for item in due:
                        await c.execute(
                            "UPDATE master_broadcasts SET status='preparing' WHERE id=$1",
                            item["id"]
                        )
            for item in due:
                ids = item["target_bot_ids"] if isinstance(item["target_bot_ids"], list) else json.loads(item["target_bot_ids"])
                await _prepare_broadcast_targets(item["id"], ids)

            async with db.acquire() as c:
                targets = await c.fetch("""
                    SELECT * FROM master_broadcast_targets
                    WHERE status IN ('pending','sending') AND next_attempt_at<=NOW()
                    ORDER BY id LIMIT 20
                """)
            if targets:
                results = await asyncio.gather(
                    *[_process_target(dict(row)) for row in targets],
                    return_exceptions=True
                )
                for row, result in zip(targets, results):
                    if isinstance(result, Exception):
                        log.error(
                            "Broadcast target %s for job %s will resume from saved progress: %s",
                            row["id"], row["broadcast_id"], result
                        )
                jobs = {row["broadcast_id"] for row in targets}
                for job_id in jobs:
                    await _refresh_broadcast_totals(job_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Master broadcast worker failed")
        await asyncio.sleep(2)

def master_router(owner_id, dispatcher, master_bot):
    global _owner_id, _dispatcher, _master_bot
    _owner_id, _dispatcher, _master_bot = int(owner_id), dispatcher, master_bot
    router = Router(name="gard-master-platform")

    def is_owner(user_id):
        return _is_master_owner(user_id)

    @router.message(Command("bot", ignore_case=True))
    async def master_command(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        if message.chat.type != "private":
            return await message.reply("Open the Master Bot in a private chat to access the dashboard.")
        await state.clear()
        await message.answer("MASTER OWNER DASHBOARD", reply_markup=master_dashboard_keyboard())

    @router.callback_query(F.data.startswith("master:"))
    async def master_callbacks(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        key = call.data.split(":")
        action = key[1]
        if action == "dashboard":
            await state.clear()
            await call.message.edit_text("MASTER OWNER DASHBOARD", reply_markup=master_dashboard_keyboard())
        elif action == "back":
            await call.message.edit_text("OWNER PANEL", reply_markup=owner_main_keyboard())
        elif action == "broadcast":
            await state.clear()
            await call.message.edit_text("BROADCAST\n\nChoose a new or scheduled broadcast, then select the audience.", reply_markup=broadcast_keyboard())
        elif action == "broadcast_new":
            await state.clear()
            await state.update_data(broadcast_scheduled=False)
            await call.message.edit_text("Choose the audience for this broadcast.", reply_markup=kb([
                [btn("All Bots", "master:broadcast_all"), btn("Select Bot", "master:broadcast_select")],
                [btn("Back", "master:broadcast")]
            ]))
        elif action == "broadcast_schedule":
            await state.clear()
            await state.update_data(broadcast_scheduled=True)
            await call.message.edit_text("Choose the audience for the scheduled broadcast.", reply_markup=kb([
                [btn("All Bots", "master:broadcast_all"), btn("Select Bot", "master:broadcast_select")],
                [btn("Back", "master:broadcast")]
            ]))
        elif action == "broadcast_all":
            data = await state.get_data()
            scheduled = bool(data.get("broadcast_scheduled", False))
            async with db.acquire() as c:
                ids = [r["bot_id"] for r in await c.fetch("SELECT bot_id FROM master_child_bots WHERE status='active' ORDER BY bot_id")]
            await _begin_broadcast_content(state, call.message, scheduled, ids)
        elif action == "broadcast_select":
            records = await _bot_records(active_only=True)
            counts = []
            for r in records:
                count = await _bot_user_count(r["bot_id"], r["owner_id"], _child_bots.get(r["bot_id"]))
                counts.append((count, r))
            counts.sort(key=lambda x: x[0], reverse=True)
            data = await state.get_data()
            selected = set(data.get("broadcast_bot_ids", []))
            rows = []
            for count, r in counts:
                mark = "✓ " if r["bot_id"] in selected else ""
                rows.append([btn(f"{mark}@{r['username']} — {count} users", f"master:selectbot:{r['bot_id']}")])
            rows.append([btn("Done", "master:select_done")])
            rows.append([btn("Back", "master:broadcast")])
            await call.message.edit_text("SELECT CHILD BOTS\n\nSorted by user count, highest first. Tap bots to select or deselect.", reply_markup=kb(rows))
        elif action == "selectbot":
            bot_id = int(key[2])
            data = await state.get_data()
            selected = set(data.get("broadcast_bot_ids", []))
            if bot_id in selected:
                selected.remove(bot_id)
            else:
                selected.add(bot_id)
            await state.update_data(broadcast_bot_ids=list(selected))
            records = await _bot_records(active_only=True)
            counts = []
            for r in records:
                count = await _bot_user_count(r["bot_id"], r["owner_id"], _child_bots.get(r["bot_id"]))
                counts.append((count, r))
            counts.sort(key=lambda x: x[0], reverse=True)
            rows = [[btn(f"{'✓ ' if r['bot_id'] in selected else ''}@{r['username']} — {count} users", f"master:selectbot:{r['bot_id']}")] for count, r in counts]
            rows.extend([[btn("Done", "master:select_done")], [btn("Back", "master:broadcast")]])
            await call.message.edit_text("SELECT CHILD BOTS\n\nTap to select or deselect.", reply_markup=kb(rows))
        elif action == "select_done":
            data = await state.get_data()
            ids = data.get("broadcast_bot_ids", [])
            if not ids:
                return await call.answer("Select at least one active Child Bot.", show_alert=True)
            await _begin_broadcast_content(state, call.message, bool(data.get("broadcast_scheduled", False)), ids)
        elif action == "broadcast_confirm":
            data = await state.get_data()
            content = data.get("broadcast_content")
            bot_ids = data.get("broadcast_bot_ids", [])
            if not content or not bot_ids:
                return await call.answer("Broadcast draft expired. Start again.", show_alert=True)
            scheduled_at = None
            if data.get("broadcast_scheduled_at"):
                scheduled_at = datetime.fromisoformat(data["broadcast_scheduled_at"])
            job_id = await _create_broadcast_job(content, data.get("broadcast_links", []), bot_ids, scheduled_at)
            await state.clear()
            await _log(call.from_user.id, "broadcast_created", {"broadcast_id": job_id, "bot_ids": bot_ids, "scheduled_at": scheduled_at.isoformat() if scheduled_at else None})
            await call.message.edit_text(
                f"Broadcast #{job_id} scheduled for {scheduled_at.astimezone(IST).strftime('%d %b %Y, %I:%M %p IST')}." if scheduled_at else f"Broadcast #{job_id} queued. Delivery will run in batches with automatic rate-limit recovery.",
                reply_markup=broadcast_keyboard()
            )
        elif action == "broadcast_stats":
            async with db.acquire() as c:
                s = await c.fetchrow("""
                    SELECT COUNT(*)::int AS count,COALESCE(SUM(total),0)::int AS total,
                           COALESCE(SUM(delivered),0)::int AS delivered,COALESCE(SUM(failed),0)::int AS failed,
                           COUNT(*) FILTER(WHERE status='sending')::int AS sending,
                           COUNT(*) FILTER(WHERE status='preparing')::int AS preparing,
                           COUNT(*) FILTER(WHERE status='scheduled')::int AS scheduled
                    FROM master_broadcasts
                """)
                recent = await c.fetch("SELECT id,status,total,delivered,failed,created_at FROM master_broadcasts ORDER BY id DESC LIMIT 8")
                by_bot = await c.fetch("""
                    SELECT b.username,t.bot_id,
                           COUNT(*)::int AS jobs,
                           COALESCE(SUM(t.delivered),0)::int AS delivered,
                           COALESCE(SUM(t.failed),0)::int AS failed
                    FROM master_broadcast_targets t
                    JOIN master_child_bots b ON b.bot_id=t.bot_id
                    GROUP BY b.username,t.bot_id
                    ORDER BY delivered DESC
                    LIMIT 10
                """)
            lines = ["BROADCAST STATS", "", f"Broadcasts: {s['count']}", f"Target records: {s['total']}", f"Delivered: {s['delivered']}", f"Failed: {s['failed']}", f"Preparing: {s['preparing']}", f"Sending: {s['sending']}", f"Scheduled: {s['scheduled']}", "", "BY CHILD BOT"]
            lines.extend(f"@{r['username']} | Jobs: {r['jobs']} | Sent: {r['delivered']} | Failed: {r['failed']}" for r in by_bot)
            lines.extend(["", "RECENT"])
            lines.extend(f"#{r['id']} | {r['status']} | {r['delivered']}/{r['total']} sent | Failed: {r['failed']}" for r in recent)
            await call.message.edit_text("\n".join(lines), reply_markup=broadcast_keyboard())
        elif action == "bots":
            page = int(key[2]) if len(key) > 2 else 0
            await _show_bot_list(call.message, page)
        elif action == "bot":
            await _show_bot_detail(call.message, int(key[2]))
        elif action == "reveal":
            bot_id = int(key[2])
            async with db.acquire() as c:
                encrypted = await c.fetchval("SELECT token_encrypted FROM master_child_bots WHERE bot_id=$1", bot_id)
            if call.message.chat.type != "private":
                return await call.answer("Token reveal is available only in the private chat with the Master Bot.", show_alert=True)
            if not encrypted:
                return await call.answer("Token not found.", show_alert=True)
            token = decrypt_token(encrypted)
            await call.message.answer(f"Child Bot token for {bot_id}:\n\n<code>{token}</code>\n\nKeep this credential private.", parse_mode="HTML")
            await call.answer("Token revealed in this private chat.", show_alert=True)
        elif action == "toggle":
            bot_id = int(key[2])
            async with db.acquire() as c:
                row = await c.fetchrow("SELECT owner_id,status FROM master_child_bots WHERE bot_id=$1", bot_id)
            if not row:
                return await call.answer("Bot not found.", show_alert=True)
            if row["status"] == "active":
                await stop_child_runtime(bot_id, mark_inactive=True)
            else:
                async with db.acquire() as c:
                    encrypted = await c.fetchval("SELECT token_encrypted FROM master_child_bots WHERE bot_id=$1", bot_id)
                await start_child_runtime(bot_id, row["owner_id"], decrypt_token(encrypted))
            await _log(call.from_user.id, "child_bot_status_changed", {"bot_id": bot_id})
            await _show_bot_detail(call.message, bot_id)
        elif action == "delete":
            bot_id = int(key[2])
            await call.message.edit_text(
                f"DELETE CHILD BOT {bot_id}?\n\nThis permanently removes its registration and tenant data. This cannot be undone.",
                reply_markup=kb([[btn("Confirm Delete", f"master:delete_yes:{bot_id}"), btn("Cancel", f"master:bot:{bot_id}")]])
            )
        elif action == "delete_yes":
            bot_id = int(key[2])
            await stop_child_runtime(bot_id, mark_inactive=False)
            async with db.acquire() as c:
                await c.execute("UPDATE master_channel_history SET disconnected_at=COALESCE(disconnected_at,NOW()) WHERE bot_id=$1", bot_id)
                await c.execute("DELETE FROM master_child_bots WHERE bot_id=$1", bot_id)
                await c.execute(f'DROP SCHEMA IF EXISTS "tenant_{bot_id}" CASCADE')
            await _log(call.from_user.id, "child_bot_deleted", {"bot_id": bot_id})
            await _show_bot_list(call.message)
        elif action == "customers":
            await state.clear()
            page = int(key[2]) if len(key) > 2 else 0
            await _show_customers(call.message, page)
        elif action == "customer":
            page = int(key[3]) if len(key) > 3 else 0
            await _show_customer(call.message, int(key[2]), page)
        elif action == "limit":
            direction, owner = key[2], int(key[3])
            page = int(key[4]) if len(key) > 4 else 0
            async with db.acquire() as c:
                await c.execute("""
                    UPDATE master_customers
                    SET max_bots=GREATEST(0,max_bots + $2),updated_at=NOW()
                    WHERE owner_id=$1
                """, owner, 1 if direction == "+" else -1)
            await _log(call.from_user.id, "customer_bot_limit_changed", {"customer_id": owner, "direction": direction})
            await _show_customer(call.message, owner, page)
        elif action == "customer_search":
            await state.clear()
            await state.set_state(MasterFlow.customer_search)
            await call.message.edit_text("CUSTOMER SEARCH\n\nSend the customer's Telegram User ID.", reply_markup=kb([[btn("Back", "master:customers")]]))
        elif action == "support":
            await state.clear()
            support = await get_setting("customer_support")
            await call.message.edit_text(f"HELP SETTINGS\n\nCurrent instructions:\n\n{support}", reply_markup=kb([
                [btn("Edit Instructions", "master:support_edit")],
                [btn("Back", "master:customers")]
            ]))
        elif action == "support_edit":
            await state.clear()
            await state.set_state(MasterFlow.support_edit)
            await call.message.edit_text("Send the complete Help instructions, including your preferred contact username and links. The same text will appear for every customer.", reply_markup=kb([[btn("Cancel", "master:support")]]))
        elif action == "features":
            await _show_features(call.message)
        elif action == "feature":
            slug = key[2]
            async with db.acquire() as c:
                row = await c.fetchrow("SELECT title,is_published FROM master_features WHERE slug=$1", slug)
            if not row:
                return await call.answer("Feature not found.", show_alert=True)
            action_text = "Unpublish" if row["is_published"] else "Publish"
            await call.message.edit_text(f"{row['title']}\n\nCurrent status: {'Published' if row['is_published'] else 'Unpublished'}\n\nPublish makes this feature visible to customers. Unpublish hides it from customer menus without removing it from your Owner Panel.", reply_markup=kb([
                [btn(action_text, f"master:feature_toggle:{slug}")],
                [btn("Back", "master:features")]
            ]))
        elif action == "feature_toggle":
            slug = key[2]
            async with db.acquire() as c:
                row = await c.fetchrow("UPDATE master_features SET is_published=NOT is_published,updated_at=NOW() WHERE slug=$1 RETURNING title,is_published", slug)
            if row:
                db.set_feature_published(slug, row["is_published"])
                await _log(call.from_user.id, "feature_publish_status_changed", {"feature": slug, "published": row["is_published"]})
            await _show_features(call.message)
        elif action == "channels":
            page = int(key[2]) if len(key) > 2 else 0
            await _show_channels(call.message, page)
        elif action == "channel":
            await _show_channel_detail(call.message, int(key[2]))
        elif action == "channel_history":
            await _show_channel_history(call.message)
        elif action == "channel_disconnect":
            history_id = int(key[2])
            await call.message.edit_text(
                "DISCONNECT CHANNEL?\n\nThis removes the channel from the Child Bot's active feature configuration. Its history will remain in Master Owner logs.",
                reply_markup=kb([
                    [btn("Confirm Disconnect", f"master:channel_disconnect_yes:{history_id}")],
                    [btn("Cancel", f"master:channel:{history_id}")],
                ])
            )
        elif action == "channel_disconnect_yes":
            history_id = int(key[2])
            changed = await _disconnect_channel(history_id)
            if changed:
                await call.answer("Channel disconnected.", show_alert=True)
                await _show_channels(call.message)
            else:
                await call.answer("Channel is no longer connected.", show_alert=True)
                await _show_channels(call.message)
        elif action == "activity":
            await _show_activity(call.message)
        elif action == "security":
            await call.message.edit_text(
                "SECURITY\n\nIDENTITY PROTECTION\n• Main Owner identity and Telegram details are not shown in customer-facing pages.\n• Main Owner management commands and callbacks are checked server-side.\n• Child Bot tokens are encrypted at rest and can be revealed only from this Main Owner dashboard.\n\nTENANT ISOLATION\n• Every Child Bot uses a separate PostgreSQL schema.\n• User records, channels, requests, posts and settings are isolated by Child Bot.\n• Child Bot owner controls are scoped to that bot's tenant.",
                reply_markup=kb([[btn("Back", "master:dashboard")]])
            )
        elif action == "stats":
            await _show_stats(call.message)
        elif action == "users":
            await _show_stats(call.message, int(key[2]))
        elif action == "export":
            await _export_users(call.message, key[2])
        else:
            await call.answer()
            return
        await call.answer()


    @router.message(MasterFlow.broadcast_content)
    async def broadcast_content_receive(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        if (message.text or "").strip().lower() == "/cancel":
            await state.clear()
            return await message.answer("Broadcast cancelled.", reply_markup=master_dashboard_keyboard())
        try:
            content = _broadcast_content(message)
        except ValueError as exc:
            return await message.answer(str(exc))
        await state.update_data(
            broadcast_content=content,
            broadcast_source_chat=message.chat.id,
            broadcast_source_message=message.message_id
        )
        await state.set_state(MasterFlow.broadcast_links)
        await message.answer(
            "OPTIONAL INLINE BUTTONS\n\nAdd one button per line using:\nButton label | https://example.com\n\nUse HTTPS links only. Maximum 8 buttons. Send SKIP if no buttons are needed."
        )

    @router.message(MasterFlow.broadcast_links)
    async def broadcast_links_receive(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        if (message.text or "").strip().lower() == "/cancel":
            await state.clear()
            return await message.answer("Broadcast cancelled.", reply_markup=master_dashboard_keyboard())
        raw = (message.text or "").strip()
        links = []
        if raw.upper() != "SKIP":
            for line in raw.splitlines():
                if "|" not in line:
                    return await message.answer("Use this format: Button label | https://example.com")
                label, url = [part.strip() for part in line.split("|", 1)]
                if not label or not url.startswith("https://"):
                    return await message.answer("Each button needs a label and an HTTPS URL.")
                links.append([label[:60], url])
            if len(links) > 8:
                return await message.answer("Maximum 8 inline buttons.")
        await state.update_data(broadcast_links=links)
        data = await state.get_data()
        if data.get("broadcast_scheduled"):
            await state.set_state(MasterFlow.broadcast_time)
            return await message.answer(
                "SCHEDULE DATE & TIME\n\nEnter a future date and time in India Standard Time (IST).\nFormat: YYYY-MM-DD HH:MM\nExample: 2026-11-20 18:30"
            )
        await _show_broadcast_preview(message, state)

    @router.message(MasterFlow.broadcast_time)
    async def broadcast_time_receive(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        if (message.text or "").strip().lower() == "/cancel":
            await state.clear()
            return await message.answer("Broadcast cancelled.", reply_markup=master_dashboard_keyboard())
        try:
            local = datetime.strptime((message.text or "").strip(), "%Y-%m-%d %H:%M").replace(tzinfo=IST)
        except ValueError:
            return await message.answer("Invalid format. Use YYYY-MM-DD HH:MM in IST.")
        if local <= datetime.now(IST):
            return await message.answer("Schedule time must be in the future.")
        await state.update_data(broadcast_scheduled_at=local.astimezone(timezone.utc).isoformat())
        await _show_broadcast_preview(message, state)

    async def _show_broadcast_preview(message, state):
        data = await state.get_data()
        try:
            await _master_bot.copy_message(
                message.chat.id,
                data["broadcast_source_chat"],
                data["broadcast_source_message"]
            )
        except Exception:
            log.exception("Could not create broadcast preview")
        await message.answer(
            "Review the content above. Confirm to queue this broadcast. Each Child Bot will send to its own users; duplicate users across multiple Child Bots will receive one message from each selected bot.",
            reply_markup=kb([[btn("Confirm Broadcast", "master:broadcast_confirm"), btn("Cancel", "master:broadcast")]])
        )

    @router.message(Command("cancel"))
    async def cancel_master_flow(message: Message, state: FSMContext):
        if await state.get_state() is None:
            return
        await state.clear()
        if is_owner(message.from_user.id):
            await message.answer("Operation cancelled.", reply_markup=master_dashboard_keyboard())
        else:
            await _catalog_page(message, message.from_user.id)

    @router.message(MasterFlow.customer_search)
    async def customer_search_receive(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        if (message.text or "").strip().lower() == "/cancel":
            await state.clear()
            return await message.answer("Customer search cancelled.", reply_markup=master_dashboard_keyboard())
        try:
            customer_id = int((message.text or "").strip())
        except ValueError:
            return await message.answer("Send a valid numeric Telegram User ID.")
        await state.clear()
        async with db.acquire() as c:
            r = await c.fetchrow("""
                SELECT c.owner_id,c.username,c.max_bots,c.created_at,
                       COUNT(b.bot_id)::int AS bot_count
                FROM master_customers c LEFT JOIN master_child_bots b ON b.owner_id=c.owner_id
                WHERE c.owner_id=$1 GROUP BY c.owner_id,c.username,c.max_bots,c.created_at
            """, customer_id)
        if not r:
            return await message.answer("Customer not found.", reply_markup=kb([[btn("Back", "master:customers")]]))
        await message.answer(
            "CUSTOMER PROFILE\n\n"
            f"Telegram ID: {r['owner_id']}\n"
            f"Username: @{r['username'] or 'No username'}\n"
            f"Child Bots: {r['bot_count']}\n"
            f"Bot Limit: {r['max_bots']}\n"
            f"Created: {r['created_at'].astimezone(IST).strftime('%d %b %Y')}",
            reply_markup=kb([
                [btn("Increase Limit +1", f"master:limit:+:{customer_id}"), btn("Decrease Limit -1", f"master:limit:-:{customer_id}")],
                [btn("Help Settings", "master:support")],
                [btn("Back", "master:customers")],
            ])
        )

    @router.message(MasterFlow.support_edit)
    async def support_edit_save(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        if (message.text or "").strip().lower() == "/cancel":
            await state.clear()
            return await message.answer("Help instructions edit cancelled.", reply_markup=master_dashboard_keyboard())
        if not message.text:
            return await message.answer("Please send the support instructions as text.")
        await set_setting("customer_support", message.text[:3500])
        await state.clear()
        await _log(message.from_user.id, "customer_support_updated")
        await message.answer("Help instructions updated. All Child Bots will show the new text automatically.", reply_markup=master_dashboard_keyboard())

    @router.message(MasterFlow.child_token)
    async def child_token_receive(message: Message, state: FSMContext):
        if db.current_tenant_id() is not None or is_owner(message.from_user.id):
            return
        if message.chat.type != "private":
            return await message.reply("Send Child Bot tokens only in the private chat with the Master Bot.")

        token = (message.text or "").strip()
        if token.lower() == "/cancel":
            await state.clear()
            return await _catalog_page(message, message.from_user.id)

        # Never leave a BotFather credential sitting in the chat history.
        with suppress(Exception):
            await message.delete()

        if len(token) < 30 or token.count(":") != 1 or not token.split(":", 1)[0].isdigit():
            return await message.answer(
                "Token format looks incorrect. Copy the complete HTTP API token from BotFather and send it again."
            )

        limit = await _customer_bot_limit(message.from_user.id, message.from_user.username)
        if limit["used"] >= limit["max_bots"]:
            await state.clear()
            return await message.answer(
                f"Your Child Bot limit is {limit['max_bots']}. Contact support to request an increase."
            )

        candidate = None
        stage = "telegram_validation"
        try:
            # Validate the credential directly against Telegram before touching
            # tenant/database state. Strip whitespace but otherwise preserve it.
            candidate = Bot(token=token)
            me = await candidate.get_me()
            if not me.is_bot or not me.username:
                raise ValueError("Telegram did not return a valid bot account.")
            if _master_bot and me.id == _master_bot.id:
                raise ValueError("You cannot register the Master Bot as a Child Bot.")

            stage = "tenant_setup"
            await db.ensure_tenant_schema(me.id, message.from_user.id, candidate)

            stage = "database_registration"
            await _save_child_bot(
                message.from_user.id, message.from_user.username,
                token, me.id, me.first_name, me.username
            )

            stage = "child_runtime_start"
            started = await start_child_runtime(me.id, message.from_user.id, token)
            await state.clear()
            if not started:
                log.error(
                    "Child Bot %s passed Telegram validation and was saved, "
                    "but its runtime failed to start (customer=%s).",
                    me.id, message.from_user.id
                )
                return await message.answer(
                    "Token verified and bot registered, but the bot could not start. "
                    "Please contact support; your registration is saved."
                )

            await message.answer(
                f"CHILD BOT CREATED\n\nUsername: @{me.username}\n"
                f"Bot link: https://t.me/{me.username}\n"
                f"Bot limit: {limit['used']+1}/{limit['max_bots']}\n\n"
                "Open your Child Bot and press /start to access its Owner Panel.",
                reply_markup=kb([[btn("Back to Features", "catalog:home")]])
            )
        except TelegramUnauthorizedError:
            log.warning(
                "Child Bot token rejected by Telegram (customer=%s).",
                message.from_user.id
            )
            await message.answer(
                "Telegram rejected this token. It may be revoked, incomplete, or copied incorrectly. "
                "Generate a fresh token with BotFather and send the complete token."
            )
        except TelegramNetworkError:
            log.exception(
                "Telegram network error during Child Bot registration (customer=%s, stage=%s).",
                message.from_user.id, stage
            )
            await message.answer(
                "Could not reach Telegram to verify the token. Please try again in a minute."
            )
        except ValueError as exc:
            await message.answer(str(exc))
        except Exception as exc:
            log.exception(
                "Child Bot registration failed (customer=%s, stage=%s, error_type=%s).",
                message.from_user.id, stage, type(exc).__name__
            )
            if stage == "telegram_validation":
                reply = (
                    "Could not verify this token with Telegram. Check that it is the complete, "
                    "current token from BotFather and try again."
                )
            elif stage == "tenant_setup":
                reply = (
                    "Telegram accepted your token, but the server could not prepare this bot's "
                    "database. The issue is on our server, not your token. Please try again later."
                )
            elif stage == "database_registration":
                reply = (
                    "Telegram accepted your token, but the server could not save the bot registration. "
                    "Please contact support; do not keep generating new tokens."
                )
            else:
                reply = (
                    "The token was accepted, but an internal error occurred while starting the bot. "
                    "Please contact support; do not generate another token."
                )
            await message.answer(reply)
        finally:
            if candidate is not None:
                with suppress(Exception):
                    await candidate.session.close()

    @router.callback_query(F.data.startswith("catalog:"))
    async def catalog_callbacks(call: CallbackQuery, state: FSMContext):
        if db.current_tenant_id() is not None:
            return await call.answer("Not available here.", show_alert=True)
        key = call.data.split(":")
        action = key[1]
        if action == "home":
            await state.clear()
            await _catalog_page(call.message, call.from_user.id)
        elif action == "features":
            await state.clear()
            await _show_feature_list(call.message, call.from_user.id)
        elif action == "features_language":
            lang = await _language(call.from_user.id)
            async with db.acquire() as c:
                await c.execute("UPDATE master_user_language SET language=$2 WHERE user_id=$1", call.from_user.id, "hi" if lang == "en" else "en")
            await _show_feature_list(call.message, call.from_user.id)
        elif action == "feature":
            await _show_feature_page(call.message, call.from_user.id, key[2])
        elif action == "language":
            slug = key[2]
            lang = await _language(call.from_user.id)
            async with db.acquire() as c:
                await c.execute("UPDATE master_user_language SET language=$2 WHERE user_id=$1", call.from_user.id, "hi" if lang == "en" else "en")
            await _show_feature_page(call.message, call.from_user.id, slug)
        elif action == "create_language":
            lang = await _language(call.from_user.id)
            async with db.acquire() as c:
                await c.execute("UPDATE master_user_language SET language=$2 WHERE user_id=$1", call.from_user.id, "hi" if lang == "en" else "en")
            await _show_create_instructions(call.message, call.from_user.id)
        elif action == "support":
            support = await get_setting("customer_support")
            await call.message.edit_text(support, reply_markup=kb([[btn("Back", "catalog:home")]]))
        elif action == "create":
            limit = await _customer_bot_limit(call.from_user.id, call.from_user.username)
            if limit["used"] >= limit["max_bots"]:
                await call.message.edit_text(
                    f"You have reached your Child Bot limit ({limit['max_bots']}). Contact Help to request an increase.",
                    reply_markup=kb([[btn("Help", "catalog:support")], [btn("Back", "catalog:home")]])
                )
            else:
                await state.clear()
                await state.set_state(MasterFlow.child_token)
                await _show_create_instructions(call.message, call.from_user.id)
        await call.answer()

    @router.callback_query(F.data == "child:support")
    async def child_support(call: CallbackQuery):
        if db.current_tenant_id() is None or db.current_owner_id() != call.from_user.id:
            return await call.answer("Access denied.", show_alert=True)
        async with db.tenant_context(None, None, _master_bot):
            support = await get_setting("customer_support")
        await call.message.edit_text(support, reply_markup=kb([[btn("Back", "owner_back")]]))
        await call.answer()

    return router
