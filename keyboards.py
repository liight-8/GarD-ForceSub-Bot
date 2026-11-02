
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton


def owner_main_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Force Subscribe",
                    callback_data="owner_force"
                )
            ],
            [
                InlineKeyboardButton(
                    text="Main Channel",
                    callback_data="owner_main_channel"
                )
            ],
            [
                InlineKeyboardButton(
                    text="Broadcast",
                    callback_data="owner_broadcast"
                )
            ],
            [
                InlineKeyboardButton(
                    text="Edit Instructions",
                    callback_data="owner_instructions"
                )
            ],
            [
                InlineKeyboardButton(
                    text="User Statistics",
                    callback_data="owner_stats"
                )
            ]
        ]
    )


def back_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="<",
                    callback_data="owner_back"
                )
            ]
        ]
    )

def force_sub_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Add Channel",
                    callback_data="force_add"
                )
            ],
            [
                InlineKeyboardButton(
                    text="Edit Channel",
                    callback_data="force_edit"
                )
            ],
            [
                InlineKeyboardButton(
                    text="Remove Channel",
                    callback_data="force_remove"
                )
            ],
            [
                InlineKeyboardButton(
                    text="View Channels",
                    callback_data="force_view"
                )
            ],
            [
                InlineKeyboardButton(
                    text="<",
                    callback_data="owner_back"
                )
            ]
        ]
    )

def channel_select_keyboard(channels, action):
    buttons = []

    for channel in channels:
        buttons.append([
            InlineKeyboardButton(
                text=f"JOIN - {channel['position']} | {channel['channel_name']}",
                callback_data=f"{action}:{channel['channel_id']}"
            )
        ])

    buttons.append([
        InlineKeyboardButton(
            text="<",
            callback_data="owner_force"
        )
    ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)
