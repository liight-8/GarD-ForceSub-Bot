from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def b(text, data=None, url=None):
    return InlineKeyboardButton(text=text, callback_data=data, url=url)


def owner_main_keyboard():
    return kb([
        [b("Strict Entry", "owner_strict"), b("Link Rotate", "owner_link_rotate")],
        [b("Hourly Post", "owner_hourly_post"), b("Join Request", "owner_join_request")],
        [b("Broadcast", "owner_broadcast")],
        [b("User Stats", "owner_stats")],
    ])


def strict_entry_keyboard():
    return kb([
        [b("Force Channels", "owner_force"), b("Main Channel", "owner_main_channel")],
        [b("Start Text", "owner_instructions"), b("Ending Text", "owner_ending_text")],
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
        [b("Set Main", "main_channel_set"), b("Remove Main", "main_channel_remove")],
        [b("View Main", "main_channel_view")],
        [b("Back", "owner_strict")],
    ])


def broadcast_keyboard():
    return kb([[b("New Broadcast", "broadcast_start")], [b("Back", "owner_back")]])


def instructions_keyboard():
    return kb([
        [b("Edit Text", "instructions_edit"), b("View Text", "instructions_view")],
        [b("Back", "owner_strict")],
    ])


def ending_text_keyboard():
    return kb([
        [b("Edit Text", "ending_edit"), b("View Text", "ending_view")],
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


def user_join_keyboard(channels):
    buttons = [b(f"JOIN {ch['position']}", url=ch['invite_link']) for ch in channels]
    rows = []
    for i in range(0, len(buttons), 2):
        rows.append(buttons[i:i + 2])
    return kb(rows)


def main_join_keyboard(link):
    return kb([[b("JOIN", url=link)]])
