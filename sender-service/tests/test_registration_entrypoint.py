
from types import SimpleNamespace

import pytest

from src.api.routers.internal import (
    BOT_COMMAND_CAPABILITIES,
    HELP_MESSAGE,
    BotCommandEvent,
    BotStartedEvent,
    capabilities,
    handle_bot_command,
    handle_bot_started,
    handle_report_bot_command,
    handle_user_bot_command,
)
from src.config import Settings
from src.services.admin_help_service import REPLY_MESSAGE
from src.services.channels import CHANNEL_MAX, CHANNEL_TELEGRAM
from src.services.login_state import LoginStateStore


class FakeClient:
    def __init__(self, name="max"):
        self.name = name
        self.messages = []

    async def send_message(self, target, text, attachments=None, keyboard=None):
        self.messages.append({"target": target, "text": text, "keyboard": keyboard})
        return [{"message": {"body": {"mid": "m1"}}}]


def _payloads(message):
    buttons = message["keyboard"][0]["payload"]["buttons"]
    return [b["payload"] for row in buttons for b in row]


class FakeUsersClient:
    def __init__(self, bound_profile=None, admins=None, invite_result=None):
        self.bound_profile = bound_profile
        self.admins = admins if admins is not None else []
        self.invite_result = invite_result
        self.invite_calls = []

    async def get_profile_by_messenger(self, user_id, *, channel=CHANNEL_MAX):
        return self.bound_profile

    async def login_redeem_invite(self, token, user_id, *, channel=CHANNEL_MAX):
        self.invite_calls.append((token, user_id, channel))
        return self.invite_result or {"status": "not_found"}

    async def resolve_audience(self, items, actor_id=None, *, system_context=False):
        return {"recipients": self.admins}


class FakeDialogService:
    """Лента диалога: команде важно, что реплика в неё попала, а не как именно."""

    def __init__(self):
        self.replies = []
        self.admin_help = []

    async def record_bot_reply(self, *, channel, user_id, text):
        self.replies.append({"channel": channel, "user_id": user_id, "text": text})

    async def record_inbound(self, **kwargs):
        return None

    async def request_admin_help(self, *, channel, user_id, text):
        self.admin_help.append({"channel": channel, "user_id": user_id})
        return SimpleNamespace(id=42, counterpart_name="Петров Пётр Петрович")


async def _command(request, command, *, channel=CHANNEL_MAX, user_id=5, dialogs=None):
    return await handle_bot_command(
        request,
        BotCommandEvent(
            command=command,
            target={"user_id": user_id},
            user_id=user_id,
            channel=channel,
        ),
        report_bot=None,
        dialogs=dialogs if dialogs is not None else FakeDialogService(),
        settings=Settings(
            DATABASE_URL="sqlite+aiosqlite:///:memory:",
            TASKIQ_BROKER_URL="memory://",
            PUBLIC_SITE_URL="https://irip24.ru",
        ),
        # Заявки здесь ни при чём: у обработчиков, вызванных напрямую, значения
        # зависимостей не подставляются, и `None` -- это «сервис не подключён».
        requests=None,
    )


def _request(*, telegram_client=None, users_client=None, login_state=None):
    max_client = FakeClient("max")
    state = SimpleNamespace(
        max_client=max_client,
        telegram_client=telegram_client,
        users_client=users_client or FakeUsersClient(),
        login_state=login_state or LoginStateStore(None),
    )
    return SimpleNamespace(app=SimpleNamespace(state=state)), max_client, state


@pytest.mark.asyncio
async def test_capabilities_advertise_the_complete_registration_contract():
    assert await capabilities() == BOT_COMMAND_CAPABILITIES == {
        "user_bot_commands": True,
        "student_registration": True,
        "student_survey": True,
        "registration_invites": True,
        "student_registration_requests": True,
        "chat_events": True,
    }


@pytest.mark.asyncio
async def test_bot_started_opens_the_registration_dialog():
    request, client, state = _request()
    result = await handle_bot_started(
        request, BotStartedEvent(user={"user_id": 5}), requests=None
    )
    assert result["status"] == "ok"
    assert client.messages[-1]["target"] == {"user_id": 5}
    assert client.messages[0]["text"].startswith("Здравствуйте! Бот ИРИС")
    # Сначала кнопки роли: ФИО бот ждёт только после выбора.
    assert _payloads(client.messages[-1]) == [
        "login:role:curator",
        "login:role:student",
    ]
    assert not await state.login_state.is_awaiting(5, CHANNEL_MAX)


@pytest.mark.asyncio
async def test_bot_started_carries_the_deep_link_token_into_registration():
    """Токен из `?start=` доходит от bot-service до погашения ссылки."""
    users = FakeUsersClient(
        invite_result={
            "status": "ok",
            "profile_id": 7,
            "is_student": False,
            "profile": {"full_name": "Иванов Иван Иванович", "first_name": "Иван"},
        }
    )
    request, client, _state = _request(users_client=users)

    result = await handle_bot_started(
        request, BotStartedEvent(user={"user_id": 5}, payload="TOKEN_abc-123"), requests=None
    )

    assert result == {"status": "ok", "profile_id": 7}
    assert users.invite_calls == [("TOKEN_abc-123", 5, CHANNEL_MAX)]
    assert "успешно зарегистрированы" in client.messages[-1]["text"]


@pytest.mark.asyncio
async def test_start_command_with_a_token_registers_too():
    """В MAX повторный `/start <токен>` приходит командой, а не запуском бота."""
    users = FakeUsersClient(
        invite_result={
            "status": "ok",
            "profile_id": 7,
            "is_student": False,
            "profile": {"full_name": "Иванов Иван Иванович", "first_name": "Иван"},
        }
    )
    request, _client, _state = _request(users_client=users)

    result = await _command(request, "/start TOKEN_abc-123")

    assert result == {"status": "ok", "profile_id": 7}
    assert users.invite_calls == [("TOKEN_abc-123", 5, CHANNEL_MAX)]


@pytest.mark.asyncio
async def test_bot_started_answers_an_already_registered_user():
    request, client, state = _request(
        users_client=FakeUsersClient(
            {"profile_id": 7, "full_name": "Иванов Иван Иванович"}
        )
    )
    result = await handle_bot_started(
        request, BotStartedEvent(user={"user_id": 5}), requests=None
    )
    assert result == {"status": "already_registered", "profile_id": 7}
    assert "уже зарегистрированы" in client.messages[-1]["text"]
    assert not await state.login_state.is_awaiting(5, CHANNEL_MAX)


@pytest.mark.asyncio
async def test_telegram_start_replies_through_the_telegram_bot():
    telegram = FakeClient("telegram")
    request, max_client, state = _request(telegram_client=telegram)
    result = await handle_bot_started(
        request,
        BotStartedEvent(user={"user_id": 5}, channel=CHANNEL_TELEGRAM),
        requests=None,
    )
    assert result["status"] == "ok"
    assert max_client.messages == []
    assert telegram.messages[-1]["target"] == {"user_id": 5}
    assert _payloads(telegram.messages[-1]) == [
        "login:role:curator",
        "login:role:student",
    ]


@pytest.mark.asyncio
async def test_telegram_start_is_dropped_when_the_channel_is_not_configured():
    request, max_client, state = _request()
    result = await handle_bot_started(
        request,
        BotStartedEvent(user={"user_id": 5}, channel=CHANNEL_TELEGRAM),
        requests=None,
    )
    assert result == {"status": "ignored"}
    assert max_client.messages == []
    assert not await state.login_state.is_awaiting(5, CHANNEL_TELEGRAM)


@pytest.mark.asyncio
@pytest.mark.parametrize("user", [{}, {"user_id": None}, {"user_id": "5"}])
async def test_bot_started_without_a_usable_user_id_is_ignored(user):
    request, client, _state = _request()
    result = await handle_bot_started(
        request, BotStartedEvent(user=user), requests=None
    )
    assert result == {"status": "ignored"}
    assert client.messages == []


# --- команды бота ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_start_command_repeats_the_bot_launch():
    request, client, state = _request()
    result = await _command(request, "/start")
    assert result["status"] == "ok"
    assert _payloads(client.messages[-1]) == [
        "login:role:curator",
        "login:role:student",
    ]
    assert not await state.login_state.is_awaiting(5, CHANNEL_MAX)


@pytest.mark.asyncio
async def test_help_command_answers_with_the_reference():
    request, client, _state = _request()
    dialogs = FakeDialogService()
    result = await _command(request, "/help", dialogs=dialogs)
    assert result == {"status": "ok"}
    assert client.messages[-1]["text"] == HELP_MESSAGE
    assert "/start" in HELP_MESSAGE
    assert "/admin_help" in HELP_MESSAGE
    assert "/report" not in HELP_MESSAGE
    # Ответ бота попадает в ленту диалога, как и любая другая его реплика.
    assert dialogs.replies[-1]["text"] == HELP_MESSAGE


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["/admin-help", "/admin_help", "/ADMIN-HELP"])
async def test_admin_help_command_answers_and_flags_the_dialog(command):
    request, client, _state = _request(
        users_client=FakeUsersClient(admins=[{"profile_id": 1, "max_user_id": 100}])
    )
    dialogs = FakeDialogService()
    result = await _command(request, command, dialogs=dialogs)
    assert result["status"] == "ok"
    assert result["notified"] == 1
    assert client.messages[0]["text"] == REPLY_MESSAGE
    assert dialogs.admin_help == [{"channel": CHANNEL_MAX, "user_id": 5}]
    assert "https://irip24.ru/dialogs/42" in client.messages[-1]["text"]


@pytest.mark.asyncio
async def test_a_command_with_the_bot_mention_is_still_recognised():
    request, client, _state = _request()
    result = await _command(request, "/help@iris_bot")
    assert result == {"status": "ok"}
    assert client.messages[-1]["text"] == HELP_MESSAGE


@pytest.mark.asyncio
async def test_an_unknown_command_is_left_alone():
    request, client, _state = _request()
    result = await _command(request, "/bak")
    assert result == {"status": "ignored"}
    assert client.messages == []


@pytest.mark.asyncio
async def test_user_command_endpoint_never_executes_report():
    request, client, _state = _request()
    result = await handle_user_bot_command(
        request,
        BotCommandEvent(command="/report", target={"user_id": 5}, user_id=5),
        report_bot=None,
        dialogs=FakeDialogService(),
        settings=Settings(
            DATABASE_URL="sqlite+aiosqlite:///:memory:", TASKIQ_BROKER_URL="memory://"
        ),
        requests=None,
    )
    assert result == {"status": "ignored"}
    assert client.messages == []


@pytest.mark.asyncio
async def test_report_endpoint_never_executes_a_public_command():
    request, client, _state = _request()
    result = await handle_report_bot_command(
        request,
        BotCommandEvent(command="/help", target={"user_id": 5}, user_id=5),
        report_bot=None,
        dialogs=FakeDialogService(),
        settings=Settings(
            DATABASE_URL="sqlite+aiosqlite:///:memory:", TASKIQ_BROKER_URL="memory://"
        ),
        requests=None,
    )
    assert result == {"status": "ignored"}
    assert client.messages == []


@pytest.mark.asyncio
async def test_a_command_from_a_group_chat_is_ignored():
    request, client, _state = _request()
    result = await handle_bot_command(
        request,
        BotCommandEvent(command="/help", target={"chat_id": "9"}),
        report_bot=None,
        dialogs=FakeDialogService(),
        settings=Settings(
            DATABASE_URL="sqlite+aiosqlite:///:memory:", TASKIQ_BROKER_URL="memory://"
        ),
        requests=None,
    )
    assert result == {"status": "ignored"}
    assert client.messages == []


@pytest.mark.asyncio
async def test_telegram_commands_answer_through_the_telegram_bot():
    telegram = FakeClient("telegram")
    request, max_client, _state = _request(telegram_client=telegram)
    result = await _command(request, "/help", channel=CHANNEL_TELEGRAM)
    assert result == {"status": "ok"}
    assert telegram.messages[-1]["text"] == HELP_MESSAGE
    assert max_client.messages == []
