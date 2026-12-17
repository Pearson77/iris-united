"""Команда `/admin_help`: вызов администратора в переписку.

Проверяется всё, что она обещает: человек получает ответ, переписка помечается для
списка на сайте, администраторы получают личное сообщение со ссылкой. И то, что
недоступный users-service или ненастроенный адрес сайта не отменяют обращение.
"""

from types import SimpleNamespace

import pytest

from src.config import DEFAULT_PUBLIC_SITE_URL, LEGACY_PUBLIC_SITE_URL, Settings
from src.services.admin_help_service import (
    DIALOG_EVENT_TEXT,
    REPLY_MESSAGE,
    AdminHelpService,
)
from src.services.channels import CHANNEL_MAX, ChannelRegistry

SITE_URL = DEFAULT_PUBLIC_SITE_URL


class FakeClient:
    def __init__(self, name="max", failing=False):
        self.name = name
        self.messages = []
        self.failing = failing

    async def send_message(self, target, text, attachments=None, keyboard=None):
        if self.failing:
            raise RuntimeError(f"{self.name} unreachable")
        self.messages.append({"target": target, "text": text})
        return [{"message": {"body": {"mid": "m1"}}}]


class FakeDialogService:
    def __init__(self, dialog=None):
        self.calls = []
        self.dialog = dialog or SimpleNamespace(
            id=42, counterpart_name="Петров Пётр Петрович"
        )

    async def request_admin_help(self, *, channel, user_id, text):
        self.calls.append({"channel": channel, "user_id": user_id, "text": text})
        return self.dialog

    async def record_bot_reply(self, *, channel, user_id, text):
        return None


class FakeUsersClient:
    def __init__(self, recipients=None, failing=False):
        self.recipients = recipients if recipients is not None else []
        self.failing = failing
        self.requests = []

    async def resolve_audience(self, items, actor_id=None, *, system_context=False):
        if self.failing:
            raise RuntimeError("users-service unreachable")
        self.requests.append({"items": items, "system_context": system_context})
        return {"recipients": self.recipients}


def _admin(profile_id=1, max_user_id=None, telegram_user_id=None):
    return {
        "profile_id": profile_id,
        "max_user_id": max_user_id,
        "telegram_user_id": telegram_user_id,
    }


def _service(
    recipients=None,
    *,
    channel=CHANNEL_MAX,
    site_url=SITE_URL,
    users_failing=False,
    telegram=None,
    dialogs=None,
):
    max_client = FakeClient("max")
    channels = ChannelRegistry.build(max_client, telegram)
    users = FakeUsersClient(recipients, failing=users_failing)
    dialog_service = dialogs if dialogs is not None else FakeDialogService()
    service = AdminHelpService(
        channels.get(channel).client,
        users,
        channels,
        channel=channel,
        dialog_service=dialog_service,
        site_url=site_url,
    )
    return service, max_client, users, dialog_service


def test_public_site_url_defaults_to_the_production_portal():
    assert Settings(_env_file=None, PUBLIC_SITE_URL="  ").public_site_url == SITE_URL
    assert (
        Settings(_env_file=None, PUBLIC_SITE_URL=f"{SITE_URL}/").public_site_url
        == SITE_URL
    )
    assert (
        Settings(_env_file=None, PUBLIC_SITE_URL=LEGACY_PUBLIC_SITE_URL).public_site_url
        == SITE_URL
    )


@pytest.mark.asyncio
async def test_the_caller_gets_an_answer_and_the_dialog_is_flagged():
    service, client, _users, dialogs = _service()
    result = await service.handle_command(5)
    assert result["status"] == "ok"
    assert result["dialog_id"] == 42
    assert client.messages[0] == {"target": {"user_id": 5}, "text": REPLY_MESSAGE}
    assert dialogs.calls == [
        {"channel": CHANNEL_MAX, "user_id": 5, "text": DIALOG_EVENT_TEXT}
    ]


@pytest.mark.asyncio
async def test_administrators_get_a_link_to_the_dialog():
    service, client, users, _dialogs = _service([_admin(max_user_id=100)])
    result = await service.handle_command(5)
    assert result["notified"] == 1
    assert users.requests[0] == {
        "items": [{"type": "role", "codes": ["admin"]}],
        "system_context": True,
    }
    notification = client.messages[-1]
    assert notification["target"] == {"user_id": 100}
    assert "Петров Пётр Петрович" in notification["text"]
    assert f"{SITE_URL}/dialogs/42" in notification["text"]


@pytest.mark.asyncio
async def test_an_administrator_registered_in_telegram_is_notified_there():
    telegram = FakeClient("telegram")
    service, max_client, _users, _dialogs = _service(
        [_admin(telegram_user_id=200)], telegram=telegram
    )
    result = await service.handle_command(5)
    assert result["notified"] == 1
    assert telegram.messages[-1]["target"] == {"user_id": 200}
    # В MAX ушёл только ответ самому человеку.
    assert [m["target"] for m in max_client.messages] == [{"user_id": 5}]


@pytest.mark.asyncio
async def test_an_administrator_in_both_messengers_is_notified_once():
    telegram = FakeClient("telegram")
    service, max_client, _users, _dialogs = _service(
        [_admin(max_user_id=100, telegram_user_id=200)], telegram=telegram
    )
    result = await service.handle_command(5)
    assert result["notified"] == 1
    assert len([m for m in max_client.messages if m["target"] == {"user_id": 100}]) == 1
    assert telegram.messages == []


@pytest.mark.asyncio
async def test_an_administrator_without_a_messenger_is_skipped():
    service, _client, _users, _dialogs = _service(
        [_admin(profile_id=1), _admin(profile_id=2, max_user_id=100)]
    )
    result = await service.handle_command(5)
    assert result["notified"] == 1


@pytest.mark.asyncio
async def test_a_silent_users_service_still_answers_the_caller():
    service, client, _users, dialogs = _service(users_failing=True)
    result = await service.handle_command(5)
    assert result["status"] == "ok"
    assert result["notified"] == 0
    assert client.messages == [{"target": {"user_id": 5}, "text": REPLY_MESSAGE}]
    # Обращение не потеряно: на сайте оно видно.
    assert dialogs.calls


@pytest.mark.asyncio
async def test_a_failing_messenger_does_not_break_the_rest():
    telegram = FakeClient("telegram", failing=True)
    service, max_client, _users, _dialogs = _service(
        [_admin(profile_id=1, telegram_user_id=200), _admin(profile_id=2, max_user_id=100)],
        telegram=telegram,
    )
    result = await service.handle_command(5)
    assert result["notified"] == 1
    assert max_client.messages[-1]["target"] == {"user_id": 100}


@pytest.mark.asyncio
async def test_an_empty_site_url_falls_back_to_the_production_dialog_link():
    service, client, _users, _dialogs = _service([_admin(max_user_id=100)], site_url="")
    await service.handle_command(5)
    text = client.messages[-1]["text"]
    assert "Петров Пётр Петрович" in text
    assert f"{SITE_URL}/dialogs/42" in text


@pytest.mark.asyncio
async def test_a_dialog_that_could_not_be_flagged_still_notifies():
    class FailingDialogs(FakeDialogService):
        async def request_admin_help(self, **kwargs):
            raise RuntimeError("database is down")

    service, client, _users, _dialogs = _service(
        [_admin(max_user_id=100)], dialogs=FailingDialogs()
    )
    result = await service.handle_command(5)
    assert result["dialog_id"] is None
    assert result["notified"] == 1
    assert "http" not in client.messages[-1]["text"]
