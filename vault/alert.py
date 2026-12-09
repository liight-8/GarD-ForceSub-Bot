"""New Post Alert trigger for configured private Link Rotate sources.

A qualifying source upload schedules one replacement batch one minute later.
The old destination post is not silently edited; the alert caption and fresh
post are published together by the replacement worker, which then deletes
the previous copy after the new copy is committed.
"""

from __future__ import annotations

import logging
from html import escape

from aiogram import Router, F

from aiogram.types import MessageEntity

from domain import (
    as_utc,
    caption_entities_with_alert,
    compose_caption,
    is_album_event,
    render_alert,
)
import vault.db as db
from vault.common import notify_owner, telegram_error_code

log = logging.getLogger("pv.alert")
router = Router()

QUALIFYING = (F.text | F.photo | F.video | F.document)


@router.channel_post(QUALIFYING)
async def private_channel_post(message, bot) -> None:
    """One qualifying upload schedules one repost for each matching route."""
    chat_id = message.chat.id
    if not await db.is_feature_channel("link_rotate", chat_id, "source"):
        return
    if is_album_event(getattr(message, "media_group_id", None)):
        return

    mappings = await db.list_mappings(source_id=chat_id)
    if not mappings:
        return

    event_at = as_utc(message.date)
    template = await db.get_text("alert_template")
    block = render_alert(template, event_at, message.chat.title or str(chat_id))

    for mapping in mappings:
        # Repeated source uploads reset the pending due time to one minute
        # after the latest upload; no silent caption-only edit is performed.
        await db.open_alert_job(mapping["id"], event_at)
        posts = await db.list_posts(mapping["id"], ("active", "legacy"))
        for post in posts:
            # Save the latest alert first so the scheduled repost always uses
            # the newest upload time, then update the visible post immediately.
            await db.update_post_alert(post["id"], block, event_at)
            await _update_visible_alert(bot, post, block)
        log.info(
            "Queued one-minute alert repost: source=%s mapping=%s tracked_posts=%s",
            chat_id, mapping["id"], len(posts),
        )


async def _update_visible_alert(bot, post: dict, alert_block: str) -> None:
    """Immediately refresh the alert on the current Destination post.

    The one-minute repost still runs afterwards; this edit only makes the
    latest upload time visible without waiting for that repost.
    """
    caption = compose_caption(post.get("owner_caption") or "", alert_block)
    raw_entities = post.get("entities") or []
    if isinstance(raw_entities, str):
        import json
        raw_entities = json.loads(raw_entities)
    entity_data = caption_entities_with_alert(
        post.get("owner_caption") or "", alert_block, raw_entities
    )
    entities = [MessageEntity(**item) for item in entity_data]
    try:
        if post.get("media_type") == "text":
            await bot.edit_message_text(
                chat_id=post["destination_chat_id"],
                message_id=post["active_message_id"],
                text=caption,
                entities=entities or None,
                parse_mode=None,
                disable_web_page_preview=True,
            )
        else:
            await bot.edit_message_caption(
                chat_id=post["destination_chat_id"],
                message_id=post["active_message_id"],
                caption=caption or None,
                caption_entities=entities or None,
                parse_mode=None,
            )
    except Exception as exc:
        if "message is not modified" in str(exc).lower():
            return
        # Do not cancel the queued one-minute repost when an old Telegram
        # message ID is no longer editable; the replacement worker will
        # publish a fresh copy using the latest saved alert.
        code = telegram_error_code(exc)
        log.warning(
            "Immediate alert update failed for post %s (message %s): %s",
            post.get("id"), post.get("active_message_id"), exc,
        )
        await notify_owner(
            bot,
            "<b>Text Alert update failed</b>\\n\\n"
            f"Post #{post.get('id')}: {code} — {escape(str(exc)[:180])}. "
            "The existing post was kept; the queued alert re-upload can still publish the latest saved text.",
            fingerprint=f"alert|visible|{post.get('id')}|{code}",
        )
