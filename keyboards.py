
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def b(text, data=None, url=None):
    return InlineKeyboardButton(
        text=text,
        callback_data=data,
        url=url
    )


def owner_main_keyboard():
    return kb([
        [b('Force Subscribe', 'owner_force')],
        [b('Main Channel', 'owner_main_channel')],
        [b('Broadcast', 'owner_broadcast')],
        [b('Edit Instructions', 'owner_instructions')],
        [b('User Statistics', 'owner_stats')]
    ])


def back_keyboard(callback_data='owner_back'):
    return kb([
        [b('<', callback_data)]
    ])


def force_sub_keyboard():
    return kb([
        [b('Add Channel', 'force_add')],
        [b('Edit Channel', 'force_edit')],
        [b('Remove Channel', 'force_remove')],
        [b('View Channels', 'force_view')],
        [b('<', 'owner_back')]
    ])


def main_channel_keyboard():
    return kb([
        [b('Add / Change Main Channel', 'main_channel_set')],
        [b('Remove Main Channel', 'main_channel_remove')],
        [b('View Main Channel', 'main_channel_view')],
        [b('<', 'owner_back')]
    ])


def broadcast_keyboard():
    return kb([
        [b('Start Broadcast', 'broadcast_start')],
        [b('<', 'owner_back')]
    ])


def instructions_keyboard():
    return kb([
        [b('Edit Instructions', 'instructions_edit')],
        [b('View Instructions', 'instructions_view')],
        [b('<', 'owner_back')]
    ])


def channel_select_keyboard(channels, action):
    rows = [
        [
            b(
                f"JOIN - {ch['position']} | {ch['channel_name']}",
                f"{action}:{ch['channel_id']}"
            )
        ]
        for ch in channels
    ]

    rows.append([b('<', 'owner_force')])
    return kb(rows)


def broadcast_confirm_keyboard():
    return kb([
        [
            b('Confirm', 'broadcast_confirm'),
            b('Cancel', 'broadcast_cancel')
        ]
    ])


def user_join_keyboard(channels):
    buttons = [
        b(f"JOIN - {i}", url=ch['invite_link'])
        for i, ch in enumerate(channels, 1)
    ]

    rows = []

    if len(buttons) == 1:
        rows = [[buttons[0]]]

    elif len(buttons) == 2:
        rows = [[buttons[0], buttons[1]]]

    elif len(buttons) == 3:
        rows = [
            [buttons[0], buttons[1]],
            [buttons[2]]
        ]

    elif len(buttons) == 4:
        rows = [
            [buttons[0], buttons[1]],
            [buttons[2], buttons[3]]
        ]

    return kb(rows)


def main_join_keyboard(link):
    return kb([
        [b('JOIN', url=link)]
    ])
