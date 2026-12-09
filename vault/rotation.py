"""Staged invite-link rotation: new link → update every active button → revoke old.

The previous link is never revoked while a still-required tracked button uses
it, and a replacement operation in progress defers rotation instead of editing
a message mid-replacement.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress

from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter

from config import LOCK_TTL_SECONDS
import vault.db as db
from domain import is_confirmed_deleted, retry_after_seconds
from vault.common import notify_owner, safe_delete
from vault.keyboards import url_button, markup

log = logging.getLogger("pv.rotation")

EDIT_BATCH_SIZE = 5
EDIT_BATCH_PAUSE = 1.0
EDIT_ITEM_PAUSE = 0.15


async def rotate_mapping(bot, mapping_id: int) -> str:
    mapping = await db.get_mapping(mapping_id)
    if not mapping or mapping["paused"]:
        return "paused"
    lock_key = f"map:{mapping_id}"
    lease = f"rotation:{mapping_id}"
    if not await db.try_lock(lock_key, lease, LOCK_TTL_SECONDS):
        return "deferred"
    try:
        claimed = await db.begin_rotation(mapping_id, mapping["version"], lease)
        if not claimed:
            return "deferred"

        source_id = mapping["source_chat_id"]
        label = await db.get_text("join_button_label") or "JOIN CHANNEL"
        # A retry reuses the link created by the failed attempt so no valid
        # invite is abandoned and partially updated buttons stay alive.
        new_link = claimed.get("pending_new_link")
        try:
            if not new_link:
                created = await bot.create_chat_invite_link(
                    chat_id=source_id, name="Private Vault active", creates_join_request=False
                )
                new_link = created.invite_link
        except Exception as exc:
            await db.abort_rotation(mapping_id, claimed["version"])
            await notify_owner(
                bot,
                "<b>Rotation failed</b>\n\nCould not create a new invite link for "
                f"source <code>{source_id}</code>: {type(exc).__name__}. "
                "The old link is still active.",
                fingerprint=f"rotate|create|{mapping_id}",
            )
            return "failed"

        await db.set_pending_link(mapping_id, new_link)
        posts = await db.list_posts(mapping_id, ("active", "legacy"))
        failures = []
        for index, post in enumerate(posts, start=1):
            post_lock = f"post:{post['id']}"
            if not await db.try_lock(post_lock, lease, LOCK_TTL_SECONDS):
                failures.append((post, "POST_BUSY"))
                continue
            try:
                ok = await _edit_button(bot, post, new_link, label)
                if not ok:
                    failures.append((post, "EDIT_FAILED"))
            finally:
                await db.release_lock(post_lock, lease)
            if index % EDIT_BATCH_SIZE == 0:
                await asyncio.sleep(EDIT_BATCH_PAUSE)
            else:
                await asyncio.sleep(EDIT_ITEM_PAUSE)

        if failures:
            await db.abort_rotation(mapping_id, claimed["version"])
            await notify_owner(
                bot,
                "<b>Rotation deferred</b>\n\n"
                f"Mapping #{mapping_id}: {len(failures)} of {len(posts)} button updates failed. "
                "The previous link was NOT revoked and the job will retry.",
                fingerprint=f"rotate|edits|{mapping_id}",
            )
            return "deferred"

        old_link = mapping.get("current_active_invite_link")
        if old_link:
            try:
                await bot.revoke_chat_invite_link(chat_id=source_id, invite_link=old_link)
            except TelegramRetryAfter as exc:
                await asyncio.sleep(min(65, max(1, int(exc.retry_after) + 1)))
                try:
                    await bot.revoke_chat_invite_link(chat_id=source_id, invite_link=old_link)
                except TelegramBadRequest as retry_exc:
                    if not is_confirmed_deleted(retry_exc):
                        await db.abort_rotation(mapping_id, claimed["version"])
                        await notify_owner(
                            bot,
                            f"<b>Rotation paused</b>\\n\\nMapping #{mapping_id}: old link revocation was rate-limited and retry failed. The old link remains recorded for a safe retry.",
                            fingerprint=f"rotate|revoke_retry|{mapping_id}",
                        )
                        return "deferred"
                except Exception as retry_exc:
                    await db.abort_rotation(mapping_id, claimed["version"])
                    await notify_owner(
                        bot,
                        f"<b>Rotation paused</b>\\n\\nMapping #{mapping_id}: old link revocation retry failed ({type(retry_exc).__name__}). The old link remains recorded for a safe retry.",
                        fingerprint=f"rotate|revoke_retry|{mapping_id}",
                    )
                    return "deferred"
            except TelegramBadRequest as exc:
                if not is_confirmed_deleted(exc):
                    await db.abort_rotation(mapping_id, claimed["version"])
                    await notify_owner(
                        bot,
                        f"<b>Rotation paused</b>\n\nMapping #{mapping_id}: old link revocation failed "
                        f"({type(exc).__name__}). All buttons were updated; retrying safely.",
                        fingerprint=f"rotate|revoke|{mapping_id}",
                    )
                    return "deferred"
            except Exception as exc:
                await db.abort_rotation(mapping_id, claimed["version"])
                await notify_owner(
                    bot,
                    f"<b>Rotation paused</b>\n\nMapping #{mapping_id}: {type(exc).__name__}. "
                    "Buttons were updated; the old link remains valid until revocation succeeds.",
                    fingerprint=f"rotate|revoke|{mapping_id}",
                )
                return "deferred"

        committed = await db.commit_rotation(mapping_id, claimed["version"], None)
        if not committed:
            # The new link was never revoked; a newer state owns this mapping.
            await db.reset_rotation(mapping_id)
            return "superseded"
        # Discard the previous URL immediately; never log or persist it again.
        old_link = None
        return "done"
    except Exception as exc:
        log.exception("Rotation of mapping %s failed", mapping_id)
        with suppress(Exception):
            current = await db.get_mapping(mapping_id)
            if current:
                await db.abort_rotation(mapping_id, current["version"])
        await notify_owner(
            bot,
            f"<b>Rotation error</b>\n\nMapping #{mapping_id}: {type(exc).__name__}. "
            "The old link remains active.",
            fingerprint=f"rotate|error|{mapping_id}|{type(exc).__name__}",
        )
        return "failed"
    finally:
        await db.release_lock(lock_key, lease)


async def _edit_button(bot, post: dict, url: str, label: str) -> bool:
    try:
        await bot.edit_message_reply_markup(
            chat_id=post["destination_chat_id"],
            message_id=post["active_message_id"],
            reply_markup=markup([[url_button(label, url)]]),
        )
        return True
    except TelegramBadRequest as exc:
        text = str(exc).lower()
        if "message is not modified" in text:
            return True
        if is_confirmed_deleted(exc):
            await db.mark_post_status(post["id"], post["version"], "stale")
            await notify_owner(
                bot,
                "<b>Tracked post stale</b>\n\n"
                f"Post #{post['id']} in <code>{post['destination_chat_id']}</code> is deleted or "
                "inaccessible. It was removed from tracking; no other post was affected.",
                fingerprint=f"stale|{post['id']}",
            )
            return True  # Permanently stale: rotation may continue without it.
        return False
    except TelegramRetryAfter as exc:
        await asyncio.sleep(min(65, max(1, int(retry_after_seconds(exc) or exc.retry_after) + 1)))
        try:
            await bot.edit_message_reply_markup(
                chat_id=post["destination_chat_id"],
                message_id=post["active_message_id"],
                reply_markup=markup([[url_button(label, url)]]),
            )
            return True
        except Exception:
            return False
    except Exception:
        return False


async def neutralise_channel(bot, chat_id: int, source: bool = False, full_removal: bool = False) -> None:
    """Remove/kick cleanup: stop dead links without claiming false deletion."""
    mappings = []
    if source:
        mappings += await db.list_mappings(source_id=chat_id)
    mappings += await db.list_mappings(destination_id=chat_id)
    seen = set()
    for mapping in mappings:
        if mapping["id"] in seen:
            continue
        seen.add(mapping["id"])
        await db.set_mapping_paused(mapping["id"], True)
        for post in await db.list_posts(mapping["id"], ("active", "legacy")):
            deleted = await safe_delete(bot, post["destination_chat_id"], post["active_message_id"])
            await db.mark_post_status(post["id"], post["version"], "retired" if deleted else "legacy")
            if not deleted:
                await notify_owner(
                    bot,
                    "<b>Could not remove old post</b>\n\n"
                    f"Post #{post['id']} may still be visible; Telegram refused deletion. "
                    "Check the channel manually.",
                    fingerprint=f"cleanup|{post['id']}",
                )
        await db.execute(
            """
            UPDATE pv_link_mappings SET current_active_invite_link = NULL,
                pending_new_link = NULL, rotation_status = 'idle', updated_at = NOW()
            WHERE id = $1
            """,
            mapping["id"],
        )
    if full_removal:
        # The bot cannot revoke links after being kicked; links stored for the
        # channel are discarded locally so no revoked URL survives.
        log.info("Channel %s fully removed from all features", chat_id)
