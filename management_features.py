import asyncio
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Router, F, Bot
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter

import database as db
from keyboards import (
    stats_keyboard, users_page_keyboard, profile_keyboard, growth_keyboard,
    broadcast_history_keyboard, scheduled_posts_keyboard, broadcast_keyboard,
    back_keyboard, broadcast_confirm_keyboard
)

log = logging.getLogger("gard.features")
IST = ZoneInfo("Asia/Kolkata")


class FeatureFlow(StatesGroup):
    search_user = State()
    schedule_content = State()
    schedule_links = State()
    schedule_time = State()


def feature_router(bot: Bot, owner_id: int, owner_ids=None) -> Router:
    router = Router(name="gard-management")
    authorized_owner_ids = {int(owner_id)}
    if owner_ids:
        authorized_owner_ids.update(int(value) for value in owner_ids)

    def owner(user_id):
        return int(user_id) in authorized_owner_ids and db.current_tenant_id() is None

    def button(text, data):
        return InlineKeyboardButton(text=text, callback_data=data)

    def fmt_date(value):
        if not value:
            return "N/A"
        return value.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")

    def chart(rows, field):
        values = [int(r[field]) for r in rows]
        if not values:
            return "No growth data yet."
        maximum = max(values) or 1
        lines = []
        for row, value in zip(rows, values):
            bars = "█" * max(1, round(value / maximum * 12)) if value else "·"
            lines.append(f"{row['label']:<8} {bars} {value}")
        return "\n".join(lines)

    async def show_users(target, page=1):
        data = await db.get_user_page(page, 8)
        text = (
            f"USER DETAILS\n\nRegistered: {data['total']}\n"
            f"Page: {data['page']} / {data['pages']}\n\n"
        )
        for u in data["users"]:
            name = u["first_name"] or "No name"
            username = f"@{u['username']}" if u["username"] else "No username"
            status = "Blocked" if u["is_blocked"] else "Active"
            text += f"{name} | {username}\nID: {u['user_id']} | {status}\n\n"
        if not data["users"]:
            text += "No registered users."
        await target.edit_text(text, reply_markup=users_page_keyboard(data["users"], data["page"], data["pages"]))

    async def show_profile(target, user_id):
        u = await db.get_user(user_id)
        if not u:
            await target.edit_text("User not found.", reply_markup=profile_keyboard())
            return
        username = f"@{u['username']}" if u["username"] else "Not set"
        status = "Blocked" if u["is_blocked"] else "Active"
        text = (
            "USER PROFILE\n\n"
            f"Telegram User ID: {u['user_id']}\n"
            f"Username: {username}\n"
            f"First Name: {u['first_name'] or 'Not set'}\n"
            f"Registration Date: {fmt_date(u['joined_at'])}\n"
            f"Account Status: {status}"
        )
        await target.edit_text(text, reply_markup=profile_keyboard())

    async def show_all_users(target, page=1):
        data = await db.get_audience_user_page(page, 10)
        selected = data["users"]
        text = (
            "ALL USERS — YOUR AUDIENCE\n\n"
            f"Total audience members: {data['total']}\n"
            f"Page: {data['page']} / {data['pages']}\n\n"
        )
        rows = []
        user_buttons = []
        for item in selected:
            name = item["first_name"] or "No name"
            username = f"@{item['username']}" if item["username"] else "No username"
            status = "Blocked" if item["is_blocked"] else "Active"
            activity = "Started bot" if item.get("started_bot") else "Join request only"
            text += (
                f"{name} | {username}\n"
                f"User ID: {item['user_id']}\n"
                f"Status: {status} · {activity}\n\n"
            )
            user_buttons.append(
                button(f"{item['user_id']}", f"stats_all_profile:{owner_id}:{item['user_id']}")
            )
            if len(user_buttons) == 2:
                rows.append(user_buttons)
                user_buttons = []
        if user_buttons:
            rows.append(user_buttons)
        if not selected:
            text += "No audience members have started the bot yet."
        nav = []
        if data["page"] > 1:
            nav.append(button("Prev", f"stats_all_page:{data['page']-1}"))
        if data["page"] < data["pages"]:
            nav.append(button("Next", f"stats_all_page:{data['page']+1}"))
        if nav:
            rows.append(nav)
        rows.append([button("Back to Statistics", "owner_stats")])
        await target.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


    def is_main_owner(user_id):
        # Every configured owner ID is equal. The tenant middleware maps each
        # of them to the same primary workspace.
        return (
            int(user_id) in authorized_owner_ids
            and db.current_tenant_id() is None
            and db.current_owner_id() in authorized_owner_ids
        )

    @router.callback_query(F.data == "stats_all_users")
    async def stats_all_users(call: CallbackQuery):
        if not is_main_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await show_all_users(call.message, 1)
        await call.answer()

    @router.callback_query(F.data.startswith("stats_all_page:"))
    async def stats_all_page(call: CallbackQuery):
        if not is_main_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            page = int(call.data.split(":", 1)[1])
        except ValueError:
            return await call.answer("Invalid page.", show_alert=True)
        await show_all_users(call.message, page)
        await call.answer()

    @router.callback_query(F.data.startswith("stats_all_profile:"))
    async def stats_all_profile(call: CallbackQuery):
        if not is_main_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            _, _, owner_raw, user_raw = call.data.split(":")
            workspace_owner = int(owner_raw)
            user_id = int(user_raw)
        except ValueError:
            return await call.answer("Invalid user.", show_alert=True)
        if workspace_owner != owner_id:
            return await call.answer("This audience is not part of your personal workspace.", show_alert=True)
        user = await db.get_user(user_id)
        if not user:
            return await call.answer("User not found in your audience.", show_alert=True)
        username = f"@{user['username']}" if user["username"] else "Not set"
        await call.message.edit_text(
            "AUDIENCE PROFILE\n\n"
            f"Telegram User ID: {user['user_id']}\n"
            f"Username: {username}\n"
            f"First Name: {user['first_name'] or 'Not set'}\n"
            f"Registration Date: {fmt_date(user['joined_at'])}\n"
            f"Account Status: {'Blocked' if user['is_blocked'] else 'Active'}\n"
            f"Bot Status: {'Started' if user.get('started_bot') else 'Join request only'}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [button("Back to All Users", "stats_all_users")]
            ])
        )
        await call.answer()

    @router.callback_query(F.data == "stats_overview")
    async def stats_overview(call: CallbackQuery):
        if not owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        s = await db.get_user_overview()
        text = (
            "OVERVIEW\n\n"
            f"Total Registered Users: {s['total']}\n"
            f"Active Users: {s['active']}\n"
            f"Blocked Users: {s['blocked']}\n"
            f"New Users Today: {s['today']}\n"
            f"New Users This Week: {s['week']}\n"
            f"New Users This Month: {s['month']}"
        )
        await call.message.edit_text(text, reply_markup=stats_keyboard())
        await call.answer()

    @router.callback_query(F.data == "stats_users")
    async def stats_users(call: CallbackQuery, state: FSMContext):
        if not owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await state.clear()
        await show_users(call.message, 1)
        await call.answer()

    @router.callback_query(F.data.startswith("stats_page:"))
    async def stats_page(call: CallbackQuery):
        if not owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        try:
            page = int(call.data.split(":", 1)[1])
        except ValueError:
            return await call.answer("Invalid page", show_alert=True)
        await show_users(call.message, page)
        await call.answer()

    @router.callback_query(F.data.startswith("stats_profile:"))
    async def stats_profile(call: CallbackQuery):
        if not owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        try:
            user_id = int(call.data.split(":", 1)[1])
        except ValueError:
            return await call.answer("Invalid user ID", show_alert=True)
        await show_profile(call.message, user_id)
        await call.answer()

    @router.callback_query(F.data == "stats_search")
    async def stats_search(call: CallbackQuery, state: FSMContext):
        if not owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await state.set_state(FeatureFlow.search_user)
        await call.message.edit_text("Send the Telegram User ID to search.", reply_markup=back_keyboard("stats_users"))
        await call.answer()

    @router.message(FeatureFlow.search_user)
    async def stats_search_result(message: Message, state: FSMContext):
        if not owner(message.from_user.id):
            return
        try:
            user_id = int((message.text or "").strip())
        except ValueError:
            return await message.answer("Send a valid numeric Telegram User ID.")
        user = await db.search_user_by_id(user_id)
        await state.clear()
        if not user:
            return await message.answer("User not found.", reply_markup=back_keyboard("stats_users"))
        username = f"@{user['username']}" if user["username"] else "Not set"
        status = "Blocked" if user["is_blocked"] else "Active"
        await message.answer(
            "USER PROFILE\n\n"
            f"Telegram User ID: {user['user_id']}\n"
            f"Username: {username}\n"
            f"First Name: {user['first_name'] or 'Not set'}\n"
            f"Registration Date: {fmt_date(user['joined_at'])}\n"
            f"Account Status: {status}",
            reply_markup=profile_keyboard()
        )

    @router.callback_query(F.data == "stats_growth")
    async def stats_growth_menu(call: CallbackQuery):
        if not owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await call.message.edit_text("GROWTH STATS\n\nChoose a period.", reply_markup=growth_keyboard())
        await call.answer()

    @router.callback_query(F.data.startswith("stats_growth:"))
    async def stats_growth_period(call: CallbackQuery):
        if not owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        period = call.data.split(":", 1)[1]
        if period not in ("day", "week", "month"):
            return await call.answer("Invalid period", show_alert=True)
        rows = await db.get_growth_stats(period, 14)
        label = {"day": "DAILY", "week": "WEEKLY", "month": "MONTHLY"}[period]
        text = f"{label} GROWTH\n\nNew users\n{chart(rows, 'new')}\n\nTotal user growth\n{chart(rows, 'total')}"
        await call.message.edit_text(text, reply_markup=growth_keyboard())
        await call.answer()

    @router.callback_query(F.data == "stats_activity")
    async def stats_activity(call: CallbackQuery):
        if not owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        s = await db.get_user_overview()
        await call.message.edit_text(
            "ACTIVITY\n\n"
            f"Active Users: {s['active']}\n"
            f"Blocked Users: {s['blocked']}",
            reply_markup=stats_keyboard()
        )
        await call.answer()

    @router.callback_query(F.data == "broadcast_scheduled")
    async def broadcast_scheduled(call: CallbackQuery):
        if db.current_tenant_id() is not None or not owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        posts = await db.get_scheduled_posts(10)
        if not posts:
            text = "SCHEDULED POSTS\n\nNo pending scheduled posts."
            markup = scheduled_posts_keyboard([])
        else:
            text = "SCHEDULED POSTS\n\nSelect a post to cancel it."
            markup = scheduled_posts_keyboard(posts)
        await call.message.edit_text(text, reply_markup=markup)
        await call.answer()

    @router.callback_query(F.data == "broadcast_schedule_new")
    async def broadcast_schedule_new(call: CallbackQuery, state: FSMContext):
        if db.current_tenant_id() is not None or not owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        await state.clear()
        await state.set_state(FeatureFlow.schedule_content)
        await call.message.edit_text(
            "SCHEDULED BROADCAST — CONTENT\n\n"
            "Send one message to use as the scheduled broadcast.\n\n"
            "SUPPORTED CONTENT\n"
            "• Text\n"
            "• Photo or video\n"
            "• Document or audio\n\n"
            "GIF files are not supported.\n\n"
            "Next, you can add optional URL buttons and choose a future delivery date and time in IST.",
            reply_markup=back_keyboard("owner_broadcast")
        )
        await call.answer()

    @router.message(FeatureFlow.schedule_content)
    async def schedule_content(message: Message, state: FSMContext):
        if db.current_tenant_id() is not None or not owner(message.from_user.id):
            return
        if message.content_type not in ("text", "photo", "video", "document", "audio"):
            return await message.answer("Unsupported content. Send text, photo, video, document or audio. GIF is not supported.")
        await state.update_data(source_chat=message.chat.id, source_message=message.message_id)
        await state.set_state(FeatureFlow.schedule_links)
        await message.answer(
            "OPTIONAL URL BUTTONS\n\n"
            "Add one button per line in this format:\n"
            "Button Name | https://example.com\n\n"
            "RULES\n"
            "• Use HTTPS links only.\n"
            "• Maximum 8 buttons.\n"
            "• Send SKIP if you do not need buttons.",
            reply_markup=back_keyboard("owner_broadcast")
        )

    @router.message(FeatureFlow.schedule_links)
    async def schedule_links(message: Message, state: FSMContext):
        if db.current_tenant_id() is not None or not owner(message.from_user.id):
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
        await state.update_data(links=links)
        await state.set_state(FeatureFlow.schedule_time)
        await message.answer(
            "SCHEDULE DATE & TIME\n\n"
            "Enter a future delivery time in India Standard Time (IST).\n\n"
            "Format: YYYY-MM-DD HH:MM\n"
            "Example: 2026-11-10 18:30\n\n"
            "• Use a 24-hour clock.\n"
            "• The post will be sent to registered users at the selected time.",
            reply_markup=back_keyboard("owner_broadcast")
        )

    @router.message(FeatureFlow.schedule_time)
    async def schedule_time(message: Message, state: FSMContext):
        if db.current_tenant_id() is not None or not owner(message.from_user.id):
            return
        try:
            local = datetime.strptime((message.text or "").strip(), "%Y-%m-%d %H:%M").replace(tzinfo=IST)
            scheduled_at = local.astimezone(ZoneInfo("UTC"))
        except ValueError:
            return await message.answer("Invalid format. Use YYYY-MM-DD HH:MM.")
        if scheduled_at <= datetime.now(ZoneInfo("UTC")):
            return await message.answer("Schedule time must be in the future.")
        data = await state.get_data()
        post_id = await db.add_scheduled_post(
            data["source_chat"], data["source_message"], data.get("links", []), scheduled_at
        )
        await state.clear()
        await message.answer(
            f"Post scheduled successfully.\nPost ID: {post_id}\n"
            f"Time: {local.strftime('%d %b %Y, %I:%M %p IST')}",
            reply_markup=broadcast_keyboard()
        )

    @router.callback_query(F.data.startswith("broadcast_cancel:"))
    async def broadcast_cancel_scheduled(call: CallbackQuery):
        if db.current_tenant_id() is not None or not owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        try:
            post_id = int(call.data.split(":", 1)[1])
        except ValueError:
            return await call.answer("Invalid post", show_alert=True)
        changed = await db.cancel_scheduled_post(post_id)
        await call.answer("Post cancelled." if changed else "Post could not be cancelled.", show_alert=True)
        posts = await db.get_scheduled_posts(10)
        await call.message.edit_text(
            "SCHEDULED POSTS\n\nSelect a post to cancel it." if posts else "SCHEDULED POSTS\n\nNo pending scheduled posts.",
            reply_markup=scheduled_posts_keyboard(posts)
        )

    @router.callback_query(F.data == "broadcast_history")
    async def broadcast_history(call: CallbackQuery):
        if db.current_tenant_id() is not None or not owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        posts = await db.get_broadcast_history(10)
        if not posts:
            return await call.message.edit_text("POST HISTORY\n\nNo broadcasts sent yet.", reply_markup=broadcast_keyboard())
        await call.message.edit_text("POST HISTORY\n\nSelect a broadcast for its delivery report.", reply_markup=broadcast_history_keyboard(posts))
        await call.answer()

    @router.callback_query(F.data.startswith("broadcast_history:"))
    async def broadcast_history_item(call: CallbackQuery):
        if db.current_tenant_id() is not None or not owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        try:
            post_id = int(call.data.split(":", 1)[1])
        except ValueError:
            return await call.answer("Invalid history item", show_alert=True)
        p = await db.get_broadcast_history_item(post_id)
        if not p:
            return await call.answer("History item not found.", show_alert=True)
        await call.message.edit_text(
            f"BROADCAST #{p['id']}\n\nDate: {fmt_date(p['sent_at'])}\n"
            f"Total: {p['total']}\nDelivered: {p['success']}\nFailed: {p['failed']}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button("Back", "broadcast_history")]])
        )
        await call.answer()

    @router.callback_query(F.data == "broadcast_stats")
    async def broadcast_stats(call: CallbackQuery):
        if db.current_tenant_id() is not None or not owner(call.from_user.id):
            return await call.answer("Access denied", show_alert=True)
        s = await db.get_broadcast_overview()
        await call.message.edit_text(
            "BROADCAST STATS\n\n"
            f"Total Broadcasts: {s['count']}\n"
            f"Delivered: {s['success']}\nFailed: {s['failed']}",
            reply_markup=broadcast_keyboard()
        )
        await call.answer()

    return router


async def scheduled_broadcast_worker(bot: Bot):
    """Deliver scheduled broadcasts with persistent per-recipient progress."""
    while True:
        try:
            main_owner_id = db.current_data_owner_id()
            if main_owner_id is None:
                await asyncio.sleep(5)
                continue

            async with db.tenant_context(None, main_owner_id, bot):
                posts = await db.claim_due_scheduled_posts()
                for post in posts:
                    links = post.get("links") or []
                    if isinstance(links, str):
                        links = json.loads(links)
                    markup = None
                    if links:
                        rows = []
                        for i in range(0, len(links), 2):
                            rows.append([
                                InlineKeyboardButton(text=item[0], url=item[1])
                                for item in links[i:i + 2]
                            ])
                        markup = InlineKeyboardMarkup(inline_keyboard=rows)

                    while True:
                        user_ids = await db.claim_scheduled_post_recipients(post["id"], 20)
                        if not user_ids:
                            if await db.finish_scheduled_post_if_done(post["id"]):
                                break
                            # Another worker may currently own an in-flight batch.
                            await asyncio.sleep(2)
                            continue

                        for user_id in user_ids:
                            delivered = False
                            last_error = None
                            for attempt in range(5):
                                try:
                                    await db.current_bot(bot).copy_message(
                                        int(user_id), int(post["source_chat"]),
                                        int(post["source_message"]), reply_markup=markup
                                    )
                                    delivered = True
                                    break
                                except TelegramRetryAfter as exc:
                                    last_error = str(exc)
                                    if attempt == 4:
                                        break
                                    await asyncio.sleep(float(exc.retry_after) + 1)
                                except TelegramForbiddenError as exc:
                                    last_error = str(exc)
                                    await db.mark_user_blocked_for_all(user_id)
                                    break
                                except Exception as exc:
                                    last_error = str(exc)
                                    log.exception(
                                        "Scheduled broadcast %s failed for user %s",
                                        post["id"], user_id
                                    )
                                    break
                            await db.finish_scheduled_post_recipient(
                                post["id"], user_id,
                                "sent" if delivered else "failed",
                                None if delivered else last_error
                            )
                            await asyncio.sleep(0.05)
                        await db.finish_scheduled_post_if_done(post["id"])
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Scheduled broadcast worker error")
        await asyncio.sleep(20)


async def persistent_broadcast_worker(bot: Bot):
    """Resume queued Main Owner broadcasts after worker or Render restarts."""
    while True:
        try:
            main_owner_id = db.current_data_owner_id()
            if main_owner_id is None:
                await asyncio.sleep(5)
                continue
            async with db.tenant_context(None, main_owner_id, bot):
                job = await db.get_next_broadcast_job()
                if not job:
                    await asyncio.sleep(3)
                    continue
                links = job.get("links") or []
                if isinstance(links, str):
                    links = json.loads(links)
                markup = None
                if links:
                    rows = []
                    for index in range(0, len(links), 2):
                        rows.append([
                            InlineKeyboardButton(text=item[0], url=item[1])
                            for item in links[index:index + 2]
                        ])
                    markup = InlineKeyboardMarkup(inline_keyboard=rows)

                user_ids = await db.claim_broadcast_recipients(job["job_id"], 20)
                if not user_ids:
                    await db.finish_broadcast_job_if_done(job["job_id"])
                    await asyncio.sleep(1)
                    continue

                for user_id in user_ids:
                    delivered = False
                    last_error = None
                    for attempt in range(5):
                        try:
                            await db.current_bot(bot).copy_message(
                                int(user_id), int(job["source_chat"]),
                                int(job["source_message"]), reply_markup=markup
                            )
                            delivered = True
                            break
                        except TelegramRetryAfter as exc:
                            last_error = str(exc)
                            if attempt == 4:
                                break
                            await asyncio.sleep(float(exc.retry_after) + 1)
                        except TelegramForbiddenError as exc:
                            last_error = str(exc)
                            await db.mark_user_blocked_for_all(user_id)
                            break
                        except Exception as exc:
                            last_error = str(exc)
                            log.exception(
                                "Persistent broadcast job %s failed for user %s",
                                job["job_id"], user_id
                            )
                            break
                    await db.finish_broadcast_recipient(
                        job["job_id"], user_id,
                        "sent" if delivered else "failed", None if delivered else last_error
                    )
                    await asyncio.sleep(0.05)

                await db.finish_broadcast_job_if_done(job["job_id"])
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Persistent broadcast worker error")
            await asyncio.sleep(5)

