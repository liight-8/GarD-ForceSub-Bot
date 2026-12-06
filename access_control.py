import secrets
import logging

from aiogram import Router, F, Bot
from aiogram.filters import Command
from aiogram.types import (
    Update, Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
)
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.base import StorageKey
from aiogram.dispatcher.middlewares.base import BaseMiddleware

import database as db

log = logging.getLogger("gard.access")
FEATURES = ("strict_entry", "link_rotate", "hourly_post", "request_approval")


class AccessFlow(StatesGroup):
    add_user_id = State()


def _button(label, data):
    return InlineKeyboardButton(text=label, callback_data=data)


def _keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _share_url(username, token):
    return f"https://t.me/{username}?start={token}"


class TenantMemoryStorage(MemoryStorage):
    """Keep FSM drafts and pending flows separate for every owner workspace."""
    def _tenant_key(self, key):
        owner_id = int(db.current_owner_id() or 0)
        return StorageKey(
            bot_id=key.bot_id,
            chat_id=key.chat_id,
            user_id=key.user_id,
            thread_id=key.thread_id,
            business_connection_id=key.business_connection_id,
            destiny=f"{key.destiny}:owner:{owner_id}",
        )

    async def get_state(self, key):
        return await super().get_state(self._tenant_key(key))

    async def set_state(self, key, state=None):
        return await super().set_state(self._tenant_key(key), state)

    async def get_data(self, key):
        return await super().get_data(self._tenant_key(key))

    async def set_data(self, key, data):
        return await super().set_data(self._tenant_key(key), data)


class TenantMiddleware(BaseMiddleware):
    """Resolve every update to exactly one owner's isolated database schema."""
    def __init__(self, main_owner_id: int, bot: Bot):
        self.main_owner_id = int(main_owner_id)
        self.bot = bot

    async def __call__(self, handler, event, data):
        update = event if isinstance(event, Update) else data.get("event_update")
        user = None
        message = None
        join_request = None
        member_update = None

        if isinstance(update, Update):
            message = update.message
            if message:
                user = message.from_user
            elif update.callback_query:
                user = update.callback_query.from_user
            elif update.chat_join_request:
                join_request = update.chat_join_request
                user = join_request.from_user
            elif update.chat_member:
                member_update = update.chat_member
                user = member_update.new_chat_member.user
            elif update.my_chat_member:
                member_update = update.my_chat_member
                user = member_update.new_chat_member.user

        user_id = int(user.id) if user else None
        owner_id = None
        blocked_route = False

        try:
            # Channel events must resolve from the channel/invite owner first.
            # The Telegram user who triggered the event may be an admin of a different workspace.
            if join_request is not None:
                invite = getattr(join_request, "invite_link", None)
                invite_url = getattr(invite, "invite_link", None) if invite else None
                owner_id = await db.get_owner_for_invite(invite_url)
                if owner_id is None:
                    owner_id = await db.get_owner_for_channel(join_request.chat.id)
            elif member_update is not None:
                owner_id = await db.get_owner_for_channel(member_update.chat.id)
            elif isinstance(update, Update) and update.callback_query is not None:
                callback_message = update.callback_query.message
                callback_chat = getattr(callback_message, "chat", None)
                callback_message_id = getattr(callback_message, "message_id", None)
                if callback_chat is not None and callback_message_id is not None:
                    message_owner = await db.get_owner_for_message(
                        callback_chat.id, callback_message_id, user_id
                    )
                    if message_owner is not None:
                        if await db.is_owner_link_active(message_owner):
                            owner_id = message_owner
                        else:
                            blocked_route = True
                if not blocked_route and owner_id is None and user_id == self.main_owner_id:
                    owner_id = self.main_owner_id
                elif not blocked_route and owner_id is None and user_id is not None and await db.is_admin_access(user_id):
                    owner_id = user_id
                elif not blocked_route and owner_id is None:
                    # An audience callback without a message-owner record must
                    # never fall back to the user's most recently opened workspace.
                    blocked_route = True
            elif user_id == self.main_owner_id:
                owner_id = self.main_owner_id
            elif user_id is not None and await db.is_admin_access(user_id):
                owner_id = user_id
            elif message is not None:
                text = (message.text or "").strip()
                parts = text.split(maxsplit=1)
                if parts and parts[0].split("@", 1)[0] == "/start" and len(parts) > 1:
                    owner_id = await db.get_owner_for_share_token(parts[1].strip())
                    if owner_id is not None and user_id is not None:
                        await db.set_audience_route(user_id, owner_id)
                    elif owner_id is None:
                        blocked_route = True
                if not blocked_route and owner_id is None and user_id is not None:
                    owner_id = await db.get_audience_route(user_id)
            elif user_id is not None:
                owner_id = await db.get_audience_route(user_id)
        except Exception:
            log.exception("Could not resolve owner context for Telegram update")
            owner_id = None

        if blocked_route:
            callback = getattr(update, "callback_query", None)
            if callback:
                await callback.answer("This workspace access is disabled.", show_alert=True)
            elif message is not None:
                await message.answer(
                    "This audience link is invalid or disabled. Please ask the channel owner for a fresh link."
                )
            return None

        tenant_id = None if owner_id in (None, self.main_owner_id) else int(owner_id)
        features_token = db.set_published_features(FEATURES if tenant_id is not None else ())
        try:
            async with db.tenant_context(tenant_id, owner_id, self.bot):
                data["gard_owner_id"] = owner_id
                data["gard_tenant_id"] = tenant_id
                return await handler(event, data)
        finally:
            db.reset_published_features(features_token)


def access_router(bot: Bot, main_owner_id: int) -> Router:
    router = Router(name="gard-owner-access")

    async def _is_main_owner(user_id):
        return int(user_id) == int(main_owner_id) and db.current_tenant_id() is None

    async def _bot_username():
        me = await bot.get_me()
        return me.username

    async def _show_home(message):
        users = await db.get_admin_access_users()
        active_count = sum(1 for item in users if item["active"])
        rows = []
        for item in users:
            status = "Active" if item["active"] else "Revoked"
            label = f"{item['first_name'] or 'User'} · {item['user_id']} · {status}"
            rows.append([_button(label[:60], f"newuser:view:{item['user_id']}")])
        rows.extend([
            [_button("Add New User", "newuser:add")],
            [_button("Remove User", "newuser:remove")],
            [_button("Back", "owner_back")],
        ])
        text = (
            "NEW USER ACCESS\n\n"
            f"Authorized users: {active_count}\n\n"
            "Each user has a separate database, channel setup, instructions, posts and audience. "
            "They cannot view or change another user's data."
        )
        await message.edit_text(text, reply_markup=_keyboard(rows))

    @router.callback_query(F.data == "newuser:home")
    async def new_user_home(call: CallbackQuery, state: FSMContext):
        if not await _is_main_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await state.clear()
        await _show_home(call.message)
        await call.answer()

    @router.callback_query(F.data == "newuser:add")
    async def add_start(call: CallbackQuery, state: FSMContext):
        if not await _is_main_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await state.clear()
        await state.set_state(AccessFlow.add_user_id)
        await call.message.edit_text(
            "ADD NEW USER\n\nSend the user's numeric Telegram ID.\n"
            "Only this ID will receive owner access to their own isolated workspace.",
            reply_markup=_keyboard([[_button("Back", "newuser:home")]])
        )
        await call.answer()

    @router.message(AccessFlow.add_user_id)
    async def add_receive(message: Message, state: FSMContext):
        if not await _is_main_owner(message.from_user.id):
            return
        raw = (message.text or "").strip()
        if not raw.isdigit():
            return await message.answer("Send a numeric Telegram User ID only.")
        user_id = int(raw)
        if user_id <= 0 or user_id == int(main_owner_id):
            return await message.answer("That ID cannot be added as a New User.")
        if await db.is_admin_access(user_id):
            token = await db.get_owner_share_token(user_id)
            me = await bot.get_me()
            link = _share_url(me.username, token) if token else "Unavailable"
            await state.clear()
            return await message.answer(
                f"User {user_id} already has active access.\n\nPersonal audience link:\n{link}",
                reply_markup=_keyboard([[_button("Back to New Users", "newuser:home")]]),
                disable_web_page_preview=True
            )
        try:
            await db.ensure_tenant_schema(user_id, user_id, bot)
            token = secrets.token_urlsafe(12)
            await db.add_admin_access(user_id, None, None, token)
            await db.rebuild_owner_routes(user_id, user_id)
            saved_token = await db.get_owner_share_token(user_id)
            me = await bot.get_me()
            link = _share_url(me.username, saved_token)
        except Exception:
            log.exception("Could not add New User %s", user_id)
            try:
                await db.deactivate_admin_access(user_id)
            except Exception:
                pass
            return await message.answer(
                "Could not safely create this user's workspace. No access was granted. "
                "Please try again after checking the server logs."
            )
        await state.clear()
        try:
            await bot.send_message(
                user_id,
                "Your GarD owner access is ready. Press /start to open your private panel. "
                "Use /link any time to retrieve your audience sharing link."
            )
        except Exception:
            pass
        await message.answer(
            "USER ACCESS ADDED\n\n"
            f"Telegram ID: {user_id}\n"
            f"Personal audience link:\n{link}\n\n"
            "Share this link with this user's audience. Their audience and settings will stay separate.",
            reply_markup=_keyboard([[_button("Back to New Users", "newuser:home")]]),
            disable_web_page_preview=True
        )

    @router.callback_query(F.data == "newuser:remove")
    async def remove_list(call: CallbackQuery):
        if not await _is_main_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        users = [item for item in await db.get_admin_access_users() if item["active"]]
        rows = [[_button(f"{item['user_id']}", f"newuser:remove_confirm:{item['user_id']}")] for item in users]
        rows.append([_button("Back", "newuser:home")])
        await call.message.edit_text(
            "REMOVE USER ACCESS\n\nSelect the user whose access should be revoked. Their saved data will be retained.",
            reply_markup=_keyboard(rows)
        )
        await call.answer()

    @router.callback_query(F.data.startswith("newuser:remove_confirm:"))
    async def remove_confirm(call: CallbackQuery):
        if not await _is_main_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            user_id = int(call.data.rsplit(":", 1)[1])
        except ValueError:
            return await call.answer("Invalid user ID.", show_alert=True)
        users = await db.get_admin_access_users()
        selected = next((item for item in users if item["user_id"] == user_id and item["active"]), None)
        if not selected:
            return await call.answer("User is not active.", show_alert=True)
        await call.message.edit_text(
            f"REVOKE ACCESS?\n\nUser ID: {user_id}\n\n"
            "This will disable their owner panel and sharing link. Their stored data will not be deleted.",
            reply_markup=_keyboard([
                [_button("Confirm Revoke", f"newuser:remove_yes:{user_id}"), _button("Cancel", "newuser:remove")]
            ])
        )
        await call.answer()

    @router.callback_query(F.data.startswith("newuser:remove_yes:"))
    async def remove_yes(call: CallbackQuery):
        if not await _is_main_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            user_id = int(call.data.rsplit(":", 1)[1])
        except ValueError:
            return await call.answer("Invalid user ID.", show_alert=True)
        changed = await db.deactivate_admin_access(user_id)
        await call.answer("Access revoked." if changed else "User was not active.", show_alert=True)
        await _show_home(call.message)

    @router.callback_query(F.data.startswith("newuser:view:"))
    async def view_user(call: CallbackQuery):
        if not await _is_main_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            user_id = int(call.data.rsplit(":", 1)[1])
        except ValueError:
            return await call.answer("Invalid user ID.", show_alert=True)
        users = await db.get_admin_access_users()
        selected = next((item for item in users if item["user_id"] == user_id), None)
        if not selected:
            return await call.answer("User not found.", show_alert=True)
        token = await db.get_owner_share_token(user_id)
        me = await bot.get_me()
        link = _share_url(me.username, token) if token else "Disabled"
        await call.message.edit_text(
            "NEW USER PROFILE\n\n"
            f"Telegram ID: {user_id}\n"
            f"Status: {'Active' if selected['active'] else 'Access revoked'}\n"
            f"Audience link: {link}\n\n"
            "All settings and audience records are stored in this user's isolated workspace.",
            reply_markup=_keyboard([
                [_button("View Workspace Data", f"newuser:workspace:{user_id}")],
                [_button("Back", "newuser:home")]
            ]),
            disable_web_page_preview=True
        )
        await call.answer()

    @router.callback_query(F.data.startswith("newuser:workspace:"))
    async def view_workspace(call: CallbackQuery):
        if not await _is_main_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            user_id = int(call.data.rsplit(":", 1)[1])
        except ValueError:
            return await call.answer("Invalid user ID.", show_alert=True)
        snapshot = await db.get_owner_workspace_snapshot(user_id)
        if not snapshot:
            return await call.answer("Workspace not found.", show_alert=True)

        def channel_lines(items):
            if not items:
                return "None"
            return "\\n".join(
                f"• {item.get('channel_name') or 'Channel'} — {item['channel_id']}"
                for item in items
            )

        settings_text = snapshot["settings"]
        instruction = settings_text.get("instructions") or settings_text.get("user_instructions") or "Not set"
        ending = settings_text.get("ending_text") or "Not set"
        text = (
            f"WORKSPACE DATA — USER {user_id}\\n\\n"
            f"Audience records: {snapshot['audience_count']}\\n"
            f"Pending/recorded Force Sub requests: {snapshot['request_count']}\\n"
            f"Hourly posts: {snapshot['hourly_post_count']}\\n"
            f"Link Rotate posts: {snapshot['link_post_count']}\\n\\n"
            f"Main Channel ID: {settings_text.get('main_channel_id') or 'Not set'}\\n\\n"
            f"FORCE SUB CHANNELS\\n{channel_lines(snapshot['force_channels'])}\\n\\n"
            f"REQUEST APPROVAL CHANNELS\\n{channel_lines(snapshot['request_channels'])}\\n\\n"
            f"LINK ROTATE CHANNELS\\n{channel_lines(snapshot['link_channels'])}\\n\\n"
            f"HOURLY POST CHANNELS\\n{channel_lines(snapshot['hourly_channels'])}\\n\\n"
            f"INSTRUCTIONS\\n{str(instruction)[:700]}\\n\\n"
            f"ENDING TEXT\\n{str(ending)[:500]}"
        )
        await call.message.edit_text(
            text,
            reply_markup=_keyboard([[_button("Back to User Profile", f"newuser:view:{user_id}")]])
        )
        await call.answer()

    @router.message(Command("link"))
    async def my_share_link(message: Message):
        user_id = int(message.from_user.id)
        if user_id == int(main_owner_id):
            owner_id = int(main_owner_id)
        elif await db.is_admin_access(user_id):
            owner_id = user_id
        else:
            return
        token = await db.get_owner_share_token(owner_id)
        if not token:
            return await message.answer("Your audience link is currently disabled.")
        me = await bot.get_me()
        await message.answer(
            f"Your personal GarD audience link:\n{_share_url(me.username, token)}",
            disable_web_page_preview=True
        )

    return router
