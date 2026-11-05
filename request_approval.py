import logging

from aiogram import Router, F, Bot
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.exceptions import TelegramBadRequest

import database as db

log = logging.getLogger("gard.request_approval")


def request_approval_router(bot: Bot, owner_id: int) -> Router:
    router = Router(name="gard-request-approval")
    page_size = 8

    def is_owner(user_id):
        return user_id == owner_id

    def button(label, data):
        return InlineKeyboardButton(text=label, callback_data=data)

    def keyboard(rows):
        return InlineKeyboardMarkup(inline_keyboard=rows)

    async def verified(user_id):
        channels = await db.get_force_channels()
        saved = set(await db.get_user_requests(user_id))
        for channel in channels:
            channel_id = channel["channel_id"]
            if channel_id in saved:
                continue
            try:
                member = await bot.get_chat_member(channel_id, user_id)
                if member.status in ("member", "administrator", "creator"):
                    continue
                if member.status == "restricted" and bool(getattr(member, "is_member", False)):
                    continue
            except Exception as exc:
                log.warning("Force verification failed for %s in %s: %s", user_id, channel_id, exc)
            return False
        return True

    async def render_list(message, tab="all", page=1):
        main_channel_id = await db.get_main_channel_id()
        if not main_channel_id:
            return await message.edit_text(
                "REQUEST APPROVAL\n\nSet the Main Channel first.",
                reply_markup=keyboard([[button("Back", "owner_back")]])
            )

        user_ids = await db.get_users_with_main_requests()
        records = []
        for user_id in user_ids:
            request = await db.get_main_request(user_id)
            if not request or request["channel_id"] != main_channel_id:
                continue
            is_verified = await verified(user_id)
            if tab == "verified" and not is_verified:
                continue
            user = await db.get_user(user_id)
            records.append((user_id, request, user, is_verified))

        total = len(records)
        pages = max(1, (total + page_size - 1) // page_size)
        page = max(1, min(int(page), pages))
        selected = records[(page - 1) * page_size:page * page_size]

        description = (
            "REQUEST APPROVAL\n\n"
            "Review Main Channel join requests received by this bot. "
            "All User shows every recorded pending request. "
            "Verified User shows users who completed all Force Subscribe requirements. "
            "Approve or decline requests individually. Bulk actions are not available.\n\n"
        )
        text = description + f"View: {'All User' if tab == 'all' else 'Verified User'}\n"
        text += f"Pending requests: {total}\nPage: {page}/{pages}\n\n"

        rows = []
        for user_id, request, user, is_verified in selected:
            name = (user or {}).get("first_name") or "User"
            username = (user or {}).get("username")
            display = f"{name} (@{username})" if username else name
            text += f"{display}\nID: {user_id} | {'Verified' if is_verified else 'Not verified'}\n\n"
            rows.append([
                button(f"Approve {user_id}", f"request_approve:{user_id}"),
                button(f"Decline {user_id}", f"request_decline:{user_id}")
            ])

        if not selected:
            text += "No recorded pending requests in this view."

        nav = []
        if page > 1:
            nav.append(button("Prev", f"request_page:{tab}:{page-1}"))
        if page < pages:
            nav.append(button("Next", f"request_page:{tab}:{page+1}"))
        if nav:
            rows.append(nav)
        rows.append([
            button("All User", "request_tab:all"),
            button("Verified User", "request_tab:verified")
        ])
        rows.append([button("Refresh", f"request_page:{tab}:{page}"), button("Back", "owner_back")])
        await message.edit_text(text, reply_markup=keyboard(rows), disable_web_page_preview=True)

    @router.callback_query(F.data == "request_approval_open")
    async def open_panel(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        await render_list(call.message, "all", 1)
        await call.answer()

    @router.callback_query(F.data.startswith("request_tab:"))
    async def change_tab(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        tab = call.data.split(":", 1)[1]
        if tab not in ("all", "verified"):
            return await call.answer("Invalid view.", show_alert=True)
        await render_list(call.message, tab, 1)
        await call.answer()

    @router.callback_query(F.data.startswith("request_page:"))
    async def change_page(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            _, tab, page = call.data.split(":")
            page = int(page)
        except (ValueError, TypeError):
            return await call.answer("Invalid page.", show_alert=True)
        if tab not in ("all", "verified"):
            return await call.answer("Invalid view.", show_alert=True)
        await render_list(call.message, tab, page)
        await call.answer()

    @router.callback_query(F.data.startswith("request_approve:"))
    async def approve_one(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            user_id = int(call.data.split(":", 1)[1])
        except ValueError:
            return await call.answer("Invalid user.", show_alert=True)
        pending = await db.get_main_request(user_id)
        main_channel_id = await db.get_main_channel_id()
        if not pending or pending["channel_id"] != main_channel_id:
            return await call.answer("This request is no longer pending.", show_alert=True)
        if not await verified(user_id):
            return await call.answer("User has not completed Force Subscribe requirements.", show_alert=True)
        try:
            await bot.approve_chat_join_request(chat_id=main_channel_id, user_id=user_id)
        except TelegramBadRequest as exc:
            log.warning("Manual Main Channel approval failed for %s: %s", user_id, exc)
            return await call.answer("Telegram could not approve this request.", show_alert=True)
        except Exception:
            log.exception("Manual Main Channel approval failed for %s", user_id)
            return await call.answer("Approval failed. Request record kept.", show_alert=True)
        await db.delete_main_request(user_id)
        await call.answer("Request approved.")
        await render_list(call.message, "all", 1)

    @router.callback_query(F.data.startswith("request_decline:"))
    async def decline_one(call: CallbackQuery):
        if not is_owner(call.from_user.id):
            return await call.answer("Access denied.", show_alert=True)
        try:
            user_id = int(call.data.split(":", 1)[1])
        except ValueError:
            return await call.answer("Invalid user.", show_alert=True)
        pending = await db.get_main_request(user_id)
        main_channel_id = await db.get_main_channel_id()
        if not pending or pending["channel_id"] != main_channel_id:
            return await call.answer("This request is no longer pending.", show_alert=True)
        try:
            await bot.decline_chat_join_request(chat_id=main_channel_id, user_id=user_id)
        except TelegramBadRequest as exc:
            log.warning("Main Channel decline failed for %s: %s", user_id, exc)
            return await call.answer("Telegram could not decline this request.", show_alert=True)
        except Exception:
            log.exception("Main Channel decline failed for %s", user_id)
            return await call.answer("Decline failed. Request record kept.", show_alert=True)
        await db.delete_main_request(user_id)
        await call.answer("Request declined.")
        await render_list(call.message, "all", 1)

    return router
