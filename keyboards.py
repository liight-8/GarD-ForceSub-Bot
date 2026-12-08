from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def b(text, data=None, url=None):
    return InlineKeyboardButton(text=text, callback_data=data, url=url)


def owner_main_keyboard():
    return kb([
        [b("Strict Entry", "owner_strict"), b("Link Rotate", "owner_link_rotate")],
        [b("Hourly Post", "hp:home"), b("Request Approval", "owner_join_request")],
        [b("Broadcast", "owner_broadcast")],
        [b("Statistics", "owner_stats")],
    ])


def strict_entry_keyboard():
    return kb([
        [b("Backup Channel", "owner_force"), b("Target Channel", "owner_main_channel")],
        [b("Intro", "owner_instructions"), b("Outro", "owner_ending_text")],
        [b("User Decline", "owner_decline")],
        [b("Back", "owner_back")],
    ])


def back_keyboard(callback_data="owner_strict"):
    return kb([[b("Back", callback_data)]])


def force_sub_keyboard():
    return kb([
        [b("Add Channel", "force_add"), b("Edit Channel", "force_edit")],
        [b("Remove Channel", "force_remove"), b("View Channels", "force_view")],
        [b("Back", "owner_strict")],
    ])


def main_channel_keyboard():
    return kb([
        [b("Add Channel", "target_add"), b("Edit Channel", "target_edit")],
        [b("Remove Channel", "target_remove"), b("View Channels", "target_view")],
        [b("Back", "owner_strict")],
    ])


def broadcast_keyboard():
    return kb([
        [b("New Broadcast", "broadcast_start"), b("Scheduled Post", "broadcast_scheduled")],
        [b("Post History", "broadcast_history"), b("Broadcast Stats", "broadcast_stats")],
        [b("Back", "owner_back")],
    ])


def stats_keyboard():
    return kb([
        [b("Overview", "stats_overview"), b("User Details", "stats_users")],
        [b("Growth Stats", "stats_growth"), b("Activity", "stats_activity")],
        [b("All Users", "stats_all_users")],
        [b("Back", "owner_back")],
    ])


def users_page_keyboard(users, page, pages):
    rows = []
    for user in users:
        label = str(user["user_id"])
        rows.append([b(label, f"stats_profile:{user['user_id']}")])
    nav = []
    if page > 1:
        nav.append(b("Prev", f"stats_page:{page-1}"))
    if page < pages:
        nav.append(b("Next", f"stats_page:{page+1}"))
    if nav:
        rows.append(nav)
    rows.append([b("Search ID", "stats_search"), b("Back", "owner_stats")])
    return kb(rows)


def profile_keyboard():
    return kb([[b("Back", "stats_users")]])


def growth_keyboard():
    return kb([
        [b("Daily", "stats_growth:day"), b("Weekly", "stats_growth:week")],
        [b("Monthly", "stats_growth:month")],
        [b("Back", "owner_stats")],
    ])


def broadcast_history_keyboard(posts):
    rows = []
    for post in posts:
        rows.append([b(f"#{post['id']} {post['sent_at'].strftime('%d %b')}", f"broadcast_history:{post['id']}")])
    rows.append([b("Back", "owner_broadcast")])
    return kb(rows)


def scheduled_posts_keyboard(posts):
    rows = [[b("New Schedule", "broadcast_schedule_new")]]
    for post in posts:
        rows.append([b(f"Cancel #{post['id']}", f"broadcast_cancel:{post['id']}")])
    rows.append([b("Back", "owner_broadcast")])
    return kb(rows)


def intro_options_keyboard():
    return kb([
        [b("No Channel Intro", "owner_no_channel_intro")],
        [b("Channel Instructions", "owner_channel_instructions")],
        [b("Back", "owner_strict")],
    ])


def instructions_keyboard():
    return kb([
        [b("Set Text", "instructions_edit"), b("View Text", "instructions_view")],
        [b("Back", "owner_instructions")],
    ])


def channel_instructions_keyboard():
    return kb([
        [b("Set Text", "channel_instructions_edit"), b("View Text", "channel_instructions_view")],
        [b("Back", "owner_instructions")],
    ])


def ending_text_keyboard():
    return kb([
        [b("Set Text", "ending_edit"), b("View Text", "ending_view")],
        [b("Back", "owner_strict")],
    ])


def user_decline_keyboard():
    return kb([[b("Decline User", "decline_start")], [b("Back", "owner_strict")]])


def decline_confirm_keyboard():
    return kb([
        [b("Confirm", "decline_confirm"), b("Cancel", "decline_cancel")],
        [b("Back", "owner_decline")],
    ])


def channel_select_keyboard(channels, action):
    rows = []
    for ch in channels:
        label = f"JOIN {ch['position']}"
        rows.append([b(label, f"{action}:{ch['channel_id']}")])
    rows.append([b("Back", "owner_decline") if action.startswith("decline") else b("Back", "owner_force")])
    return kb(rows)


def broadcast_confirm_keyboard():
    return kb([[b("Confirm", "broadcast_confirm"), b("Cancel", "broadcast_cancel")]])


def user_join_keyboard(channels, completed_channel_ids=None, main_link=None):
    completed_channel_ids = set(completed_channel_ids or [])
    buttons = []
    for channel in channels:
        if channel["channel_id"] in completed_channel_ids:
            buttons.append(b("DONE", data="force_done"))
        else:
            buttons.append(b(f"JOIN {channel['position']}", url=channel["invite_link"]))

    rows = []
    for i in range(0, len(buttons), 2):
        rows.append(buttons[i:i + 2])
    if main_link:
        rows.append([b("JOIN", url=main_link)])
    return kb(rows)


def main_join_keyboard(link):
    return kb([[b("JOIN", url=link)]])
