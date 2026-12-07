import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from keyboards import owner_main_keyboard, stats_keyboard
from link_rotate import link_rotate_home_keyboard


def labels(markup):
    return [
        button.text
        for row in markup.inline_keyboard
        for button in row
    ]


def test_personal_owner_menu_has_no_new_user_management():
    menu = labels(owner_main_keyboard())
    assert menu == [
        "Strict Entry", "Link Rotate",
        "Hourly Post", "Request Approval",
        "Broadcast", "Statistics",
    ]
    assert "New User" not in menu
    assert "Add New User" not in menu


def test_all_users_is_only_inside_statistics():
    assert "All Users" not in labels(owner_main_keyboard())
    assert "All Users" in labels(stats_keyboard())


def test_notify_control_is_available_in_link_rotate_only():
    assert "Notify" in labels(link_rotate_home_keyboard())
    assert "Notify" not in labels(owner_main_keyboard())
    assert "Notify" not in labels(stats_keyboard())
