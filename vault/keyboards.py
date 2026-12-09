"""Inline keyboards: approved labels and compact callback payloads."""

from __future__ import annotations

import json
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, KeyboardButtonRequestChat, ReplyKeyboardMarkup


def button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def url_button(text: str, url: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, url=url)


def markup(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def back(target: str = "pv:home") -> InlineKeyboardMarkup:
    return markup([[button("Back", target)]])


def owner_main_keyboard() -> InlineKeyboardMarkup:
    return markup([
        [button("Link Rotate", "pv:lr:home"), button("Strict Entry", "pv:se:home")],
        [button("Request Approval", "pv:ra:home")],
        [button("Statistics", "pv:st:home")],
        [button("Broadcast", "pv:bc:home")],
    ])


def link_rotate_home_keyboard() -> InlineKeyboardMarkup:
    return markup([
        [button("Mappings", "pv:lr:mappings"), button("Channels", "pv:lr:channels")],
        [button("Select Channel", "pv:lr:newpost"), button("Re-upload", "pv:lr:reupload")],
        [button("Interval", "pv:lr:interval"), button("Alert Text", "pv:lr:alert")],
        [button("Back", "pv:home")],
    ])


def link_rotate_channels_keyboard(source_count: int, destination_count: int) -> InlineKeyboardMarkup:
    return markup([
        [button(f"Sources ({source_count})", "pv:lr:channels:source"),
         button(f"Destinations ({destination_count})", "pv:lr:channels:destination")],
        [button("Back", "pv:lr:home")],
    ])


def link_rotate_channel_list_keyboard(channels: list[dict], section: str) -> InlineKeyboardMarkup:
    rows = []
    for channel in channels:
        title = (channel.get("title") or str(channel["chat_id"]))[:32]
        rows.append([
            button(f"{title} · {channel['chat_id']}", f"pv:lr:channel:{section}:{channel['chat_id']}"),
            button("Remove", f"pv:ch:remove:link_rotate:{section}:{channel['chat_id']}"),
        ])
    if not channels:
        rows.append([button("No channels added", f"pv:lr:channels:{section}")])
    rows.append([button("Back", "pv:lr:channels")])
    return markup(rows)


def mappings_keyboard(mappings: list[dict]) -> InlineKeyboardMarkup:
    rows = [[button(f"Route #{m['id']}", f"pv:lr:map:{m['id']}")] for m in mappings]
    rows.append([button("Add Source", "pv:ch:add:link_rotate:source"), button("Add Destination", "pv:ch:add:link_rotate:destination")])
    rows.append([button("Back", "pv:lr:home")])
    return markup(rows)


_INTERVAL_ROWS = [(60, "1m"), (7200, "2h"), (14400, "4h"), (21600, "6h"), (28800, "8h"), (36000, "10h"), (43200, "12h"), (86400, "24h")]


def mapping_keyboard(m: dict) -> InlineKeyboardMarkup:
    rows = [[
        button("Start" if m["paused"] else "Pause", f"pv:lr:pause:{m['id']}:{0 if m['paused'] else 1}"),
        button("Rotate Now", f"pv:lr:rotate:{m['id']}"),
    ]]
    rows.append([button("Back", "pv:lr:mappings")])
    return markup(rows)


def global_interval_keyboard(current: int) -> InlineKeyboardMarkup:
    labels = {60: "1m", 7200: "2h", 14400: "4h", 21600: "6h",
              28800: "8h", 36000: "10h", 43200: "12h", 86400: "24h"}
    values = [60, 7200, 14400, 21600, 28800, 36000, 43200, 86400]
    rows = []
    for index in range(0, len(values), 4):
        rows.append([
            button(labels[seconds] + (" ✓" if seconds == current else ""), f"pv:lr:global_int:{seconds}")
            for seconds in values[index:index + 4]
        ])
    rows.append([button("Back", "pv:lr:home")])
    return markup(rows)


def new_post_select_keyboard() -> InlineKeyboardMarkup:
    return markup([
        [button("Select Channel", "pv:lr:selectdest")],
        [button("Cancel", "pv:lr:home")],
    ])


def publish_mapping_choice_keyboard(mappings: list[dict], channels: dict[int, dict]) -> InlineKeyboardMarkup:
    rows = []
    for item in mappings:
        destination = channels.get(item["destination_chat_id"]) or {}
        source = channels.get(item["source_chat_id"]) or {}
        dest_name = (destination.get("title") or str(item["destination_chat_id"]))[:18]
        source_name = (source.get("title") or str(item["source_chat_id"]))[:18]
        rows.append([button(f"{dest_name} ← {source_name}", f"pv:lr:destmap:{item['id']}")])
    rows.append([button("Cancel", "pv:lr:home")])
    return markup(rows)


def publish_action_keyboard(mapping_id: int) -> InlineKeyboardMarkup:
    return markup([
        [button("New Post", f"pv:lr:postnew:{mapping_id}")],
        [button("Delete Post", f"pv:lr:postdelete:{mapping_id}")],
        [button("Cancel", "pv:lr:home")],
    ])


def delete_posts_keyboard(posts: list[dict], mapping_id: int) -> InlineKeyboardMarkup:
    rows = []
    for post in posts:
        rows.append([button(
            f"Delete Post #{post['id']}",
            f"pv:lr:deletepick:{post['id']}",
        )])
    rows.append([button("Back", f"pv:lr:destmap:{mapping_id}")])
    return markup(rows)


def reupload_channel_keyboard(channels: list[dict]) -> InlineKeyboardMarkup:
    rows = [
        [button(
            (channel.get("title") or str(channel["chat_id"]))[:32],
            f"pv:lr:reupload:channel:{channel['chat_id']}",
        )]
        for channel in channels
    ]
    rows.append([button("Back", "pv:lr:home")])
    return markup(rows)


def _reupload_post_label(post: dict) -> str:
    content = post.get("content") or {}
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except (TypeError, ValueError):
            content = {}
    content = content if isinstance(content, dict) else {}
    preview = post.get("owner_caption") or content.get("text") or content.get("caption") or ""
    preview = " ".join(str(preview).split())
    media = str(post.get("media_type") or content.get("type") or "post").upper()
    if preview:
        preview = preview[:34] + ("…" if len(preview) > 34 else "")
        return f"#{post['id']} · {media} · {preview}"
    published = str(post.get("published_at") or "")[:10]
    return f"#{post['id']} · {media} · {published or 'No caption'}"


def reupload_posts_keyboard(posts: list[dict], channel_id: int) -> InlineKeyboardMarkup:
    rows = [
        [button(
            _reupload_post_label(post),
            f"pv:lr:reupload:post:{post['id']}",
        )]
        for post in posts
    ]
    rows.append([button("Back", f"pv:lr:reupload:channel:{channel_id}")])
    return markup(rows)


def interval_grid(mapping_id: int) -> InlineKeyboardMarkup:
    rows = [[button(label, f"pv:lr:int:{mapping_id}:{seconds}") for seconds, label in _INTERVAL_ROWS[:4]],
            [button(label, f"pv:lr:int:{mapping_id}:{seconds}") for seconds, label in _INTERVAL_ROWS[4:]]]
    rows.append([button("Back", f"pv:lr:map:{mapping_id}")])
    return markup(rows)


def confirm_keyboard(yes: str, no: str = "pv:home") -> InlineKeyboardMarkup:
    return markup([[button("Confirm", yes), button("Cancel", no)]])


def destination_choice_keyboard(destinations: list[dict], mapping_id: int) -> InlineKeyboardMarkup:
    rows = [[button(d["title"] or str(d["chat_id"]), f"pv:lr:dest:{mapping_id}:{d['chat_id']}")] for d in destinations]
    rows.append([button("Cancel", "pv:lr:home")])
    return markup(rows)


def cap_decision_keyboard(mapping_id: int) -> InlineKeyboardMarkup:
    return markup([
        [button("Cancel New Post", "pv:lr:home")],
        [button("Retire Existing", f"pv:lr:caplist:{mapping_id}")],
    ])


def retire_list_keyboard(posts: list[dict], mapping_id: int) -> InlineKeyboardMarkup:
    rows = [[button(f"Post #{p['id']} ({p['active_message_id']})", f"pv:lr:retire:{mapping_id}:{p['id']}")] for p in posts]
    rows.append([button("Cancel", "pv:lr:home")])
    return markup(rows)


def alert_keyboard() -> InlineKeyboardMarkup:
    # Use the shared text editor flow (Edit / Preview / Reset) so these buttons
    # work exactly like other editable texts.
    return markup([
        [button("Edit", "pv:txt:edit:link_rotate:alert_template"),
         button("Preview", "pv:txt:preview:link_rotate:alert_template")],
        [button("Button Text", "pv:txt:edit:link_rotate:join_button_label")],
        [button("Reset to Default", "pv:txt:reset:link_rotate:alert_template")],
        [button("Back", "pv:lr:home")],
    ])


def strict_entry_home_keyboard() -> InlineKeyboardMarkup:
    return markup([
        [button("Backup", "pv:ch:add:strict_entry:backup"), button("Target", "pv:ch:add:strict_entry:target")],
        [button("View", "pv:se:view"), button("Remove", "pv:se:remove")],
        [button("Backup Link Type", "pv:se:linkmode")],
        [button("Texts", "pv:se:texts")],
        [button("Back", "pv:home")],
    ])


def section_keyboard(feature: str) -> InlineKeyboardMarkup:
    if feature == "strict_entry":
        return markup([
            [button("Backup", "pv:ch:add:strict_entry:backup"), button("Target", "pv:ch:add:strict_entry:target")],
        ])
    return markup([[button("Continue", f"pv:ch:add:{feature}:default")]])


FEATURE_HOME = {
    "link_rotate": "pv:lr:home",
    "strict_entry": "pv:se:home",
    "request_approval": "pv:ra:home",
}


def feature_back(feature: str) -> InlineKeyboardMarkup:
    return back(FEATURE_HOME.get(feature, "pv:home"))


def channel_remove_keyboard(feature: str, channels: list[dict]) -> InlineKeyboardMarkup:
    rows = [[button(c["title"] or str(c["chat_id"]), f"pv:ch:remove:{feature}:{c['chat_id']}")] for c in channels]
    rows.append([button("Back", FEATURE_HOME.get(feature, "pv:home"))])
    return markup(rows)


def channel_picker(request_id: int, label: str = "Choose Channel") -> ReplyKeyboardMarkup:
    """Telegram channel picker (KeyboardButtonRequestChat) with an escape route."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(
                text=label,
                request_chat=KeyboardButtonRequestChat(
                    request_id=request_id,
                    chat_is_channel=True,
                    bot_is_member=True,
                ),
            )],
            [KeyboardButton(text="⬅ Back")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def texts_keyboard(feature: str, keys: list[str]) -> InlineKeyboardMarkup:
    labels = {"strict_context": "Backup Instructions", "strict_target_context": "Target Instructions"}
    rows = [[button(labels.get(key, key.replace("_", " ").title()), f"pv:txt:{feature}:{key}")] for key in keys]
    rows.append([button("Back", FEATURE_HOME.get(feature, "pv:home"))])
    return markup(rows)


def text_editor_keyboard(feature: str, key: str) -> InlineKeyboardMarkup:
    return markup([
        [button("Edit", f"pv:txt:edit:{feature}:{key}"), button("Preview", f"pv:txt:preview:{feature}:{key}")],
        [button("Reset to Default", f"pv:txt:reset:{feature}:{key}")],
        [button("Back", f"pv:txt:back:{feature}")],
    ])


def request_approval_home_keyboard() -> InlineKeyboardMarkup:
    return markup([
        [button("Add Channel", "pv:ch:add:request_approval:default"), button("View", "pv:ra:view")],
        [button("Remove", "pv:ra:remove"), button("Welcome Text", "pv:ra:texts")],
        [button("Back", "pv:home")],
    ])


def statistics_keyboard(page: int, total_pages: int) -> InlineKeyboardMarkup:
    rows = []
    if page > 1:
        rows.append([button("Previous", f"pv:st:users:{page-1}")])
    if page < total_pages:
        rows.append([button("Next", f"pv:st:users:{page+1}")])
    rows.extend([
        [button("View Users", "pv:st:users:1")],
        [button("Search", "pv:st:search"), button("CSV", "pv:st:csv")],
        [button("Back", "pv:home")],
    ])
    return markup(rows)


def user_rows_keyboard(rows: list[dict], page: int, pages: int = 1) -> InlineKeyboardMarkup:
    rows_kb = [[button(f"{r['first_name'] or 'User'} · {r['user_id']}", f"pv:st:user:{r['user_id']}:{page}")] for r in rows]
    nav = []
    if page > 1:
        nav.append(button("Previous", f"pv:st:users:{page-1}"))
    if page < pages:
        nav.append(button("Next", f"pv:st:users:{page+1}"))
    if nav:
        rows_kb.append(nav)
    rows_kb.append([button("Back", "pv:st:home")])
    return markup(rows_kb)


def profile_keyboard(user_id: int, page: int) -> InlineKeyboardMarkup:
    return markup([
        [url_button("Open Profile", f"tg://user?id={user_id}")],
        [button("Back", f"pv:st:users:{page}")],
    ])


def broadcast_home_keyboard() -> InlineKeyboardMarkup:
    return markup([
        [button("New Broadcast", "pv:bc:new"), button("Status", "pv:bc:status")],
        [button("History", "pv:bc:history")],
        [button("Back", "pv:home")],
    ])


def broadcast_confirm_keyboard() -> InlineKeyboardMarkup:
    return markup([[button("Confirm", "pv:bc:confirm"), button("Cancel", "pv:bc:cancel")]])


def cancel_keyboard(data: str = "pv:bc:cancel") -> InlineKeyboardMarkup:
    return markup([[button("Cancel", data)]])


def strict_backup_link_mode_keyboard(mode: str) -> InlineKeyboardMarkup:
    direct = mode != "request"
    return markup([
        [button("Direct Invite ✓" if direct else "Direct Invite", "pv:se:linkmode:set:direct")],
        [button("Join Request ✓" if not direct else "Join Request", "pv:se:linkmode:set:request")],
        [button("Back", "pv:se:home")],
    ])


def strict_user_keyboard(
    backups: list[dict],
    targets: list[dict],
    done: dict[int, bool],
    backup_link_mode: str = "direct",
    backup_request_links: dict[int, str] | None = None,
    target_links: dict[int, str] | None = None,
) -> InlineKeyboardMarkup:
    rows = []
    backup_request_links = backup_request_links or {}
    target_links = target_links or {}
    backups_complete = bool(backups) and all(done.get(c["chat_id"], False) for c in backups)

    # Once every Backup condition is satisfied, show only Target links.
    # Do not leave completed Backup marker rows on the unlocked screen.
    if not backups_complete:
        for channel in backups:
            chat_id = channel["chat_id"]
            if done.get(chat_id):
                if len(backups) > 1 or backup_link_mode == "request":
                    rows.append([button("✦", "pv:se:tick")])
            elif backup_link_mode == "request" and backup_request_links.get(chat_id):
                rows.append([url_button("JOIN", backup_request_links[chat_id])])
            elif channel.get("public_link") and backup_link_mode != "request":
                rows.append([url_button("JOIN", channel["public_link"])])
            else:
                rows.append([button("JOIN", f"pv:se:backup:{chat_id}")])

    if targets and (not backups or backups_complete):
        for channel in targets:
            url = channel.get("public_link") or target_links.get(channel["chat_id"])
            if url:
                rows.append([url_button("JOIN", url)])
    return markup(rows)

def feature_add_offer(feature: str, chat_id: int, section: str | None = None) -> InlineKeyboardMarkup:
    data = f"pv:ch:offer:{feature}:{section}:{chat_id}" if section else f"pv:ch:offer:{feature}:{chat_id}"
    return markup([[button("Add to feature", data), button("Ignore", "pv:ch:ignore")]])


def remove_confirm_keyboard(feature: str, chat_id: int, section: str | None = None) -> InlineKeyboardMarkup:
    yes = (
        f"pv:ch:remove_confirm:{feature}:{section}:{chat_id}"
        if section else f"pv:ch:remove_confirm:{feature}:{chat_id}"
    )
    no = f"pv:lr:channels:{section}" if feature == "link_rotate" and section else FEATURE_HOME.get(feature, "pv:home")
    return confirm_keyboard(yes, no)
