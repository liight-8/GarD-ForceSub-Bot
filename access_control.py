import logging

from aiogram import Bot
from aiogram.types import Update, Message, CallbackQuery
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.base import StorageKey
from aiogram.dispatcher.middlewares.base import BaseMiddleware

import database as db

log = logging.getLogger("gard.access")
FEATURES = ("strict_entry", "link_rotate", "hourly_post", "request_approval")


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
    def __init__(self, main_owner_id: int, bot: Bot, owner_ids=None):
        self.main_owner_id = int(main_owner_id)
        self.owner_ids = {self.main_owner_id}
        if owner_ids:
            self.owner_ids.update(int(value) for value in owner_ids)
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
                if not blocked_route and owner_id is None and user_id in self.owner_ids:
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
                    # In personal single-owner mode, a normal /start (without
                    # a deep-link payload) should still open the audience panel.
                    # Bind the user to the only workspace so their later messages
                    # and callbacks continue to resolve to the same owner.
                    if owner_id is None and parts and parts[0].split("@", 1)[0] == "/start":
                        owner_id = self.main_owner_id
                        await db.set_audience_route(user_id, owner_id)
            elif user_id is not None:
                owner_id = await db.get_audience_route(user_id)
        except Exception:
            log.exception("Could not resolve owner context for Telegram update")
            owner_id = None

        # This bot now has one owner workspace. Even if an old tenant token
        # or admin row is re-enabled accidentally, it cannot route updates here.
        if owner_id not in (None, self.main_owner_id):
            blocked_route = True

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
