"""Restart/concurrency/ordering scenarios with fake Telegram and DB layers.

Locally aiogram may be unavailable (Android Python build); CI installs the
real requirements and runs these tests.
"""

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import aiogram  # noqa: F401
except Exception:  # Broken/incompatible local install (Android Python build).
    pytest.skip("aiogram runtime unavailable in this environment", allow_module_level=True)

import vault.db as db  # noqa: E402
from vault import replacement, rotation  # noqa: E402


class FakeBot:
    def __init__(self, fail_edit=False):
        self.calls = []
        self.fail_edit = fail_edit

    async def send_message(self, chat_id, text, reply_markup=None, **kwargs):
        self.calls.append(("send", chat_id, reply_markup))
        return SimpleNamespace(message_id=999, date=datetime.now(timezone.utc))

    async def delete_message(self, chat_id, message_id):
        self.calls.append(("delete", chat_id, message_id))

    async def edit_message_reply_markup(self, chat_id, message_id, reply_markup=None):
        if self.fail_edit:
            raise RuntimeError("temporarily unavailable")
        self.calls.append(("edit", chat_id, message_id, reply_markup))

    async def create_chat_invite_link(self, **kwargs):
        self.calls.append(("create", kwargs))
        return SimpleNamespace(invite_link="https://t.me/+NEW")

    async def revoke_chat_invite_link(self, **kwargs):
        self.calls.append(("revoke", kwargs))

    async def edit_message_text(self, **kwargs):
        self.calls.append(("edit_text", kwargs))

    async def edit_message_caption(self, **kwargs):
        self.calls.append(("edit_caption", kwargs))


def install_db(monkeypatch, post, mapping):
    state = {"post": dict(post), "mapping": dict(mapping), "statuses": [], "locks": []}

    async def get_post(pid):
        return dict(state["post"]) if state["post"] else None

    async def get_mapping(mid):
        return dict(state["mapping"])

    async def begin_rotation(mid, version, lease):
        return dict(state["mapping"])

    async def has_active_replacement(pid, except_op=""):
        return False

    async def create_replacement(op, pid, mid, kind, old, version, invite_version):
        return {
            "operation_id": op, "post_id": pid, "mapping_id": mid,
            "operation_type": kind, "old_message_id": old,
            "expected_post_version": version, "invite_link_version": invite_version,
            "retry_count": 0,
        }

    async def try_lock(key, owner, ttl):
        state["locks"].append((key, True))
        return True

    async def release_lock(key, owner):
        state["locks"].append((key, False))

    async def mark_replacement(op, status, **fields):
        state["statuses"].append(status)

    async def get_text(key):
        return "JOIN CHANNEL"

    async def execute(sql, *args):
        if sql.startswith("UPDATE pv_link_posts"):
            state["post"]["version"] += 1
            state["post"]["active_message_id"] = args[2]
        return "UPDATE 1"

    async def list_posts(mid, statuses):
        return [dict(state["post"])]

    async def set_pending_link(mid, link):
        state["mapping"]["pending_new_link"] = link

    async def abort_rotation(mid, version):
        state["aborted"] = True

    async def commit_rotation(mid, version, next_run):
        state["committed"] = True
        return {"id": mid}

    async def mark_post_status(pid, version, status):
        state["post"]["status"] = status

    async def notify(bot, text, **kwargs):
        state.setdefault("notifications", []).append(text)

    for name, fn in {
        "get_post": get_post, "get_mapping": get_mapping,
        "begin_rotation": begin_rotation,
        "has_active_replacement": has_active_replacement,
        "create_replacement": create_replacement, "try_lock": try_lock,
        "release_lock": release_lock, "mark_replacement": mark_replacement,
        "get_text": get_text, "execute": execute, "list_posts": list_posts,
        "set_pending_link": set_pending_link, "abort_rotation": abort_rotation,
        "commit_rotation": commit_rotation, "mark_post_status": mark_post_status,
        "supersede_alert_jobs": lambda *a, **k: asyncio.sleep(0),
    }.items():
        monkeypatch.setattr(db, name, fn)
    monkeypatch.setattr(replacement, "notify_owner", notify)
    monkeypatch.setattr(rotation, "notify_owner", notify)
    state["create_replacement_impl"] = create_replacement
    return state


def base_post(version=3):
    return {
        "id": 5, "mapping_id": 1, "destination_chat_id": 100,
        "active_message_id": 10, "content": {"type": "text", "text": "hello"},
        "media_type": "text", "owner_caption": "owner text", "alert_block": "ALERT",
        "version": version, "status": "active",
    }


def base_mapping():
    return {
        "id": 1, "source_chat_id": -100, "destination_chat_id": 100,
        "current_active_invite_link": "https://t.me/+OLD", "version": 2,
        "pending_new_link": None, "paused": False,
    }


def test_safety_refresh_sends_before_deleting_and_keeps_old_link(monkeypatch):
    state = install_db(monkeypatch, base_post(), base_mapping())
    bot = FakeBot()
    result = asyncio.run(replacement.start_replacement(bot, 5, "SAFETY_REFRESH"))
    kinds = [c[0] for c in bot.calls]
    assert result == "done"
    assert kinds == ["send", "delete"]
    assert bot.calls[0][2].inline_keyboard[0][0].url == "https://t.me/+OLD"
    assert bot.calls[1][2] == 10
    assert state["statuses"][-1] == "done"
    assert ("post:5", False) in state["locks"]


def test_replacement_refuses_stale_version_without_sending(monkeypatch):
    state = install_db(monkeypatch, base_post(), base_mapping())

    async def stale_create(*args, **kwargs):
        op = await state["create_replacement_impl"](*args, **kwargs)
        # Another worker advances the row after this operation was persisted.
        state["post"]["version"] = 9
        return op

    monkeypatch.setattr(db, "create_replacement", stale_create)
    bot = FakeBot()
    result = asyncio.run(replacement.start_replacement(bot, 5, "ALERT_REPOST"))
    assert result == "superseded"
    assert bot.calls == []
    assert "superseded" in state["statuses"]


def test_rotation_order_create_edit_then_revoke(monkeypatch):
    state = install_db(monkeypatch, base_post(), base_mapping())
    bot = FakeBot()
    result = asyncio.run(rotation.rotate_mapping(bot, 1))
    kinds = [c[0] for c in bot.calls]
    assert result == "done"
    assert kinds.index("create") < kinds.index("edit") < kinds.index("revoke")
    assert bot.calls[1][3].inline_keyboard[0][0].url == "https://t.me/+NEW"
    assert bot.calls[2][1]["invite_link"] == "https://t.me/+OLD"
    assert state.get("committed") is True


def test_failed_button_edit_never_revokes_old_link(monkeypatch):
    state = install_db(monkeypatch, base_post(), base_mapping())
    bot = FakeBot(fail_edit=True)
    result = asyncio.run(rotation.rotate_mapping(bot, 1))
    assert result == "deferred"
    assert not any(c[0] == "revoke" for c in bot.calls)
    assert state.get("aborted") is True
    assert "https://t.me/+NEW" == state["mapping"]["pending_new_link"]



def test_manual_reupload_uses_the_same_safe_replacement_pipeline(monkeypatch):
    state = install_db(monkeypatch, base_post(), base_mapping())
    bot = FakeBot()
    result = asyncio.run(replacement.start_replacement(bot, 5, "MANUAL_REUPLOAD"))

    assert result == "done"
    assert [call[0] for call in bot.calls] == ["send", "delete"]
    assert bot.calls[0][2].inline_keyboard[0][0].url == "https://t.me/+OLD"
    assert bot.calls[1][2] == 10
    assert state["post"]["active_message_id"] == 999


def test_alert_update_failure_notifies_owner(monkeypatch):
    from vault import alert

    class FailingAlertBot(FakeBot):
        async def edit_message_text(self, **kwargs):
            raise RuntimeError("temporary edit failure")

    notices = []

    async def fake_notify(bot, text, **kwargs):
        notices.append(text)
        return True

    monkeypatch.setattr(alert, "notify_owner", fake_notify)
    asyncio.run(alert._update_visible_alert(
        FailingAlertBot(), base_post(), "Updated alert text"
    ))

    assert len(notices) == 1
    assert "Text Alert update failed" in notices[0]
    assert "temporary edit failure" in notices[0]


def test_safe_delete_retry_failure_is_not_reported_as_success(monkeypatch):
    from vault import common

    class FakeRetryAfter(Exception):
        retry_after = 0

    class RetryThenFailBot:
        def __init__(self):
            self.calls = 0

        async def delete_message(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise FakeRetryAfter("rate limited")
            raise RuntimeError("delete still failing")

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(common, "TelegramRetryAfter", FakeRetryAfter)
    monkeypatch.setattr(common.asyncio, "sleep", no_sleep)
    bot = RetryThenFailBot()

    assert asyncio.run(common.safe_delete(bot, 100, 10)) is False
    assert bot.calls == 2


def test_mark_replacement_numbers_optional_fields_from_three(monkeypatch):
    captured = {}

    async def fake_execute(sql, *args):
        captured["sql"] = sql
        captured["args"] = args
        return "UPDATE 1"

    monkeypatch.setattr(db, "execute", fake_execute)
    started = datetime.now(timezone.utc)
    asyncio.run(db.mark_replacement(
        "operation-1", "running", started_at=started, retry_count=2
    ))

    assert "status = $2" in captured["sql"]
    assert "started_at = $3" in captured["sql"]
    assert "retry_count = $4" in captured["sql"]
    assert captured["args"] == ("operation-1", "running", started, 2)


def test_alert_refresh_edits_visible_text_post_immediately(monkeypatch):
    from vault import alert

    bot = FakeBot()
    post = base_post()
    asyncio.run(alert._update_visible_alert(bot, post, "New Post Alert — 3:46 PM"))

    assert len(bot.calls) == 1
    assert bot.calls[0][0] == "edit_text"
    assert bot.calls[0][1]["message_id"] == post["active_message_id"]
    assert "New Post Alert — 3:46 PM" in bot.calls[0][1]["text"]
