from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def visual_label(text):
    """Use slightly heavier Unicode glyphs while preserving the existing button grid."""
    normal = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    bold = "𝗔𝗕𝗖𝗗𝗘𝗙𝗚𝗛𝗜𝗝𝗞𝗟𝗠𝗡𝗢𝗣𝗤𝗥𝗦𝗧𝗨𝗩𝗪𝗫𝗬𝗭𝗮𝗯𝗰𝗱𝗲𝗳𝗴𝗵𝗶𝗷𝗸𝗹𝗺𝗻𝗼𝗽𝗾𝗿𝘀𝘁𝘂𝘃𝘄𝘅𝘆𝘇"
    return text.translate(str.maketrans(normal, bold))


def b(text, data=None, url=None):
    # Keep every keyboard's existing row/column layout; only use slightly
    # heavier Unicode labels for a more prominent visual size.
    return InlineKeyboardButton(text=visual_label(text), callback_data=data, url=url)


def owner_main_keyboard():
    return kb([
        [b(visual_label("Strict Entry"), "owner_strict"), b(visual_label("Link Rotate"), "owner_link_rotate")],
        [b(visual_label("Hourly Post"), "owner_hourly_post"), b(visual_label("Join Request"), "owner_join_request")],
        [b(visual_label("Broadcast"), "owner_broadcast")],
        [b(visual_label("User Stats"), "owner_stats")],
    ])


def strict_entry_keyboard():
    return kb([
        [b(visual_label("Force Channels"), "owner_force"), b(visual_label("Main Channel"), "owner_main_channel")],
        [b(visual_label("Start Text"), "owner_instructions"), b(visual_label("Ending Text"), "owner_ending_text")],
        [b(visual_label("User Decline"), "owner_decline")],
        [b(visual_label("Back"), "owner_back")],
    ])


def back_keyboard(callback_data="owner_strict"):
    return kb([[b("Back", callback_data)]])


def force_sub_keyboard():
    return kb([
        [b(visual_label("Add Channel"), "force_add"), b(visual_label("Edit Channel"), "force_edit")],
        [b(visual_label("Remove Channel"), "force_remove"), b(visual_label("View Channels"), "force_view")],
        [b(visual_label("Back"), "owner_strict")],
    ])


def main_channel_keyboard():
    return kb([
        [b(visual_label("Set Main"), "main_channel_set"), b(visual_label("Remove Main"), "main_channel_remove")],
        [b(visual_label("View Main"), "main_channel_view")],
        [b(visual_label("Back"), "owner_strict")],
    ])


def broadcast_keyboard():
    return kb([
        [b(visual_label("New Broadcast"), "broadcast_start"), b(visual_label("Scheduled Post"), "broadcast_scheduled")],
        [b(visual_label("Post History"), "broadcast_history"), b(visual_label("Broadcast Stats"), "broadcast_stats")],
        [b(visual_label("Back"), "owner_back")],
    ])


def stats_keyboard():
    return kb([
        [b(visual_label("Overview"), "stats_overview"), b(visual_label("User Details"), "stats_users")],
        [b(visual_label("Growth Stats"), "stats_growth"), b(visual_label("Activity"), "stats_activity")],
        [b(visual_label("Back"), "owner_back")],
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


def instructions_keyboard():
    return kb([
        [b(visual_label("Edit Text"), "instructions_edit"), b(visual_label("View Text"), "instructions_view")],
        [b(visual_label("Back"), "owner_strict")],
    ])


def ending_text_keyboard():
    return kb([
        [b(visual_label("Edit Text"), "ending_edit"), b(visual_label("View Text"), "ending_view")],
        [b(visual_label("Back"), "owner_strict")],
    ])


def user_decline_keyboard():
    return kb([[b(visual_label("Decline User"), "decline_start")], [b(visual_label("Back"), "owner_strict")]])


def decline_confirm_keyboard():
    return kb([
        [b(visual_label("Confirm"), "decline_confirm"), b(visual_label("Cancel"), "decline_cancel")],
        [b(visual_label("Back"), "owner_decline")],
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


def user_join_keyboard(channels):
    buttons = [b(visual_label(f"JOIN {ch['position']}"), url=ch['invite_link']) for ch in channels]
    rows = []
    for i in range(0, len(buttons), 2):
        rows.append(buttons[i:i + 2])
    return kb(rows)


def main_join_keyboard(link):
    return kb([[b(visual_label("JOIN"), url=link)]])
