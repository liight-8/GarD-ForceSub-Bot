import logging

from aiogram import Router, F, Bot
from aiogram.types import (
    CallbackQuery, Message, InlineKeyboardMarkup, InlineKeyboardButton,
    ChatJoinRequest
)
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.exceptions import TelegramBadRequest

import database as db

log = logging.getLogger("gard.request_approval")


class RequestApprovalFlow(StatesGroup):
    channel_id = State()


def button(label, data):
    return InlineKeyboardButton(text=label, callback_data=data)


def keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def request_approval_panel_keyboard():
    return keyboard([
        [button("New Channel", "ra:add"), button("Remove Channel", "ra:remove")],
        [button("View Channel", "ra:view"), button("Stats", "ra:stats")],
        [button("Outro Message", "ra:outro")],
        [button("Back", "owner_back")],
    ])


def request_approval_router(bot: Bot, owner_id: int, owner_ids=None) -> Router:
    router = Router(name="gard-request-approval")
    authorized_owner_ids = {int(owner_id)}
    if owner_ids:
        authorized_owner_ids.update(int(value) for value in owner_ids)

    def is_owner(user_id):
        if db.current_tenant_id() is None:
            return int(user_id) in authorized_owner_ids
        return int(user_id) == int(db.current_owner_id() or -1) and db.is_feature_published('request_approval')

    async def show_panel(message):
        await message.edit_text(
            "REQUEST APPROVAL\n\n"
            "Automatically approve join requests received through channels configured in this feature.\n\n"
            "SETUP GUIDE\n\n"
            "1. Add GarD as an administrator in the channel.\n"
            "2. Grant the Invite Users permission.\n"
            "3. Select New Channel and send the numeric Channel ID.\n"
            "4. Share the generated Join Request link with users.\n\n"
            "CHANNEL MANAGEMENT\n\n"
            "• View Channel — Review the saved channel and invite link.\n"
            "• Stats — Compare recorded joins with current membership.\n"
            "• Remove Channel — Stop managing this channel here.",
            reply_markup=request_approval_panel_keyboard()
        )

    @router.callback_query(F.data == "ra:add")
    async def add_start(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await state.clear()
        await state.set_state(RequestApprovalFlow.channel_id)
        await call.message.edit_text(
            "NEW CHANNEL\n\n"
            "Send the numeric Channel ID.\n"
            "Example: -1001234567890\n\n"
            "BEFORE YOU CONTINUE\n"
            "• Add GarD as an administrator.\n"
            "• Grant the Invite Users permission.\n\n"
            "GarD will check the channel, create a Join Request link, and automatically approve requests received through that link.",
            reply_markup=keyboard([[button("Back", "ra:back")]])
        )
        await call.answer()

    @router.message(RequestApprovalFlow.channel_id)
    async def add_channel(message: Message, state: FSMContext):
        if not is_owner(message.from_user.id):
            return
        try:
            channel_id = int((message.text or "").strip())
        except ValueError:
            return await message.answer("Invalid Channel ID. Send a numeric ID such as -1001234567890.")
        try:
            chat = await db.current_bot(bot).get_chat(channel_id)
            member = await db.current_bot(bot).get_chat_member(channel_id, db.current_bot(bot).id)
        except Exception as exc:
            log.info("Request Approval channel validation failed for %s: %s", channel_id, exc)
            return await message.answer("I cannot access this channel. Check the ID and make the bot an administrator.")
        if member.status not in ("administrator", "creator"):
            return await message.answer("The bot must be an administrator in this channel.")
        if member.status == "administrator" and not member.can_invite_users:
            return await message.answer("Please grant the bot Invite Users permission, then try again.")
        if any(ch["channel_id"] == channel_id for ch in await db.get_force_channels()):
            return await message.answer("This channel is already configured as a Strict Entry Backup Channel. Remove that setup first.")
        if any(ch["channel_id"] == channel_id for ch in await db.get_target_channels()):
            return await message.answer("This channel is already configured as a Strict Entry Target Channel. Remove that setup first.")
        if await db.get_request_approval_channel(channel_id):
            return await message.answer("This channel is already configured in Request Approval.")
        try:
            invite = await db.current_bot(bot).create_chat_invite_link(
                chat_id=channel_id, name="Request Approval", creates_join_request=True
            )
            added = await db.add_request_approval_channel(channel_id, chat.title, invite.invite_link)
            if not added:
                from contextlib import suppress
                with suppress(Exception):
                    await db.current_bot(bot).revoke_chat_invite_link(channel_id, invite.invite_link)
                return await message.answer("This channel is already configured.")
        except Exception:
            log.exception("Could not add Request Approval channel %s", channel_id)
            return await message.answer("Could not create a Join Request link or save this channel. Check bot permissions and try again.")
        await state.clear()
        await message.answer(
            f"Channel added successfully.\n\nName: {chat.title}\nID: {channel_id}\n"
            f"Join Request Link: {invite.invite_link}\n\n"
            "Requests arriving through this link will be approved automatically.",
            reply_markup=request_approval_panel_keyboard()
        )

    @router.callback_query(F.data == "ra:back")
    async def back_panel(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await state.clear()
        await db.clear_owner_text_input(call.from_user.id)
        await show_panel(call.message)
        await call.answer()


    @router.callback_query(F.data == "ra:outro")
    async def outro_menu(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await db.clear_owner_text_input(call.from_user.id)
        value = await db.get_request_approval_outro()
        status = "A custom Outro is saved." if value else "No custom Outro saved. The default approval message will be used."
        await call.message.edit_text(
            "REQUEST APPROVAL OUTRO\\n\\n"
            "This message is sent privately after a user's Request Approval join request is accepted.\\n\\n"
            + status,
            reply_markup=keyboard([
                [button("Set Text", "ra:outro:set"), button("View Text", "ra:outro:view")],
                [button("Back", "ra:back")]
            ])
        )
        await call.answer()

    @router.callback_query(F.data == "ra:outro:set")
    async def outro_set(call: CallbackQuery, state: FSMContext):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await state.clear()
        await db.set_owner_text_input(call.from_user.id, "request_approval_outro")
        await call.message.edit_text(
            "REQUEST APPROVAL OUTRO SETUP\\n\\n"
            "Send the message users should receive privately after their Request Approval request is accepted.\\n\\n"
            "A preview with Confirm and Cancel will appear before saving.",
            reply_markup=keyboard([[button("Back", "ra:outro")]])
        )
        await call.answer()

    @router.callback_query(F.data == "ra:outro:view")
    async def outro_view(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        value = await db.get_request_approval_outro()
        await call.message.edit_text(
            value or "No custom Request Approval Outro saved. The default approval message is active.",
            reply_markup=keyboard([[button("Back", "ra:outro")]])
        )
        await call.answer()

    @router.callback_query(F.data == "ra:remove")
    async def remove_menu(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        channels = await db.get_request_approval_channels()
        if not channels:
            return await call.answer("No Request Approval channels configured.", show_alert=True)
        rows = [[button(ch["channel_name"][:45], f"ra:remove:{ch['channel_id']}")] for ch in channels]
        rows.append([button("Back", "ra:back")])
        await call.message.edit_text("REMOVE CHANNEL\n\nSelect a channel to remove:", reply_markup=keyboard(rows))
        await call.answer()

    @router.callback_query(F.data.startswith("ra:remove:"))
    async def remove_one(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            channel_id = int(call.data.rsplit(":", 1)[1])
        except ValueError:
            return await call.answer("Invalid channel.", show_alert=True)
        saved = await db.get_request_approval_channel(channel_id)
        if not saved:
            return await call.answer("Channel is no longer configured.", show_alert=True)
        await call.message.edit_text(
            f"REMOVE CHANNEL?\n\nAre you sure you want to remove {saved['channel_name']}?",
            reply_markup=keyboard([
                [button("Confirm Remove", f"ra:remove_confirm:{channel_id}"),
                 button("Cancel", "ra:remove")]
            ])
        )
        await call.answer()

    @router.callback_query(F.data.startswith("ra:remove_confirm:"))
    async def remove_one_confirm(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            channel_id = int(call.data.rsplit(":", 1)[1])
        except ValueError:
            return await call.answer("Invalid channel.", show_alert=True)
        saved = await db.get_request_approval_channel(channel_id)
        if not saved:
            return await call.answer("Channel is no longer configured.", show_alert=True)
        try:
            await db.current_bot(bot).revoke_chat_invite_link(chat_id=channel_id, invite_link=saved["invite_link"])
        except TelegramBadRequest as exc:
            error = str(exc).lower()
            if not any(term in error for term in (
                "invite_hash_invalid", "invite_hash_expired", "invite link is invalid",
                "invite link has expired", "already revoked"
            )):
                log.warning("Could not revoke Request Approval invite for %s: %s", channel_id, exc)
                return await call.answer("Invite link could not be revoked. Channel was NOT removed; check bot permissions and retry.", show_alert=True)
        except Exception:
            log.exception("Invite revoke failed for %s", channel_id)
            return await call.answer("Invite link could not be revoked. Channel was NOT removed; retry after fixing permissions.", show_alert=True)
        await db.remove_request_approval_channel(channel_id)
        await call.answer("Channel removed.")
        channels = await db.get_request_approval_channels()
        rows = [[button(ch["channel_name"][:45], f"ra:remove:{ch['channel_id']}")] for ch in channels]
        rows.append([button("Back", "ra:back")])
        await call.message.edit_text(
            "REMOVE CHANNEL\n\nChannel removed." + ("\nSelect another channel:" if channels else "\nNo channels remain."),
            reply_markup=keyboard(rows)
        )

    @router.callback_query(F.data == "ra:view")
    async def view_channels(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        channels = await db.get_request_approval_channels()
        text = "VIEW CHANNELS\n\n"
        if not channels:
            text += "No Request Approval channels configured."
        else:
            for index, ch in enumerate(channels, 1):
                text += f"{index}. {ch['channel_name']}\nID: {ch['channel_id']}\nJoin Request Link: {ch['invite_link']}\n\n"
        await call.message.edit_text(text, reply_markup=keyboard([[button("Back", "ra:back")]]), disable_web_page_preview=True)
        await call.answer()

    @router.callback_query(F.data == "ra:stats")
    async def stats_menu(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        channels = await db.get_request_approval_channels()
        if not channels:
            return await call.answer("Add a channel first.", show_alert=True)
        rows = [[button(ch["channel_name"][:45], f"ra:stats:{ch['channel_id']}")] for ch in channels]
        rows.append([button("Back", "ra:back")])
        await call.message.edit_text("CHANNEL STATS\n\nSelect a channel:", reply_markup=keyboard(rows))
        await call.answer()

    @router.callback_query(F.data.startswith("ra:stats:"))
    async def stats_channel(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            channel_id = int(call.data.rsplit(":", 1)[1])
        except ValueError:
            return await call.answer("Invalid channel.", show_alert=True)
        channel = await db.get_request_approval_channel(channel_id)
        if not channel:
            return await call.answer("Channel is no longer configured.", show_alert=True)
        joined = await db.get_request_approval_joined_count(channel_id)
        try:
            active = await db.current_bot(bot).get_chat_member_count(channel_id)
            active_text = str(active)
        except Exception:
            log.exception("Could not read current member count for %s", channel_id)
            active_text = "Unavailable (check bot access)"
        await call.message.edit_text(
            f"CHANNEL STATS\n\n{channel['channel_name']}\n"
            f"Joined Users: {joined}\nActive Users: {active_text}",
            reply_markup=keyboard([
                [button("Refresh", f"ra:stats:{channel_id}")],
                [button("Back to Stats", "ra:stats"), button("Request Approval", "ra:back")]
            ])
        )
        await call.answer()

    return router


async def process_request_approval_join(bot: Bot, request: ChatJoinRequest) -> bool:
    """Auto-approve only channels configured in Request Approval."""
    channel_id = request.chat.id
    configured = await db.get_request_approval_channel(channel_id)
    if not configured:
        return False
    user = request.from_user
    try:
        await db.current_bot(bot).approve_chat_join_request(chat_id=channel_id, user_id=user.id)
    except TelegramBadRequest as exc:
        # Let the main join-request handler try the Strict Entry flows too.
        log.error("Request Approval auto-approval failed for %s in %s: %s", user.id, channel_id, exc)
        return False
    except Exception:
        log.exception("Request Approval auto-approval failed for %s in %s", user.id, channel_id)
        return False
    await db.record_request_approval_join(channel_id, user.id)
    try:
        custom_outro = (await db.get_request_approval_outro()).strip()
        await db.current_bot(bot).send_message(user.id, custom_outro or "Welcome.....! Request Approved ✅")
    except Exception as exc:
        log.info("Could not DM approval confirmation to user %s: %s", user.id, exc)
    log.info("Request Approval approved user %s in channel %s", user.id, channel_id)
    return True
