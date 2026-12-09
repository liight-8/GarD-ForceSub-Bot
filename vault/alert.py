"""New Post Alert trigger for configured private Link Rotate sources.

A qualifying source upload schedules one replacement batch one minute later.
The old destination post is not silently edited; the alert caption and fresh
post are published together by the replacement worker, which then deletes
the previous copy after the new copy is committed.
"""

from __future__ import annotations

import logging

from aiogram import Router, F

from domain import as_utc, is_album_event, render_alert
import vault.db as db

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
            await db.update_post_alert(post["id"], block, event_at)
        log.info(
            "Queued one-minute alert repost: source=%s mapping=%s tracked_posts=%s",
            chat_id, mapping["id"], len(posts),
        )
