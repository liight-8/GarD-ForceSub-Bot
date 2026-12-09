"""New Post Alert trigger for configured private Link Rotate sources."""

from __future__ import annotations

import json
import logging

from aiogram import Router, F
from aiogram.types import MessageEntity
from aiogram.exceptions import TelegramBadRequest

from domain import as_utc, caption_entities_with_alert, compose_caption, is_album_event, render_alert
import vault.db as db
from vault.common import notify_owner
from vault.keyboards import markup, url_button

log = logging.getLogger("pv.alert")
router = Router()

QUALIFYING = (F.text | F.photo | F.video | F.document)


@router.channel_post(QUALIFYING)
async def private_channel_post(message, bot) -> None:
    """One qualifying upload = one 10-minute batch per mapping (albums ignored)."""
    chat_id = message.chat.id
    if not await db.is_feature_channel("link_rotate", chat_id, "source"):
        return
    if is_album_event(getattr(message, "media_group_id", None)):
        # §5.1: albums are explicitly ignored, never one alert per item.
        return
    mappings = await db.list_mappings(source_id=chat_id)
    if not mappings:
        return
    event_at = as_utc(message.date)
    template = await db.get_text("alert_template")
    block = render_alert(template, event_at, message.chat.title or str(chat_id))

    for mapping in mappings:
        await db.open_alert_job(mapping["id"], event_at)
        for post in await db.list_posts(mapping["id"], ("active", "legacy")):
            await db.update_post_alert(post["id"], block, event_at)
            lease = f"alertcaption:{post['id']}"
            if not await db.try_lock(lease, "alert", 60):
                # The 10-minute repost will carry the persisted alert block.
                continue
            try:
                await _silent_caption_edit(
                    bot, post, compose_caption(post["owner_caption"], block), block,
                    mapping.get("current_active_invite_link") or "",
                    await db.get_text("join_button_label") or "JOIN CHANNEL",
                )
            except TelegramBadRequest as exc:
                if "message is not modified" not in str(exc).lower():
                    log.info("Alert caption edit failed for post %s: %s", post["id"], exc)
            except Exception as exc:
                await notify_owner(
                    bot,
                    f"<b>Alert update failed</b>\n\nPost #{post['id']}: {type(exc).__name__}. "
                    "The repost will use the saved alert block.",
                    fingerprint=f"alert|edit|{post['id']}|{type(exc).__name__}",
                )
            finally:
                await db.release_lock(lease, "alert")


async def _silent_caption_edit(bot, post: dict, caption: str, alert_block: str, link: str, label: str) -> None:
    """Edit the existing post silently, retaining all original caption entities."""
    keyboard = markup([[url_button(label, link)]] if link else [])
    raw_entities = post.get("entities") or []
    if isinstance(raw_entities, str):
        raw_entities = json.loads(raw_entities)
    entity_data = caption_entities_with_alert(post.get("owner_caption") or "", alert_block, raw_entities)
    entities = [MessageEntity(**item) for item in entity_data]
    if post["media_type"] == "text":
        await bot.edit_message_text(
            chat_id=post["destination_chat_id"], message_id=post["active_message_id"],
            text=caption, entities=entities or None, parse_mode=None,
            reply_markup=keyboard, disable_web_page_preview=True,
        )
    else:
        await bot.edit_message_caption(
            chat_id=post["destination_chat_id"], message_id=post["active_message_id"],
            caption=caption or None, caption_entities=entities or None, parse_mode=None,
            reply_markup=keyboard,
        )
