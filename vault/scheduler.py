"""Database-authoritative scheduling with restart and sleep recovery.

APScheduler triggers a short tick; every decision is made from Supabase
timestamps and DB leases, so a sleeping Render service cannot duplicate jobs
when it wakes up.  Incoming updates also request a due-job check.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import suppress

from config import SCHEDULER_TICK_SECONDS
import vault.db as db
from vault.common import notify_owner

log = logging.getLogger("pv.scheduler")

try:
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
except ImportError:  # Local tests without deployment dependencies.
    AsyncIOScheduler = None

_last_update_check = 0.0


async def process_due(bot) -> None:
    """Run one bounded pass over every due job type."""
    if not await db.try_lock("scheduler:tick", "scheduler", 60):
        return
    try:
        for mapping in await db.due_mappings():
            from vault.rotation import rotate_mapping

            await rotate_mapping(bot, mapping["id"])

        for job in await db.due_alert_jobs():
            if not await db.claim_alert_job(job["id"], job["version"]):
                continue
            await _run_alert_job(bot, job)

        for post in await db.due_posts():
            from vault.replacement import start_replacement

            await start_replacement(bot, post["id"], "SAFETY_REFRESH")

        from vault.request_approval import process_due_approval

        for request in await db.due_approvals():
            await process_due_approval(bot, request)

        from vault.broadcast import run_broadcast_batch

        for broadcast in await db.active_broadcasts():
            await run_broadcast_batch(bot, broadcast)
    except Exception as exc:
        log.exception("Scheduler tick failed: %s", exc)
        await notify_owner(
            bot,
            f"<b>Scheduler error</b>\n\n{type(exc).__name__}. Jobs remain in the database and will retry.",
            fingerprint=f"scheduler|{type(exc).__name__}",
        )
    finally:
        await db.release_lock("scheduler:tick", "scheduler")


async def _run_alert_job(bot, job: dict) -> None:
    from vault.replacement import start_replacement

    posts = await db.list_posts(job["mapping_id"], ("active", "legacy"))
    if posts:
        # One fresh invite per alert-reupload batch, not one per post. The
        # mapping rotation updates every tracked JOIN button and revokes the
        # old invite only after all button edits have succeeded.
        from vault.rotation import rotate_mapping

        rotation_result = await rotate_mapping(bot, job["mapping_id"])
        if rotation_result != "done":
            await db.execute(
                """
                UPDATE pv_alert_jobs SET status = 'pending',
                    due_at = NOW() + INTERVAL '30 seconds', version = version + 1
                WHERE id = $1
                """,
                job["id"],
            )
            return

        replacement_states = [await db.has_active_replacement(p["id"]) for p in posts]
        if any(replacement_states):
            # Keep the intent and due state; re-check after the competing job ends.
            await db.execute(
                """
                UPDATE pv_alert_jobs SET status = 'pending',
                    due_at = NOW() + INTERVAL '30 seconds', version = version + 1
                WHERE id = $1
                """,
                job["id"],
            )
            return
        for post in posts:
            result = await start_replacement(bot, post["id"], "ALERT_REPOST")
            if result in ("deferred", "failed"):
                await db.execute(
                    """
                    UPDATE pv_alert_jobs SET status = 'pending',
                        due_at = NOW() + INTERVAL '30 seconds', version = version + 1
                    WHERE id = $1
                    """,
                    job["id"],
                )
                return

    # A new source upload may have arrived while the reposts were running.
    # Keep this mapping's batch pending until one minute after that upload.
    latest = await db.get_alert_job(job["id"])
    if latest and latest.get("latest_event_at") and job.get("latest_event_at") and latest["latest_event_at"] > job["latest_event_at"]:
        await db.execute(
            """
            UPDATE pv_alert_jobs SET status = 'pending',
                due_at = latest_event_at + INTERVAL '1 minute',
                version = version + 1, updated_at = NOW()
            WHERE id = $1
            """,
            job["id"],
        )
        return
    await db.finish_alert_job(job["id"], "done")


async def check_due_on_update(bot) -> None:
    """Render Free wake-up help: check DB due jobs on relevant incoming updates."""
    global _last_update_check
    now = time.monotonic()
    if now - _last_update_check < 5:
        return
    _last_update_check = now
    asyncio.create_task(process_due(bot))


async def start_scheduler(bot):
    """Start APScheduler (or a safe asyncio fallback) and recover overdue work."""
    from vault.replacement import reconcile_after_restart

    await reconcile_after_restart(bot)
    # Mark stale running rotations as retryable after a restart.
    await db.execute(
        """
        UPDATE pv_link_mappings SET rotation_status = 'idle',
            next_run_at = LEAST(next_run_at, NOW() + INTERVAL '30 seconds')
        WHERE rotation_status IN ('running', 'pending')
        """
    )
    # A process can restart after claiming an alert job. Recover that lease
    # from the database so the one-minute repost is not stranded as "running".
    await db.execute(
        """
        UPDATE pv_alert_jobs SET status = 'pending',
            due_at = LEAST(due_at, NOW()), version = version + 1,
            updated_at = NOW()
        WHERE status = 'running'
        """
    )
    if AsyncIOScheduler is not None:
        scheduler = AsyncIOScheduler(timezone="UTC")
        scheduler.add_job(
            process_due, "interval", seconds=SCHEDULER_TICK_SECONDS,
            args=(bot,), max_instances=1, coalesce=True, id="pv_tick",
        )
        scheduler.start()
        await process_due(bot)

        class Handle:
            async def shutdown(self):
                scheduler.shutdown(wait=False)

        return Handle()

    task = asyncio.create_task(_fallback_loop(bot))

    class Handle:
        async def shutdown(self):
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return Handle()


async def _fallback_loop(bot) -> None:
    while True:
        await process_due(bot)
        await asyncio.sleep(SCHEDULER_TICK_SECONDS)
