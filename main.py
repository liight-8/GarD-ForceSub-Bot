
import asyncio
import logging
import os
import secrets

from contextlib import suppress
from dotenv import load_dotenv
from aiohttp import web

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart, Filter
from aiogram.types import (
    Message, CallbackQuery, ChatJoinRequest,
    InlineKeyboardMarkup, InlineKeyboardButton, ErrorEvent
)
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.exceptions import TelegramForbiddenError, TelegramBadRequest, TelegramRetryAfter

import database as db
from access_control import TenantMiddleware, TenantMemoryStorage

from management_features import feature_router, scheduled_broadcast_worker, persistent_broadcast_worker
from owner_config import SECOND_PERSONAL_OWNER_ID, parse_owner_ids
from request_approval import request_approval_router, process_request_approval_join, request_approval_panel_keyboard
from hourly_post import hourly_post_router, hourly_post_worker
from link_rotate import (
    link_rotate_router,
    link_rotate_worker,
    link_rotate_home_keyboard,
    init_link_rotate_tables,
)

from keyboards import (
    owner_main_keyboard,
    back_keyboard,
    force_sub_keyboard,
    main_channel_keyboard,
    broadcast_keyboard,
    instructions_keyboard,
    intro_options_keyboard,
    channel_instructions_keyboard,
    ending_text_keyboard,
    user_decline_keyboard,
    decline_confirm_keyboard,
    strict_entry_keyboard,
    channel_select_keyboard,
    broadcast_confirm_keyboard,
    user_join_keyboard,
    main_join_keyboard,
    stats_keyboard
)

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID_RAW = os.getenv("OWNER_ID", "").strip()

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is missing in Render Environment Variables")

if not OWNER_ID_RAW.isdigit():
    raise RuntimeError("OWNER_ID must be a numeric Telegram user ID")

OWNER_ID = int(OWNER_ID_RAW)
# Equal owners share the same primary workspace and database. OWNER_IDS can
# replace the default second personal owner ID when set in the environment.
try:
    OWNER_IDS = parse_owner_ids(
        OWNER_ID,
        os.getenv("OWNER_IDS", ""),
        (SECOND_PERSONAL_OWNER_ID,),
    )
except ValueError as exc:
    raise RuntimeError(f"OWNER_IDS configuration error: {exc}") from exc

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

log = logging.getLogger("gard")

bot = Bot(BOT_TOKEN)
dp = Dispatcher(storage=TenantMemoryStorage())
dp.update.outer_middleware(TenantMiddleware(OWNER_ID, bot, OWNER_IDS))


class HarmlessEditErrorFilter(Filter):
    """Ignore Telegram replies that only say an edit changed nothing."""

    async def __call__(self, event: ErrorEvent) -> bool:
        exception = event.exception
        if not isinstance(exception, TelegramBadRequest):
            return False
        message = str(exception).lower()
        return any(term in message for term in (
            "message is not modified",
            "message to edit not found",
            "message can't be edited",
            "message_id_invalid",
        ))


@dp.errors(HarmlessEditErrorFilter())
async def harmless_edit_error_handler(event: ErrorEvent):
    log.debug("Ignored harmless message edit error: %s", event.exception)


class Flow(StatesGroup):
    channel_id = State()
    target_channel_id = State()
    target_edit_id = State()
    target_add_confirm = State()
    target_edit_confirm = State()
    force_link = State()
    force_confirm = State()
    main_link = State()
    decline_request = State()
    decline_user_id = State()
    ending_text = State()
    ending_confirm = State()
    instructions = State()
    instructions_confirm = State()
    broadcast_content = State()
    broadcast_links = State()
    broadcast_confirm = State()


def is_owner(user_id, feature="strict_entry"):
    # All configured owner IDs are equal owners of the shared workspace.
    return int(user_id) in OWNER_IDS and db.current_tenant_id() is None


async def safe_edit(chat_id, message_id, text, markup=None):
    try:
        await db.current_bot(bot).edit_message_text(
            text=text,
            chat_id=chat_id,
            message_id=message_id,
            reply_markup=markup,
            disable_web_page_preview=True
        )
        return True
    except TelegramBadRequest as e:
        if "message is not modified" in str(e).lower():
            return True
        log.warning("Message edit failed: %s", e)
        return False
    except Exception:
        log.exception("Could not edit message")
        return False

async def remove_main_button_after_five_minutes(user_id, chat_id, message_id, main_channel_id, invite_link):
    """Keep the Main Channel button on the thank-you post for five minutes."""
    await asyncio.sleep(300)
    try:
        await db.current_bot(bot).edit_message_reply_markup(
            chat_id=chat_id,
            message_id=message_id,
            reply_markup=None
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            log.warning("Could not remove temporary Main Channel button for %s: %s", user_id, exc)
    except Exception:
        log.exception("Could not remove temporary Main Channel button for %s", user_id)

    # Revoke the temporary request link only if the user is still in the Main
    # Channel. If they left during the five-minute window, keep it available
    # for the refreshed verification page.
    try:
        member = await db.current_bot(bot).get_chat_member(main_channel_id, user_id)
        if member_is_present(member):
            if invite_link:
                with suppress(Exception):
                    await db.current_bot(bot).revoke_chat_invite_link(
                        chat_id=main_channel_id,
                        invite_link=invite_link
                    )
            await db.delete_user_main_invite(user_id)
    except Exception:
        log.exception("Could not finalize temporary Main Channel invite for %s", user_id)


async def user_meets_force_conditions(user_id):
    channels = await db.get_force_channels()
    if not channels:
        return True
    saved = set(await db.get_user_requests(user_id))
    for channel in channels:
        channel_id = channel["channel_id"]
        if channel_id in saved:
            continue
        try:
            member = await db.current_bot(bot).get_chat_member(channel_id, user_id)
            if member_is_present(member):
                continue
        except Exception as exc:
            log.warning("Could not verify force condition for %s in %s: %s", user_id, channel_id, exc)
        return False
    return True


async def approve_pending_main_request(user_id):
    pending = await db.get_main_request(user_id)
    main_channel_id = await db.get_main_channel_id()
    if not pending or not main_channel_id:
        return False
    if pending["channel_id"] != main_channel_id:
        return False
    if not await user_meets_force_conditions(user_id):
        return False
    try:
        await db.current_bot(bot).approve_chat_join_request(chat_id=main_channel_id, user_id=user_id)
        await db.delete_main_request(user_id)
        log.info("Main Channel request approved for user %s", user_id)
        return True
    except TelegramBadRequest as exc:
        # Keep the request record: Telegram may still have it pending, or an owner
        # may have changed it manually. Do not auto-decline in either case.
        log.warning("Could not approve Main Channel request for %s: %s", user_id, exc)
        return False
    except Exception:
        log.exception("Main Channel approval failed for %s", user_id)
        return False


def member_is_present(member):
    if member.status in ("member", "administrator", "creator"):
        return True
    return member.status == "restricted" and bool(getattr(member, "is_member", False))


async def render_user_post(user_id):
    """Render one consistent Strict Entry state for Backup + up to four Targets."""
    if db.current_tenant_id() is not None and not db.is_feature_published("strict_entry"):
        return
    target_message = await db.get_user_message(user_id)
    if not target_message:
        return

    backup_channels = await db.get_force_channels()
    target_channels = await db.get_target_channels()
    received_requests = set(await db.get_user_requests(user_id))
    intro = (await db.get_instructions()).strip()
    channel_instructions = (await db.get_channel_instructions()).strip()
    outro = await db.get_ending_text()

    # Without any Target Channel there is no verification journey to complete.
    # Show only the configured Intro; do not display a missing-channel warning,
    # Backup checklist, or an Outro that would imply successful verification.
    if not target_channels:
        await safe_edit(target_message[0], target_message[1], intro or " ", None)
        return

    backup_pending = []
    backup_lines = []
    for channel in backup_channels:
        channel_id = channel["channel_id"]
        done = channel_id in received_requests
        if not done:
            try:
                member = await db.current_bot(bot).get_chat_member(channel_id, user_id)
                done = member_is_present(member)
            except Exception as exc:
                log.warning("Backup membership check failed for user %s in %s: %s", user_id, channel_id, exc)
        if done:
            backup_lines.append(f"BACKUP {channel['position']} | Done")
        else:
            backup_lines.append(f"BACKUP {channel['position']} | Pending...")
            backup_pending.append(channel)

    # The Outro is shown only after the user is a member of every configured
    # Target Channel. With no targets configured, never falsely show success.
    target_pending = []
    target_lines = []
    for channel in target_channels:
        try:
            member = await db.current_bot(bot).get_chat_member(channel["channel_id"], user_id)
            done = member_is_present(member)
        except Exception as exc:
            log.warning("Target membership check failed for user %s in %s: %s", user_id, channel["channel_id"], exc)
            done = False
        if done:
            target_lines.append(f"CHANNEL {channel['position']} | Done")
        else:
            target_lines.append(f"CHANNEL {channel['position']} | Pending...")
            target_pending.append(channel)

    if target_channels and not target_pending and not backup_pending:
        await safe_edit(target_message[0], target_message[1], outro, None)
        return

    parts = []
    if backup_pending:
        parts.append(channel_instructions or (
            "HOW TO COMPLETE\n"
            "1. Join or submit a Join Request for every Backup Channel below.\n"
            "2. Wait until each requirement shows Done.\n"
            "3. Target Channel buttons will appear after Backup requirements are complete."
        ))
        parts.extend(backup_lines)
        backup_completed_ids = {
            item["channel_id"] for item in backup_channels
            if item["channel_id"] not in {pending["channel_id"] for pending in backup_pending}
        }
        markup = user_join_keyboard(backup_channels, backup_completed_ids)
    else:
        # Instructions are fully owner-controlled; do not show a generic
        # HOW TO COMPLETE block when the owner has not configured one.
        parts.append(channel_instructions or (
            "JOIN CHANNELS\n"
            "Use the buttons below to join or submit a Join Request for every channel.\n"
            "Your status updates automatically after Telegram confirms your membership."
        ))
        parts.extend(target_lines)
        ready_targets = []
        for channel in target_pending:
            invite = await db.get_user_target_invite(user_id, channel["channel_id"])
            if not invite:
                try:
                    created = await db.current_bot(bot).create_chat_invite_link(
                        chat_id=channel["channel_id"],
                        creates_join_request=True,
                        name=f"PV-{user_id}-{channel['position']}"
                    )
                    invite = created.invite_link
                    await db.save_user_target_invite(user_id, channel["channel_id"], invite)
                except Exception:
                    log.exception(
                        "Could not create Target invite for user %s channel %s",
                        user_id, channel["channel_id"]
                    )
            if invite:
                ready_targets.append({**channel, "invite_link": invite})
        completed_ids = {
            item["channel_id"] for item in target_channels
            if item["channel_id"] not in {pending["channel_id"] for pending in target_pending}
        }
        # Keep invite-generation details internal; audience users only see
        # the channel status and buttons for successfully generated links.
        markup = user_join_keyboard(ready_targets, set(), None)
        # Keep target labels and positions stable while only showing pending targets.
        if not ready_targets:
            markup = None

    await safe_edit(target_message[0], target_message[1], "\n\n".join(parts), markup)


@dp.message(CommandStart())
async def start_handler(message: Message, state: FSMContext):
    await state.clear()
    user = message.from_user

    # Always show a fresh Owner Panel in the current chat.
    # The audience URL is available separately through /audience.
    if message.chat.type != "private":
        return

    if user.id in OWNER_IDS:
        markup = owner_main_keyboard()
        greeting = "Hello there,\nNobody is coming to save your condition.✨"
        await message.answer(greeting, reply_markup=markup)
        return

    # Personal single-owner mode: normal /start opens the audience experience
    # even if the user has not received a deep link yet.
    if db.current_owner_id() is None:
        try:
            await db.set_audience_route(user.id, OWNER_ID)
        except Exception:
            log.exception("Could not register audience route for user %s", user.id)
            await message.answer("GarD is temporarily unavailable. Please try again shortly.")
            return
        async with db.tenant_context(None, OWNER_ID, bot):
            await start_handler(message, state)
        return

    await db.save_user(user.id, user.username, user.first_name, started=True)

    if db.current_tenant_id() is not None and not db.is_feature_published("strict_entry"):
        await message.answer("Welcome! You are now registered with this bot.")
        return

    post = await message.answer("Loading...")
    await db.save_user_message(user.id, post.chat.id, post.message_id)
    await render_user_post(user.id)


@dp.message(Command("audience"))
async def audience_link_handler(message: Message):
    if not is_owner(message.from_user.id):
        return await message.answer("Access denied.")

    token = await db.get_owner_share_token(OWNER_ID)
    if not token:
        return await message.answer("The audience link is not available yet. Please contact the bot administrator.")

    me = await bot.get_me()
    await message.answer(
        f"Your audience link:\nhttps://t.me/{me.username}?start={token}\n\n"
        "Share this link with your audience. Their records will be stored in your personal GarD workspace.",
        disable_web_page_preview=True
    )


@dp.callback_query(F.data == "force_done")
async def force_done_callback(callback: CallbackQuery):
    await callback.answer("Already completed.")


@dp.chat_join_request()
async def approve_pending_target_requests(user_id):
    """Approve this user's Target requests only after all Backup requirements pass."""
    if not await user_meets_force_conditions(user_id):
        return
    for pending in await db.get_target_requests(user_id):
        channel_id = int(pending["channel_id"])
        try:
            await db.current_bot(bot).approve_chat_join_request(
                chat_id=channel_id, user_id=int(user_id)
            )
            await db.delete_target_request(user_id, channel_id)
        except TelegramBadRequest as exc:
            log.warning(
                "Target request approval is still pending for user %s channel %s: %s",
                user_id, channel_id, exc
            )
        except Exception:
            log.exception(
                "Target request approval failed for user %s channel %s",
                user_id, channel_id
            )


@dp.chat_join_request()
async def join_request_handler(request: ChatJoinRequest):
    if db.current_owner_id() is None:
        return
    user = request.from_user
    channel_id = request.chat.id
    await db.save_user(user.id, user.username, user.first_name)

    if db.current_tenant_id() is None or db.is_feature_published("strict_entry"):
        backup_channels = await db.get_force_channels()
        if any(ch["channel_id"] == channel_id for ch in backup_channels):
            await db.save_user_request(user.id, channel_id)
            await render_user_post(user.id)
            await approve_pending_target_requests(user.id)
            return

        target_channels = await db.get_target_channels()
        if any(ch["channel_id"] == channel_id for ch in target_channels):
            invite_link = request.invite_link.invite_link if request.invite_link else None
            await db.save_target_request(user.id, channel_id, invite_link)
            if await user_meets_force_conditions(user.id):
                await approve_pending_target_requests(user.id)
            await render_user_post(user.id)
            return

    # Strict Entry channel routes take precedence. This prevents Request Approval
    # from approving a channel that is also a Backup or Target requirement.
    if db.current_tenant_id() is None or db.is_feature_published("request_approval"):
        if await process_request_approval_join(db.current_bot(bot), request):
            return


# OWNER MAIN MENU

@dp.callback_query(F.data.startswith("owner_"))
async def owner_menu(callback: CallbackQuery, state: FSMContext):
    key = callback.data
    feature_map = {
        "owner_back": None,
        "owner_strict": "strict_entry",
        "owner_force": "strict_entry",
        "owner_main_channel": "strict_entry",
        "owner_decline": "strict_entry",
        "owner_ending_text": "strict_entry",
        "owner_instructions": "strict_entry",
        "owner_no_channel_intro": "strict_entry",
        "owner_channel_instructions": "strict_entry",
        "owner_link_rotate": "link_rotate",
        "owner_join_request": "request_approval",
        "owner_stats": "statistics",
        "owner_broadcast": "main_owner_only",
    }
    if not is_owner(callback.from_user.id, feature_map.get(key, "strict_entry")):
        await callback.answer("Access denied.", show_alert=True)
        return


    await state.clear()
    await db.clear_owner_text_input(callback.from_user.id)

    if key == "owner_back":
        text = "Hello there,\nNobody is coming to save your condition.✨"
        markup = owner_main_keyboard()

    elif key == "owner_strict":
        text = (
            "STRICT ENTRY\n\n"
            "Manage the complete user-verification journey.\n\n"
            "FEATURES\n\n"
            "• BACKUP CHANNEL — Optional; add up to 4 channels.\n"
            "• TARGET CHANNEL — Add up to 4 channels; Target-only mode is supported.\n"
            "• INTRO / OUTRO — Customize verification and welcome messages.\n"
            "• USER DECLINE — Manually decline a pending request when required."
        )
        markup = strict_entry_keyboard()

    elif key == "owner_force":
        text = (
            "BACKUP CHANNEL\n\n"
            "Optional. Users must complete every configured Backup Channel requirement before Target Channels are unlocked.\n\n"
            "SETUP GUIDE\n\n"
            "1. Add GarD as an administrator in each channel.\n"
            "2. Grant permission to create invite links and receive join requests.\n"
            "3. Add up to 4 Backup Channels.\n"
            "4. Select View Channels to review your setup.\n\n"
            "CHANNEL MANAGEMENT\n\n"
            "• Edit Channel — Update a saved channel.\n"
            "• Remove Channel — Delete a channel from this list."
        )
        markup = force_sub_keyboard()

    elif key == "owner_main_channel":
        text = (
            "TARGET CHANNELS\n\n"
            "Add up to 4 public or private Target Channels. Backup Channels are optional, so Target-only setup is supported.\n\n"
            "1. Add GarD as an administrator in each channel.\n"
            "2. Grant Invite Users permission.\n"
            "3. Add a numeric Channel ID (private) or @username (public).\n"
            "4. Users receive a private Join Request link for each Target Channel.\n\n"
            "Target requests are approved only after all configured Backup requirements are complete. The Outro appears after the user joins every Target Channel."
        )
        markup = main_channel_keyboard()

    elif key == "owner_decline":
        text = (
            "USER DECLINE\n\n"
            "Use this feature to manually decline a user's Force Subscribe request.\n\n"
            "How to Decline:\n"
            "1. Search User by Telegram ID.\n"
            "2. Select the user.\n"
            "3. Select the channel.\n"
            "4. Press Decline and confirm.\n\n"
            "The status changes from Done to Pending. The user must submit a new request."
        )
        markup = user_decline_keyboard()

    elif key == "owner_no_channel_intro":
        text = (
            "NO CHANNEL INTRO\n\n"
            "This text is shown when no Target Channel is configured. Users will see only this Intro, without channel buttons or verification status."
        )
        markup = instructions_keyboard()

    elif key == "owner_channel_instructions":
        text = (
            "CHANNEL INSTRUCTIONS\n\n"
            "This text appears above the Backup/Target Channel list and its live status whenever Target Channels are configured."
        )
        markup = channel_instructions_keyboard()

    elif key == "owner_ending_text":
        text = (
            "OUTRO\n\n"
            "This message appears after a user successfully joins the Target Channel. Use it for a welcome note, next steps, or important information."
        )
        markup = ending_text_keyboard()

    elif key == "owner_join_request":
        text = (
            "REQUEST APPROVAL\n\n"
            "Automatically approve join requests for channels managed by this module.\n\n"
            "SETUP GUIDE\n"
            "1. Add GarD as an administrator in the channel.\n"
            "2. Grant Invite Users permission.\n"
            "3. Add the channel using New Channel.\n"
            "4. Share that channel's Join Request invite link with users.\n\n"
            "Use View Channel to inspect a destination, Stats to review recorded joins and current membership, or Remove Channel to stop managing it here."
        )
        markup = request_approval_panel_keyboard()

    elif key == "owner_link_rotate":
        text = (
            "LINK ROTATE\n\n"
            "Automatically refresh invite buttons on published channel posts.\n"
            "CHANNEL: Manage the original rotation channel list. This section is unchanged.\n"
            "UPLOAD POST: Manage a separate destination list, prepare a post, preview it, and confirm before publishing.\n"
            "NOTIFY: Choose ON to notify subscribers or OFF to publish silently.\n"
            "Rotation interval: Every 5 minutes.\n\n"
            "SETUP: Add GarD as an administrator with Post Messages and Invite Users permissions."
        )
        markup = link_rotate_home_keyboard()

    elif key == "owner_broadcast":
        text = (
            "BROADCAST\n\n"
            "Send a message to the audience registered through your shared GarD audience link.\n\n"
            "FEATURES\n\n"
            "• NEW BROADCAST — Send a message now, with optional URL buttons.\n"
            "• SCHEDULED POST — Save a post for a future IST delivery time.\n"
            "• POST HISTORY — Review delivery reports.\n"
            "• BROADCAST STATS — See total deliveries and failures."
        )
        markup = broadcast_keyboard()

    elif key == "owner_instructions":
        text = (
            "INTRO SETTINGS\n\n"
            "Choose which message to edit:\n\n"
            "• NO CHANNEL INTRO — shown when no Target Channel is configured.\n"
            "• CHANNEL INSTRUCTIONS — shown above channel names and live status when Target Channels are configured."
        )
        markup = intro_options_keyboard()

    elif key == "owner_stats":
        text = (
            "STATISTICS\n\n"
            "Review your registered audience and monitor growth.\n\n"
            "FEATURES\n\n"
            "• OVERVIEW — Total, active, blocked and recently registered users.\n"
            "• USER DETAILS — Browse profiles or search by Telegram ID.\n"
            "• GROWTH STATS — Compare daily, weekly and monthly growth.\n"
            "• ACTIVITY — Review active and blocked account totals.\n"
            "• ALL USERS — View every user registered through your audience link."
        )
        markup = stats_keyboard()

    else:
        await callback.answer()
        return

    await callback.message.edit_text(
        text,
        reply_markup=markup
    )

    await callback.answer()


@dp.callback_query(F.data == "decline_start")
async def decline_start(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    await state.clear()
    await state.set_state(Flow.decline_user_id)
    await callback.message.edit_text("Send the user's Telegram ID.", reply_markup=back_keyboard("owner_decline"))
    await callback.answer()


@dp.message(Flow.decline_user_id)
async def decline_get_user(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return
    try:
        user_id = int((message.text or "").strip())
    except ValueError:
        return await message.answer("Please send a valid Telegram User ID.")
    user = await db.get_user(user_id)
    if not user:
        return await message.answer("User not found in registered users.")
    channels = await db.get_force_channels()
    saved_channels = []
    for ch in channels:
        if await db.has_user_request(user_id, ch["channel_id"]):
            saved_channels.append(ch)
    if not saved_channels:
        return await message.answer("No saved Force Subscribe request found for this user.")
    await state.clear()
    await state.update_data(decline_user_id=user_id)
    await message.answer(
        f"User ID: {user_id}\nName: {user.get('first_name') or 'N/A'}\n\nSelect the channel:",
        reply_markup=channel_select_keyboard(saved_channels, "decline_channel_select")
    )


@dp.callback_query(F.data.startswith("decline_channel_select:"))
async def decline_channel_select(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    try:
        channel_id = int(callback.data.split(":", 1)[1])
    except ValueError:
        return await callback.answer("Invalid channel", show_alert=True)
    data = await state.get_data()
    user_id = data.get("decline_user_id")
    if not user_id or not await db.has_user_request(user_id, channel_id):
        return await callback.answer("Saved request not found. Start again.", show_alert=True)
    channel = next((ch for ch in await db.get_force_channels() if ch["channel_id"] == channel_id), None)
    if not channel:
        return await callback.answer("Channel is no longer configured.", show_alert=True)
    await state.update_data(decline_channel_id=channel_id)
    await callback.message.edit_text(
        f"Confirm decline?\n\nUser ID: {user_id}\nChannel: JOIN {channel['position']}",
        reply_markup=decline_confirm_keyboard()
    )
    await callback.answer()


@dp.callback_query(F.data == "decline_cancel")
async def decline_cancel(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    await state.clear()
    await callback.message.edit_text(
        "USER DECLINE\n\nUse this feature to manually decline a user's Force Subscribe request.\n\nHow to Decline:\n1. Search User by Telegram ID.\n2. Select the user.\n3. Select the channel.\n4. Press Decline and confirm.\n\nThe status changes from Done to Pending. The user must submit a new request.",
        reply_markup=user_decline_keyboard()
    )
    await callback.answer("Cancelled")


@dp.callback_query(F.data == "decline_confirm")
async def decline_confirm(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    data = await state.get_data()
    user_id = data.get("decline_user_id")
    channel_id = data.get("decline_channel_id")
    if not user_id or not channel_id or not await db.has_user_request(user_id, channel_id):
        await state.clear()
        return await callback.answer("Request record not found. Start again.", show_alert=True)
    try:
        await db.current_bot(bot).decline_chat_join_request(chat_id=channel_id, user_id=user_id)
    except TelegramBadRequest as exc:
        message = str(exc).lower()
        if not any(term in message for term in ("not found", "not pending", "already declined", "already participant")):
            log.warning("Telegram decline failed for user %s in channel %s: %s", user_id, channel_id, exc)
            return await callback.answer("Telegram could not decline this request. Record unchanged.", show_alert=True)
        # The owner may already have declined it manually in Telegram.
        log.info("Request for %s in %s was already absent; resetting saved status", user_id, channel_id)
    except Exception:
        log.exception("Decline request failed")
        return await callback.answer("Decline failed. Record unchanged.", show_alert=True)

    await db.delete_user_request(user_id, channel_id)
    await render_user_post(user_id)
    await state.clear()
    await callback.message.edit_text(
        f"Request declined.\nUser ID: {user_id}\nStatus reset to Pending.",
        reply_markup=user_decline_keyboard()
    )
    await callback.answer("Done")


# FORCE SUBSCRIBE

@dp.callback_query(F.data == "force_add")
async def force_add(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    if len(await db.get_force_channels()) >= 4:
        return await callback.answer(
            "Maximum 4 channels allowed.",
            show_alert=True
        )

    await state.clear()
    await state.set_state(Flow.channel_id)

    await callback.message.edit_text(
        "BACKUP CHANNEL\n\n"
        "Please add the bot as an administrator to your channel with proper permissions. "
        "You can attach a maximum of 4 channels.\n\n"
        "Send the Channel ID (example: -1001234567890).",
        reply_markup=back_keyboard("owner_force")
    )

    await callback.answer()


@dp.message(Flow.channel_id)
async def get_channel_id(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return

    try:
        channel_id = int((message.text or "").strip())

        chat = await db.current_bot(bot).get_chat(channel_id)

        member = await db.current_bot(bot).get_chat_member(
            channel_id,
            db.current_bot(bot).id
        )

    except Exception:
        return await message.answer(
            "Channel not accessible. Check the ID and add the bot as administrator."
        )

    if member.status not in ("administrator", "creator"):
        return await message.answer(
            "Bot needs administrator status."
        )

    if member.status == "administrator" and not member.can_invite_users:
        return await message.answer(
            "Bot needs Invite Users permission."
        )

    await state.update_data(
        channel_id=channel_id,
        channel_name=chat.title,
        editing=False
    )

    await state.set_state(Flow.force_link)

    await message.answer(
        "Send the private Join Request invite link for this channel.",
        reply_markup=back_keyboard("owner_force")
    )


@dp.callback_query(F.data == "force_edit")
async def force_edit(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    channels = await db.get_force_channels()

    if not channels:
        return await callback.answer(
            "No channels configured.",
            show_alert=True
        )

    await callback.message.edit_text(
        "Select channel to edit:",
        reply_markup=channel_select_keyboard(channels, "edit_select")
    )

    await callback.answer()


@dp.callback_query(F.data.startswith("edit_select:"))
async def edit_select(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    try:
        channel_id = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        return await callback.answer("Invalid channel", show_alert=True)

    channel = next(
        (
            ch for ch in await db.get_force_channels()
            if ch["channel_id"] == channel_id
        ),
        None
    )

    if not channel:
        return await callback.answer("Channel not found", show_alert=True)

    await state.clear()

    await state.update_data(
        channel_id=channel_id,
        channel_name=channel["channel_name"],
        editing=True
    )

    await state.set_state(Flow.force_link)

    await callback.message.edit_text(
        "Send the new private Join Request invite link.",
        reply_markup=back_keyboard("owner_force")
    )

    await callback.answer()


@dp.message(Flow.force_link)
async def get_force_link(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return

    link = (message.text or "").strip()

    if not (
        link.startswith("https://t.me/+")
        or link.startswith("https://t.me/joinchat/")
    ):
        return await message.answer(
            "Send a valid private Telegram invite link."
        )

    data = await state.get_data()
    await state.update_data(force_link_draft=link)
    await state.set_state(Flow.force_confirm)
    action = "Update" if data.get("editing") else "Add"
    await message.answer(
        "BACKUP CHANNEL PREVIEW\n\n"
        f"Action: {action}\nChannel: {data.get('channel_name') or 'Channel'}\n"
        f"ID: {data.get('channel_id')}\n\n"
        "Confirm to save this Backup Channel configuration.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Confirm", callback_data="force_confirm"),
            InlineKeyboardButton(text="Cancel", callback_data="force_cancel")
        ]])
    )


@dp.callback_query(F.data == "force_confirm")
async def force_confirm(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    if await state.get_state() != Flow.force_confirm.state:
        return await callback.answer("Preview expired. Start again.", show_alert=True)
    data = await state.get_data()
    link = (data.get("force_link_draft") or "").strip()
    if not link:
        await state.clear()
        return await callback.answer("Invite link missing. Start again.", show_alert=True)
    if data.get("editing"):
        success = await db.update_force_channel(data["channel_id"], data["channel_name"], link)
        result = "Channel updated successfully." if success else "Channel could not be updated. Check that it is still configured."
    else:
        success, result = await db.add_force_channel(data["channel_id"], data["channel_name"], link)
        if success:
            result = "Channel added successfully."
    await state.clear()
    if success:
        for user_id in await db.get_all_user_post_ids():
            try:
                await render_user_post(user_id)
            except Exception:
                log.exception("Could not refresh Strict Entry post after Backup Channel change for user %s", user_id)
    await callback.message.edit_text(result, reply_markup=force_sub_keyboard())
    await callback.answer("Saved." if success else "Not saved.", show_alert=not success)


@dp.callback_query(F.data == "force_cancel")
async def force_cancel(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    await state.clear()
    await callback.message.edit_text("Backup Channel changes cancelled.", reply_markup=force_sub_keyboard())
    await callback.answer("Cancelled.")


@dp.callback_query(F.data == "force_view")
async def force_view(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    channels = await db.get_force_channels()

    text = (
        "CONFIGURED FORCE CHANNELS\n\n"
        if channels else
        "No Force Subscribe channels configured."
    )

    for channel in channels:
        text += (
            f"JOIN - {channel['position']}: "
            f"{channel['channel_name']} "
            f"({channel['channel_id']})\n"
        )

    await callback.message.edit_text(
        text,
        reply_markup=force_sub_keyboard()
    )

    await callback.answer()


@dp.callback_query(F.data == "force_remove")
async def force_remove_menu(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    channels = await db.get_force_channels()

    if not channels:
        return await callback.answer(
            "No channels configured.",
            show_alert=True
        )

    await callback.message.edit_text(
        "Select channel to remove:",
        reply_markup=channel_select_keyboard(channels, "remove_select")
    )

    await callback.answer()


@dp.callback_query(F.data.startswith("remove_select:"))
async def remove_select(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    try:
        channel_id = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        return await callback.answer("Invalid channel", show_alert=True)

    channels = await db.get_force_channels()
    selected = next((ch for ch in channels if ch["channel_id"] == channel_id), None)
    if not selected:
        return await callback.answer("Channel is no longer configured.", show_alert=True)

    await callback.message.edit_text(
        f"REMOVE CHANNEL?\n\nAre you sure you want to remove {selected['channel_name']}?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Confirm Remove", callback_data=f"remove_confirm:{channel_id}"),
             InlineKeyboardButton(text="Cancel", callback_data="force_remove")]
        ])
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("remove_confirm:"))
async def remove_confirm(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    try:
        channel_id = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        return await callback.answer("Invalid channel", show_alert=True)

    affected_users = await db.get_users_with_request(channel_id)
    await db.remove_force_channel(channel_id)
    # The saved request rows are gone now, so refresh each affected user while
    # we still know who had completed this removed Backup Channel.
    for user_id in await db.get_all_user_post_ids():
        try:
            await render_user_post(user_id)
        except Exception:
            log.exception("Could not refresh Strict Entry post after Backup Channel removal for user %s", user_id)
    await callback.message.edit_text("Channel removed.", reply_markup=force_sub_keyboard())
    await callback.answer("Channel removed.")


# MAIN CHANNEL

async def revoke_saved_main_invites(strict=True, legacy_only=False):
    """Revoke old links when migrating, or all links when Main Channel changes."""
    saved = await db.get_legacy_main_invites() if legacy_only else await db.get_all_main_invites()
    failures = []
    for item in saved:
        try:
            await db.current_bot(bot).revoke_chat_invite_link(
                chat_id=item["channel_id"],
                invite_link=item["invite_link"]
            )
        except TelegramBadRequest as exc:
            error = str(exc).lower()
            # An already expired/revoked/invalid link is safe to forget.
            if not any(term in error for term in ("invite_hash_invalid", "invite_hash_expired", "invite link is invalid", "invite link has expired", "already revoked")):
                failures.append((item["user_id"], str(exc)))
        except Exception as exc:
            failures.append((item["user_id"], str(exc)))
        else:
            await db.delete_user_main_invite(item["user_id"])
            continue
        if not failures or failures[-1][0] != item["user_id"]:
            await db.delete_user_main_invite(item["user_id"])

    if failures:
        for user_id, error in failures:
            log.error("Could not safely revoke legacy Main Channel link for user %s: %s", user_id, error)
        if strict:
            raise RuntimeError("Could not revoke all old Main Channel invite links. Bot startup stopped to protect Strict Entry.")


@dp.callback_query(F.data == "main_channel_set")
async def main_set(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    await state.clear()
    await callback.message.edit_text(
        "Main Channel setup has moved to Target Channels.\n\n"
        "Use Add Channel, Edit Channel, Remove Channel or View Channels below.",
        reply_markup=main_channel_keyboard()
    )
    await callback.answer("Use Target Channels.")
    

@dp.message(Flow.main_link)
async def main_link(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return
    await state.clear()
    await message.answer(
        "The old Main Channel setup is retired. Open Strict Entry → Target Channel to manage up to 4 Target Channels."
    )


@dp.callback_query(F.data == "main_channel_view")
async def main_view(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    channels = await db.get_target_channels()
    lines = ["TARGET CHANNELS", ""]
    if channels:
        lines.extend(
            f"{item['position']}. {item['channel_name']} — {item['channel_id']}"
            for item in channels
        )
    else:
        lines.append("No Target Channels configured.")
    await callback.message.edit_text("\n".join(lines), reply_markup=main_channel_keyboard())
    await callback.answer()


@dp.callback_query(F.data == "main_channel_remove")
async def main_remove(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    await callback.message.edit_text(
        "Use Remove Channel in Target Channels to remove a destination.",
        reply_markup=main_channel_keyboard()
    )
    await callback.answer("Use Target Channels.")


@dp.callback_query(F.data == "main_channel_remove_cancel")
async def main_remove_cancel(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    await callback.message.edit_text("Target Channels", reply_markup=main_channel_keyboard())
    await callback.answer("Cancelled.")


@dp.callback_query(F.data == "main_channel_remove_yes")
async def main_remove_yes(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    await callback.message.edit_text(
        "The legacy Main Channel control is retired. Use Remove Channel in Target Channels.",
        reply_markup=main_channel_keyboard()
    )
    await callback.answer("No legacy setting was changed.")


@dp.chat_member()
async def chat_member_handler(update):
    if db.current_owner_id() is None:
        return
    if db.current_tenant_id() is not None and not db.is_feature_published("strict_entry"):
        return

    user_id = update.new_chat_member.user.id
    channel_id = update.chat.id
    member = update.new_chat_member
    present = member_is_present(member)

    target_ids = {ch["channel_id"] for ch in await db.get_target_channels()}
    if channel_id in target_ids:
        if present:
            await db.delete_target_request(user_id, channel_id)
            saved_invite = await db.get_user_target_invite(user_id, channel_id)
            if saved_invite:
                revoked = False
                try:
                    await db.current_bot(bot).revoke_chat_invite_link(
                        chat_id=channel_id, invite_link=saved_invite
                    )
                    revoked = True
                except TelegramBadRequest as exc:
                    error = str(exc).lower()
                    if any(term in error for term in (
                        "invite_hash_invalid", "invite_hash_expired", "invite link is invalid",
                        "invite link has expired", "already revoked"
                    )):
                        revoked = True
                    else:
                        log.warning("Target invite revoke failed for user %s: %s", user_id, exc)
                except Exception:
                    log.exception("Could not revoke used Target invite for %s", user_id)
                if revoked:
                    await db.delete_user_target_invite(user_id, channel_id)
                # If revoke fails, keep its record so channel removal can retry it.
        else:
            await db.delete_target_request(user_id, channel_id)
        await render_user_post(user_id)
        return

    backup_ids = {ch["channel_id"] for ch in await db.get_force_channels()}
    if channel_id in backup_ids:
        # A membership update in either direction invalidates the old request
        # marker; render_user_post will re-check actual membership.
        await db.delete_user_request(user_id, channel_id)
        await render_user_post(user_id)
        if present:
            await approve_pending_target_requests(user_id)
        return


# MULTI-TARGET CHANNEL MANAGEMENT

@dp.callback_query(F.data == "target_add")
async def target_add(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    if len(await db.get_target_channels()) >= 4:
        return await callback.answer("Maximum 4 Target Channels allowed.", show_alert=True)
    await state.clear()
    await state.set_state(Flow.target_channel_id)
    await callback.message.edit_text(
        "ADD TARGET CHANNEL\n\n"
        "Send a numeric Channel ID for private channels, or @publicchannel for public channels.\n\n"
        "Add GarD as an administrator and grant Invite Users permission.",
        reply_markup=back_keyboard("owner_main_channel")
    )
    await callback.answer()


@dp.message(Flow.target_channel_id)
async def target_channel_receive(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return
    raw_channel = (message.text or "").strip()
    if raw_channel.startswith("https://t.me/"):
        raw_channel = "@" + raw_channel.rstrip("/").split("/")[-1]
    try:
        channel_id = int(raw_channel)
    except ValueError:
        try:
            chat = await db.current_bot(bot).get_chat(raw_channel)
            channel_id = int(chat.id)
        except Exception:
            return await message.answer(
                "Send a numeric Channel ID for private channels, or @publicchannel for public channels."
            )
    else:
        try:
            chat = await db.current_bot(bot).get_chat(channel_id)
        except Exception:
            return await message.answer("Channel not accessible. Check the ID and add GarD as an administrator.")
    try:
        member = await db.current_bot(bot).get_chat_member(channel_id, db.current_bot(bot).id)
    except Exception as exc:
        log.info("Target channel validation failed for %s: %s", channel_id, exc)
        return await message.answer("Channel not accessible. Check the ID and add GarD as an administrator.")
    if member.status not in ("administrator", "creator"):
        return await message.answer("GarD must be an administrator in this channel.")
    if member.status == "administrator" and not member.can_invite_users:
        return await message.answer("Grant GarD Invite Users permission, then try again.")
    if not await db.is_channel_route_available(channel_id):
        return await message.answer("This channel is already assigned to another workspace.")
    await state.update_data(
        target_add_channel_id=channel_id,
        target_add_channel_name=chat.title or "Target Channel"
    )
    await state.set_state(Flow.target_add_confirm)
    await message.answer(
        "TARGET CHANNEL PREVIEW\n\n"
        f"Channel: {chat.title or 'Target Channel'}\nID: {channel_id}\n\n"
        "A private Join Request link will be generated separately for each user.\n\n"
        "Confirm to add this channel.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Confirm Add", callback_data="target_add_confirm"),
            InlineKeyboardButton(text="Cancel", callback_data="target_add_cancel")
        ]])
    )


@dp.callback_query(F.data == "target_add_confirm")
async def target_add_confirm(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    if await state.get_state() != Flow.target_add_confirm.state:
        return await callback.answer("Channel preview expired. Start again.", show_alert=True)
    data = await state.get_data()
    channel_id = data.get("target_add_channel_id")
    channel_name = data.get("target_add_channel_name") or "Target Channel"
    if not channel_id:
        await state.clear()
        return await callback.answer("Channel details missing. Start again.", show_alert=True)
    ok, result = await db.add_target_channel(int(channel_id), channel_name)
    if not ok:
        await state.clear()
        await callback.message.edit_text(result, reply_markup=main_channel_keyboard())
        return await callback.answer("Not added.", show_alert=True)
    await state.clear()
    for user_id in await db.get_all_user_post_ids():
        try:
            await render_user_post(user_id)
        except Exception:
            log.exception("Could not refresh Strict Entry post after adding Target Channel for user %s", user_id)
    await callback.message.edit_text(
        f"{result}\n\nChannel: {channel_name}\nID: {channel_id}",
        reply_markup=main_channel_keyboard()
    )
    await callback.answer("Channel added.")


@dp.callback_query(F.data == "target_add_cancel")
async def target_add_cancel(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    await state.clear()
    await callback.message.edit_text("Target Channel addition cancelled.", reply_markup=main_channel_keyboard())
    await callback.answer("Cancelled.")


@dp.callback_query(F.data == "target_edit")
async def target_edit(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    channels = await db.get_target_channels()
    if not channels:
        return await callback.answer("No Target Channels configured.", show_alert=True)
    rows = [
        [InlineKeyboardButton(
            text=f"{channel['position']}. {channel['channel_name']}"[:60],
            callback_data=f"target_edit_select:{channel['channel_id']}"
        )]
        for channel in channels
    ]
    rows.append([InlineKeyboardButton(text="Back", callback_data="owner_main_channel")])
    await callback.message.edit_text("EDIT TARGET CHANNEL\n\nSelect a channel to replace:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@dp.callback_query(F.data.startswith("target_edit_select:"))
async def target_edit_select(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    try:
        channel_id = int(callback.data.rsplit(":", 1)[1])
    except ValueError:
        return await callback.answer("Invalid channel.", show_alert=True)
    channel = await db.get_target_channel(channel_id)
    if not channel:
        return await callback.answer("Target Channel no longer exists.", show_alert=True)
    await state.clear()
    await state.update_data(target_old_channel_id=channel_id)
    await state.set_state(Flow.target_edit_id)
    await callback.message.edit_text(
        f"EDIT TARGET CHANNEL\n\nCurrent: {channel['channel_name']}\nID: {channel_id}\n\n"
        "Send a new numeric ID for private channels or @publicchannel for public channels. Send the same channel again to refresh its name.",
        reply_markup=back_keyboard("owner_main_channel")
    )
    await callback.answer()


@dp.message(Flow.target_edit_id)
async def target_edit_receive(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return
    raw_channel = (message.text or "").strip()
    if raw_channel.startswith("https://t.me/"):
        raw_channel = "@" + raw_channel.rstrip("/").split("/")[-1]
    try:
        new_channel_id = int(raw_channel)
    except ValueError:
        try:
            chat = await db.current_bot(bot).get_chat(raw_channel)
            new_channel_id = int(chat.id)
        except Exception:
            return await message.answer(
                "Send a numeric Channel ID for private channels, or @publicchannel for public channels."
            )
    else:
        try:
            chat = await db.current_bot(bot).get_chat(new_channel_id)
        except Exception:
            return await message.answer("Channel not accessible. Check the ID and add GarD as administrator.")
    data = await state.get_data()
    old_channel_id = int(data.get("target_old_channel_id") or 0)
    try:
        member = await db.current_bot(bot).get_chat_member(new_channel_id, db.current_bot(bot).id)
    except Exception:
        return await message.answer("Channel not accessible. Check the ID and add GarD as administrator.")
    if member.status not in ("administrator", "creator"):
        return await message.answer("GarD must be an administrator in this channel.")
    if member.status == "administrator" and not member.can_invite_users:
        return await message.answer("Grant GarD Invite Users permission, then try again.")

    await state.update_data(
        target_edit_new_channel_id=new_channel_id,
        target_edit_new_channel_name=chat.title or "Target Channel"
    )
    await state.set_state(Flow.target_edit_confirm)
    await message.answer(
        "TARGET CHANNEL EDIT PREVIEW\n\n"
        f"Current ID: {old_channel_id}\n"
        f"New channel: {chat.title or 'Target Channel'}\n"
        f"New ID: {new_channel_id}\n\n"
        "Confirm to replace this Target Channel. Existing user links will be retired.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Confirm Update", callback_data="target_edit_confirm"),
            InlineKeyboardButton(text="Cancel", callback_data="target_edit_cancel")
        ]])
    )


@dp.callback_query(F.data == "target_edit_confirm")
async def target_edit_confirm(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    if await state.get_state() != Flow.target_edit_confirm.state:
        return await callback.answer("Edit preview expired. Start again.", show_alert=True)
    data = await state.get_data()
    old_channel_id = int(data.get("target_old_channel_id") or 0)
    new_channel_id = int(data.get("target_edit_new_channel_id") or 0)
    new_channel_name = data.get("target_edit_new_channel_name") or "Target Channel"
    if not old_channel_id or not new_channel_id:
        await state.clear()
        return await callback.answer("Channel details missing. Start again.", show_alert=True)

    old_invites = await db.get_target_invites_for_channel(old_channel_id) if old_channel_id != new_channel_id else []
    ok, result = await db.update_target_channel(old_channel_id, new_channel_id, new_channel_name)
    if not ok:
        await state.clear()
        await callback.message.edit_text(result, reply_markup=main_channel_keyboard())
        return await callback.answer("Not updated.", show_alert=True)

    revoke_failed = False
    for item in old_invites:
        try:
            await db.current_bot(bot).revoke_chat_invite_link(
                chat_id=old_channel_id, invite_link=item["invite_link"]
            )
        except TelegramBadRequest as exc:
            error = str(exc).lower()
            if not any(term in error for term in (
                "invite_hash_invalid", "invite_hash_expired", "invite link is invalid",
                "invite link has expired", "already revoked"
            )):
                revoke_failed = True
                log.warning("Old Target invite could not be revoked after edit: %s", exc)
        except Exception:
            revoke_failed = True
            log.exception("Could not revoke old Target invite after edit")

    await state.clear()
    for user_id in await db.get_all_user_post_ids():
        try:
            await render_user_post(user_id)
        except Exception:
            log.exception("Could not refresh Strict Entry post after Target Channel edit for user %s", user_id)
    result_text = result
    if revoke_failed:
        result_text += "\n\nSome old invite links could not be revoked. They are no longer managed or approved by Strict Entry; revoke them manually if needed."
    await callback.message.edit_text(
        f"{result_text}\n\nChannel: {new_channel_name}\nID: {new_channel_id}",
        reply_markup=main_channel_keyboard()
    )
    await callback.answer("Updated.")


@dp.callback_query(F.data == "target_edit_cancel")
async def target_edit_cancel(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    await state.clear()
    await callback.message.edit_text("Target Channel edit cancelled.", reply_markup=main_channel_keyboard())
    await callback.answer("Cancelled.")


@dp.callback_query(F.data == "target_view")
async def target_view(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    channels = await db.get_target_channels()
    text = "TARGET CHANNELS\n\n"
    if not channels:
        text += "No Target Channels configured."
    else:
        for channel in channels:
            text += f"{channel['position']}. {channel['channel_name']}\nID: {channel['channel_id']}\n\n"
    await callback.message.edit_text(text, reply_markup=main_channel_keyboard())
    await callback.answer()


@dp.callback_query(F.data == "target_remove")
async def target_remove(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    channels = await db.get_target_channels()
    if not channels:
        return await callback.answer("No Target Channels configured.", show_alert=True)
    rows = [
        [InlineKeyboardButton(
            text=f"{channel['position']}. {channel['channel_name']}"[:60],
            callback_data=f"target_remove_select:{channel['channel_id']}"
        )]
        for channel in channels
    ]
    rows.append([InlineKeyboardButton(text="Back", callback_data="owner_main_channel")])
    await callback.message.edit_text("REMOVE TARGET CHANNEL\n\nSelect a channel:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@dp.callback_query(F.data.startswith("target_remove_select:"))
async def target_remove_select(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    try:
        channel_id = int(callback.data.rsplit(":", 1)[1])
    except ValueError:
        return await callback.answer("Invalid channel.", show_alert=True)
    channel = await db.get_target_channel(channel_id)
    if not channel:
        return await callback.answer("Channel no longer exists.", show_alert=True)
    rows = [[
        InlineKeyboardButton(text="Confirm Remove", callback_data=f"target_remove_confirm:{channel_id}"),
        InlineKeyboardButton(text="Cancel", callback_data="target_remove")
    ]]
    await callback.message.edit_text(
        f"REMOVE TARGET CHANNEL?\n\n{channel['channel_name']}\n{channel_id}",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("target_remove_confirm:"))
async def target_remove_confirm(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    try:
        channel_id = int(callback.data.rsplit(":", 1)[1])
    except ValueError:
        return await callback.answer("Invalid channel.", show_alert=True)
    channel = await db.get_target_channel(channel_id)
    if not channel:
        return await callback.answer("Channel no longer exists.", show_alert=True)
    invite_rows = await db.get_target_invites_for_channel(channel_id)
    revoke_failed = False
    for item in invite_rows:
        try:
            await db.current_bot(bot).revoke_chat_invite_link(
                chat_id=channel_id, invite_link=item["invite_link"]
            )
        except TelegramBadRequest as exc:
            error = str(exc).lower()
            if not any(term in error for term in (
                "invite_hash_invalid", "invite_hash_expired", "invite link is invalid",
                "invite link has expired", "already revoked"
            )):
                revoke_failed = True
                log.warning("Target invite revoke failed for channel %s: %s", channel_id, exc)
        except Exception:
            revoke_failed = True
            log.exception("Target invite revoke failed for channel %s", channel_id)
    # Stale per-user invite links must not block channel removal. If Telegram
    # refuses revocation, remove the target from the active workflow anyway:
    # Strict Entry will no longer approve requests for this channel.
    await db.remove_target_channel(channel_id)
    for user_id in await db.get_all_user_post_ids():
        try:
            await render_user_post(user_id)
        except Exception:
            log.exception("Could not refresh Strict Entry post after Target Channel removal for user %s", user_id)
    await callback.message.edit_text(
        "Target Channel removed.\n\n" + (
            "Some old invite links could not be revoked. They are no longer managed or approved by Strict Entry; revoke them manually in the channel if needed."
            if revoke_failed else "All saved user invite links were revoked."
        ),
        reply_markup=main_channel_keyboard()
    )
    await callback.answer("Removed.")


@dp.callback_query(F.data == "ending_edit")
async def ending_edit(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    await state.clear()
    await db.set_owner_text_input(callback.from_user.id, "strict_outro")
    await callback.message.edit_text(
        "OUTRO SETUP\n\n"
        "Send the message users should see after completing every Target Channel requirement.\n\n"
        "A preview with Confirm and Cancel will appear before saving.",
        reply_markup=back_keyboard("owner_ending_text")
    )
    await callback.answer()


@dp.message(Flow.ending_text)
async def ending_save(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return
    if not message.text:
        return await message.answer("Please send text only.")
    await state.update_data(ending_text_draft=message.text)
    await state.set_state(Flow.ending_confirm)
    await message.answer(
        "OUTRO PREVIEW\n\n" + message.text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Confirm", callback_data="ending_confirm"),
            InlineKeyboardButton(text="Cancel", callback_data="ending_cancel")
        ]])
    )


@dp.callback_query(F.data == "ending_confirm")
async def ending_confirm(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    if await state.get_state() != Flow.ending_confirm.state:
        return await callback.answer("Outro preview expired. Set it again.", show_alert=True)
    data = await state.get_data()
    value = (data.get("ending_text_draft") or "").strip()
    if not value:
        return await callback.answer("Outro text is empty. Set it again.", show_alert=True)
    await db.save_ending_text(value)
    await state.clear()
    for audience_user_id in await db.get_all_user_post_ids():
        await render_user_post(audience_user_id)
    await callback.message.edit_text("Outro saved and confirmed.", reply_markup=ending_text_keyboard())
    await callback.answer("Saved.")


@dp.callback_query(F.data == "ending_cancel")
async def ending_cancel(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    await state.clear()
    await callback.message.edit_text("Outro update cancelled.", reply_markup=ending_text_keyboard())
    await callback.answer("Cancelled.")


@dp.callback_query(F.data == "ending_view")
async def ending_view(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    value = await db.get_ending_text()
    await callback.message.edit_text(value, reply_markup=ending_text_keyboard())
    await callback.answer()


# INSTRUCTIONS

@dp.callback_query(F.data == "instructions_edit")
async def instructions_edit(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    await state.clear()
    await db.set_owner_text_input(callback.from_user.id, "instructions")

    await callback.message.edit_text(
        "NO CHANNEL INTRO\n\n"
        "Send the message users should see when no Target Channel is configured.",
        reply_markup=back_keyboard("owner_instructions")
    )

    await callback.answer()


@dp.message(Flow.instructions)
async def instructions_save(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        return

    if not message.text:
        return await message.answer("Please send the Intro as text.")

    await state.update_data(instructions_draft=message.text)
    await state.set_state(Flow.instructions_confirm)
    await message.answer(
        "INTRO PREVIEW\n\n" + message.text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Confirm", callback_data="instructions_confirm"),
            InlineKeyboardButton(text="Cancel", callback_data="instructions_cancel")
        ]])
    )


@dp.callback_query(F.data == "instructions_confirm")
async def instructions_confirm(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    if await state.get_state() != Flow.instructions_confirm.state:
        return await callback.answer("Intro preview expired. Set it again.", show_alert=True)
    data = await state.get_data()
    value = (data.get("instructions_draft") or "").strip()
    if not value:
        return await callback.answer("Intro text is empty. Set it again.", show_alert=True)
    await db.save_instructions(value)
    await state.clear()
    for audience_user_id in await db.get_all_user_post_ids():
        await render_user_post(audience_user_id)
    await callback.message.edit_text("Intro saved and confirmed.", reply_markup=instructions_keyboard())
    await callback.answer("Saved.")


@dp.callback_query(F.data == "instructions_cancel")
async def instructions_cancel(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    await state.clear()
    await callback.message.edit_text("Intro update cancelled.", reply_markup=instructions_keyboard())
    await callback.answer("Cancelled.")


@dp.callback_query(F.data == "instructions_view")
async def instructions_view(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)

    value = await db.get_instructions()

    await callback.message.edit_text(
        value or "No instructions saved yet.",
        reply_markup=instructions_keyboard()
    )

    await callback.answer()



@dp.callback_query(F.data == "channel_instructions_edit")
async def channel_instructions_edit(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    await state.clear()
    await db.set_owner_text_input(callback.from_user.id, "channel_instructions")
    await callback.message.edit_text(
        "CHANNEL INSTRUCTIONS\n\n"
        "Send the instructions users should see above the channel list and live status.",
        reply_markup=back_keyboard("owner_channel_instructions")
    )
    await callback.answer()


@dp.callback_query(F.data == "channel_instructions_view")
async def channel_instructions_view(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    value = await db.get_channel_instructions()
    await callback.message.edit_text(value or "No Channel Instructions saved yet.", reply_markup=channel_instructions_keyboard())
    await callback.answer()


@dp.callback_query(F.data.startswith("text_confirm:"))
async def owner_text_confirm(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    mode = callback.data.split(":", 1)[1]
    value = await db.get_owner_text_draft(callback.from_user.id, mode)
    if value is None or not value.strip():
        return await callback.answer("Preview expired or text is empty. Set it again.", show_alert=True)
    if mode == "instructions":
        await db.save_instructions(value)
        title, markup = "No Channel Intro", instructions_keyboard()
    elif mode == "channel_instructions":
        await db.save_channel_instructions(value)
        title, markup = "Channel Instructions", channel_instructions_keyboard()
    elif mode == "strict_outro":
        await db.save_ending_text(value)
        title, markup = "Strict Entry Outro", ending_text_keyboard()
    elif mode == "request_approval_outro":
        await db.save_request_approval_outro(value)
        title, markup = "Request Approval Outro", request_approval_panel_keyboard()
    else:
        return await callback.answer("Unknown text setting.", show_alert=True)
    await db.clear_owner_text_draft(callback.from_user.id, mode)
    await db.clear_owner_text_input(callback.from_user.id)
    if mode in ("instructions", "channel_instructions", "strict_outro"):
        for audience_user_id in await db.get_all_user_post_ids():
            try:
                await render_user_post(audience_user_id)
            except Exception:
                log.exception("Could not refresh Strict Entry post for user %s", audience_user_id)
    await callback.message.edit_text(f"{title} saved and confirmed.", reply_markup=markup)
    await callback.answer("Saved.")


@dp.callback_query(F.data.startswith("text_cancel:"))
async def owner_text_cancel(callback: CallbackQuery):
    if not is_owner(callback.from_user.id):
        return await callback.answer("Access denied", show_alert=True)
    mode = callback.data.split(":", 1)[1]
    await db.clear_owner_text_draft(callback.from_user.id, mode)
    await db.clear_owner_text_input(callback.from_user.id)
    if mode == "instructions":
        title, markup = "No Channel Intro", instructions_keyboard()
    elif mode == "channel_instructions":
        title, markup = "Channel Instructions", channel_instructions_keyboard()
    elif mode == "strict_outro":
        title, markup = "Strict Entry Outro", ending_text_keyboard()
    else:
        title, markup = "Request Approval", request_approval_panel_keyboard()
    await callback.message.edit_text(f"{title} update cancelled.", reply_markup=markup)
    await callback.answer("Cancelled.")


# BROADCAST

@dp.callback_query(F.data == "broadcast_start")
async def broadcast_start(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id, "main_owner_only"):
        return await callback.answer("Access denied", show_alert=True)
    await state.clear()
    await state.set_state(Flow.broadcast_content)
    await callback.message.edit_text(
        "NEW BROADCAST\n\n"
        "Send the message you want to deliver to your registered audience.\n\n"
        "Supported: text, photo, video, document or audio.",
        reply_markup=back_keyboard("owner_broadcast")
    )
    await callback.answer()


@dp.message(Flow.broadcast_content)
async def broadcast_content_receive(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id, "main_owner_only"):
        return
    if message.content_type not in ("text", "photo", "video", "document", "audio"):
        return await message.answer("Send text, photo, video, document or audio.")
    await state.update_data(broadcast_source_chat=message.chat.id, broadcast_source_message=message.message_id)
    await state.set_state(Flow.broadcast_links)
    await message.answer(
        "OPTIONAL URL BUTTONS\n\n"
        "Send one button per line in this format:\n"
        "Button Name | https://example.com\n\n"
        "Send SKIP if you do not need buttons. Maximum 8 buttons.",
        reply_markup=back_keyboard("owner_broadcast")
    )


@dp.message(Flow.broadcast_links)
async def broadcast_links_receive(message: Message, state: FSMContext):
    if not is_owner(message.from_user.id, "main_owner_only"):
        return
    raw = (message.text or "").strip()
    links = []
    if raw.upper() != "SKIP":
        for line in raw.splitlines():
            if "|" not in line:
                return await message.answer("Use: Button Name | https://example.com")
            label, url = [part.strip() for part in line.split("|", 1)]
            if not label or not url.startswith("https://"):
                return await message.answer("Each button needs a name and HTTPS URL.")
            links.append([label[:60], url])
        if len(links) > 8:
            return await message.answer("Maximum 8 URL buttons.")
    await state.update_data(broadcast_links=links)
    data = await state.get_data()
    markup = None
    if links:
        rows = []
        for index in range(0, len(links), 2):
            rows.append([
                InlineKeyboardButton(text=item[0], url=item[1])
                for item in links[index:index + 2]
            ])
        markup = InlineKeyboardMarkup(inline_keyboard=rows)
    try:
        await bot.copy_message(
            message.chat.id,
            data["broadcast_source_chat"],
            data["broadcast_source_message"],
            reply_markup=markup
        )
    except Exception:
        log.exception("Could not preview broadcast")
        return await message.answer("Could not create the preview. Please start the broadcast again.")
    await state.set_state(Flow.broadcast_confirm)
    await message.answer(
        "BROADCAST PREVIEW\n\n"
        "Confirm to send this message once to each registered audience member.",
        reply_markup=broadcast_confirm_keyboard()
    )


@dp.callback_query(F.data == "broadcast_cancel")
async def broadcast_cancel(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id, "main_owner_only"):
        return await callback.answer("Access denied", show_alert=True)
    await state.clear()
    await callback.message.edit_text("Broadcast cancelled.", reply_markup=owner_main_keyboard())
    await callback.answer("Cancelled.")


@dp.callback_query(F.data == "broadcast_confirm")
async def broadcast_confirm(callback: CallbackQuery, state: FSMContext):
    if not is_owner(callback.from_user.id, "main_owner_only"):
        return await callback.answer("Access denied", show_alert=True)
    if await state.get_state() != Flow.broadcast_confirm.state:
        return await callback.answer("Broadcast preview expired. Start again.", show_alert=True)
    data = await state.get_data()
    try:
        job = await db.create_broadcast_job(
            data["broadcast_source_chat"],
            data["broadcast_source_message"],
            data.get("broadcast_links") or []
        )
    except Exception:
        log.exception("Could not queue Main Owner broadcast")
        return await callback.answer("Broadcast could not be queued. No messages were sent.", show_alert=True)
    await state.clear()
    await callback.message.edit_text(
        "BROADCAST QUEUED\n\n"
        f"Job ID: {job['job_id']}\n"
        f"Audience members: {job['total']}\n\n"
        "Delivery will continue in the background and resume after a Render restart.",
        reply_markup=owner_main_keyboard()
    )
    await callback.answer("Broadcast queued.")


# HTTP HEALTH CHECK FOR RENDER

async def health(request):
    """Render readiness check for the Telegram API and PostgreSQL dependency."""
    try:
        await bot.get_me()
        async with db.acquire() as conn:
            await conn.fetchval("SELECT 1")
    except Exception as exc:
        log.exception("Health check failed")
        return web.json_response({
            "status": "degraded",
            "bot": "GarD",
            "error": type(exc).__name__
        }, status=503)
    return web.json_response({
        "status": "ok",
        "bot": "GarD",
        "dependencies": {"telegram": "ok", "database": "ok"}
    })


async def run_http():
    app = web.Application()

    app.router.add_get("/", health)
    app.router.add_get("/health", health)

    runner = web.AppRunner(app)

    await runner.setup()

    site = web.TCPSite(
        runner,
        "0.0.0.0",
        int(os.getenv("PORT", "10000"))
    )

    await site.start()

    return runner



# Durable owner text input fallback, independent of the in-memory FSM state.
owner_text_input_router = Router(name="owner-text-input")


@owner_text_input_router.message()
async def receive_owner_text_input(message: Message):
    if not message.from_user or not is_owner(message.from_user.id):
        return
    mode = await db.get_owner_text_input(message.from_user.id)
    if not mode:
        return
    if not message.text:
        return await message.answer("Please send text only.")
    await db.save_owner_text_draft(message.from_user.id, mode, message.text)
    await db.clear_owner_text_input(message.from_user.id)
    titles = {
        "instructions": "NO CHANNEL INTRO PREVIEW",
        "channel_instructions": "CHANNEL INSTRUCTIONS PREVIEW",
        "strict_outro": "STRICT ENTRY OUTRO PREVIEW",
        "request_approval_outro": "REQUEST APPROVAL OUTRO PREVIEW",
    }
    await message.answer(
        titles[mode] + "\n\n" + message.text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Confirm", callback_data=f"text_confirm:{mode}"),
            InlineKeyboardButton(text="Cancel", callback_data=f"text_cancel:{mode}")
        ]])
    )


# Register the isolated owner-access and feature modules.
dp.include_router(feature_router(bot, OWNER_ID, OWNER_IDS))
dp.include_router(request_approval_router(bot, OWNER_ID, OWNER_IDS))
dp.include_router(hourly_post_router(bot, OWNER_ID, OWNER_IDS))
dp.include_router(link_rotate_router(bot, OWNER_ID, OWNER_IDS))
dp.include_router(owner_text_input_router)


async def main():
    await db.init_db()
    await db.init_access_tables()
    await db.ensure_owner_share_token(OWNER_ID, secrets.token_urlsafe(12))
    # Personal mode: disable every former New User account and its audience link.
    # Existing tenant schemas and records are retained, not deleted.
    await db.deactivate_all_admin_access(OWNER_ID)
    await init_link_rotate_tables()
    # Backfill only the Main Owner's channel and invite routes.
    await db.rebuild_owner_routes(OWNER_ID, None)
    await revoke_saved_main_invites(strict=True, legacy_only=True)

    runner = await run_http()
    hourly_task = asyncio.create_task(hourly_post_worker(bot))
    link_rotate_task = asyncio.create_task(link_rotate_worker(bot))
    scheduled_task = asyncio.create_task(scheduled_broadcast_worker(bot))
    broadcast_task = asyncio.create_task(persistent_broadcast_worker(bot))

    try:
        log.info("GarD bot starting")

        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types()
        )

    finally:
        hourly_task.cancel()
        link_rotate_task.cancel()
        scheduled_task.cancel()
        broadcast_task.cancel()
        with suppress(asyncio.CancelledError):
            await hourly_task
        with suppress(asyncio.CancelledError):
            await link_rotate_task
        with suppress(asyncio.CancelledError):
            await scheduled_task
        with suppress(asyncio.CancelledError):
            await broadcast_task
        await runner.cleanup()
        await db.close_db()
        await db.current_bot(bot).session.close()


if __name__ == "__main__":
    asyncio.run(main())