import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from keyboards import broadcast_keyboard, owner_main_keyboard
from owner_config import SECOND_PERSONAL_OWNER_ID, parse_owner_ids


def labels(markup):
    return [
        button.text
        for row in markup.inline_keyboard
        for button in row
    ]


def source(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_both_personal_owner_ids_share_equal_access_by_default():
    owners = parse_owner_ids(111, "", (SECOND_PERSONAL_OWNER_ID,))
    assert owners == {111, SECOND_PERSONAL_OWNER_ID}
    assert len(owners) == 2


def test_owner_ids_env_can_define_equal_owners():
    owners = parse_owner_ids(111, "222, 333", (SECOND_PERSONAL_OWNER_ID,))
    assert owners == {111, 222, 333}
    assert SECOND_PERSONAL_OWNER_ID not in owners


def test_invalid_owner_id_is_rejected():
    try:
        parse_owner_ids(111, "abc", (222,))
    except ValueError:
        return
    raise AssertionError("Invalid OWNER_IDS value was accepted")


def test_broadcast_panel_exposes_all_broadcast_tools():
    panel = labels(broadcast_keyboard())
    for label in ("New Broadcast", "Scheduled Post", "Post History", "Broadcast Stats"):
        assert label in panel
    assert labels(owner_main_keyboard())[4] == "Broadcast"


def test_owner_broadcast_menu_uses_full_broadcast_panel():
    main = source("main.py")
    assert 'elif key == "owner_broadcast"' in main
    assert '        markup = broadcast_keyboard()\n' in main


def test_scheduled_broadcast_worker_is_started_and_stopped():
    main = source("main.py")
    assert "from management_features import feature_router, scheduled_broadcast_worker" in main
    assert "asyncio.create_task(scheduled_broadcast_worker(bot))" in main
    assert "scheduled_task.cancel()" in main


def test_scheduled_broadcast_handlers_are_enabled():
    features = source("management_features.py")
    assert "Use the Main Owner Broadcast panel." not in features
    assert "db.claim_scheduled_post_recipients" in features
    assert "db.mark_user_blocked_for_all(user_id)" in features


def test_all_routers_receive_equal_owner_ids():
    main = source("main.py")
    for router in (
        "feature_router",
        "request_approval_router",
        "hourly_post_router",
        "link_rotate_router",
    ):
        assert f"{router}(bot, OWNER_ID, OWNER_IDS)" in main


def test_harmless_edit_errors_are_filtered():
    main = source("main.py")
    assert "class HarmlessEditErrorFilter(Filter)" in main
    assert "@dp.errors(HarmlessEditErrorFilter())" in main


def test_render_service_name_matches_keepalive_url():
    render = source("render.yaml")
    workflow = source(".github/workflows/main.yml")
    assert "name: gard-forcesub-bot" in render
    assert "gard-forcesub-bot.onrender.com/health" in workflow
    assert "gard-force-sub-bot.onrender.com" not in workflow


def test_ci_checks_main_pushes():
    workflow = source(".github/workflows/validate-features.yml")
    assert "push:" in workflow
    assert "      - main\n" in workflow
