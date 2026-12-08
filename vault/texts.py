"""Approved English UI text (HTML formatting) for Private - Vault."""

from __future__ import annotations

from html import escape

from config import (
    DEFAULT_ALERT_TEMPLATE,
    INTERVAL_HOURS,
    MAX_TRACKED_POSTS,
)

OWNER_MENU = "Hello Light\nNobody is coming to save your condition. ✦"
OWNER_HINT = "Choose a feature. Every feature keeps its own channels and settings."


def owner_screen(title: str, body: str, hint: str = "Press Back to return.") -> str:
    return f"<b>{title}</b>\n\n{body}\n\n<i>{hint}</i>"


def confirm_screen(title: str, details: str) -> str:
    return owner_screen(title, details, "Confirm only when ready.")


def mapping_title(m) -> str:
    return f"Mapping #{m['id']}"


def mapping_details(m) -> str:
    state = "Paused" if m["paused"] else f"Next: every {m['interval_hours']} hours"
    return (
        f"Source: <code>{m['source_chat_id']}</code>\n"
        f"Destination: <code>{m['destination_chat_id']}</code>\n"
        f"Status: {state}"
    )


def interval_text() -> str:
    return owner_screen(
        "Rotation interval",
        "Choose an interval. It applies immediately: the next rotation is now + interval.",
        "Rotation is independent of New Post Alert and refresh.",
    )


def interval_label(hours: int) -> str:
    return f"{hours} Hours" if hours in INTERVAL_HOURS else str(hours)


def new_post_instructions() -> str:
    return (
        "Send exactly one item: text, photo, video or document with an optional caption. "
        "Albums are not supported in this flow — send a single item only."
    )


def alert_settings_text(template: str) -> str:
    return owner_screen(
        "New Post Alert",
        "Variables: {time} (IST upload time) and {channel} (source title).\n\n"
        f"<pre>{escape(template)}</pre>",
        "Edit, preview or reset the alert block.",
    )


def cap_warning(count: int) -> str:
    return owner_screen(
        "20-post capacity reached",
        f"This destination already has {count} tracked posts. Publishing a "
        f"{MAX_TRACKED_POSTS + 1}st post needs a decision.",
        "Cancel the new post, or retire one existing post explicitly.",
    )


def retire_confirm(old_message_id: int) -> str:
    return confirm_screen(
        "Retire tracked post",
        f"Old public post <code>{old_message_id}</code> will be removed or neutralised before the new post is published. "
        "If that cannot be confirmed, the new post is aborted.",
    )


def strict_user_screen(context: str, backups: list[dict], targets: list[dict], done: dict[int, bool]) -> str:
    lines = [context]
    if backups:
        lines.append("\nBackup channels:")
        lines.extend(
            f"• {_channel_name(c)} — {'✓ Done' if done.get(c['chat_id']) else 'Not joined'}"
            for c in backups
        )
        lines.append("\nPress CHECK to verify again.")
    else:
        lines.append("\nNo Backup channels are configured.")
    if targets and all(done.get(c["chat_id"], True) for c in backups):
        lines.append("\nTarget channels:")
        lines.extend(f"• {_channel_name(c)}" for c in targets)
    return "\n".join(lines)


def _channel_name(channel: dict) -> str:
    return channel.get("title") or str(channel.get("chat_id"))


def channel_notification(title: str, chat_id: int, link: str | None, reason: str) -> str:
    link_line = f"\nInvite: {link}" if link else "\nNo invite link available."
    return (
        f"<b>Channel update</b>\n\n{reason}\n"
        f"{title} (<code>{chat_id}</code>){link_line}"
    )


def no_channel_text(fallback: str) -> str:
    return fallback or DEFAULT_ALERT_TEMPLATE


def owner_error(title: str, detail: str) -> str:
    return f"<b>{title}</b>\n\n{detail}"


def broadcast_report(total: int, sent: int, failed: int, blocked: int, cancelled: bool) -> str:
    return owner_screen(
        "Broadcast finished" if not cancelled else "Broadcast cancelled",
        f"Attempted: {total}\nSent: {sent}\nFailed: {failed}\nBlocked: {blocked}",
        "Only users who started the bot receive broadcasts.",
    )
