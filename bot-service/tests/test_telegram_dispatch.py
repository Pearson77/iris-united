
from datetime import datetime, timezone

import pytest
from aiogram import Bot, Dispatcher
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from src.channels.telegram.dispatcher import build_dispatcher
from src.channels.telegram.handlers import command_word
from src.config import Settings

BOT_ID = 999


class FakeInternalRouter:
    def __init__(self):
        self.callbacks = []
        self.started = []
        self.start_payloads = []
        self.bot_users = []
        self.inbound = []
        self.commands = []

    async def forward_callback(self, *, user_id, payload, callback_id, chat_id="", actor_name="", thread_id=None):
        self.callbacks.append(
            {
                "user_id": user_id,
                "payload": payload,
                "callback_id": callback_id,
                "chat_id": chat_id,
                "actor_name": actor_name,
                "thread_id": thread_id,
            }
        )

    async def forward_bot_started(self, *, user, payload=""):
        self.started.append(user)
        self.start_payloads.append(payload)

    async def forward_bot_user(self, *, user):
        self.bot_users.append(user)

    async def forward_inbound_message(self, *, target, text, raw_message):
        self.inbound.append({"target": target, "text": text, "message": raw_message})

    async def forward_sender_command(self, *, command, target, user_id):
        self.commands.append(
            {"command": command, "target": target, "user_id": user_id}
        )


def _settings(**overrides) -> Settings:
    base = {
        "TELEGRAM_BOT_TOKEN": "",
        "INTERNAL_SERVICE_TOKEN": "",
        "AUTO_REGISTER_BOT_USERS": False,
    }
    base.update(overrides)
    return Settings(**base)


def _bot() -> Bot:

    return Bot(token=f"{BOT_ID}:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")


def _message(
    text: str, *, chat_type: str = "private", user_id: int = 5, message_id: int = 1
) -> Message:
    return Message(
        message_id=message_id,
        date=datetime.now(timezone.utc),
        chat=Chat(id=user_id, type=chat_type),
        from_user=User(id=user_id, is_bot=False, first_name="Иван", last_name="Иванов"),
        text=text,
    )


async def _feed(
    router: FakeInternalRouter, update: Update, settings: Settings | None = None
) -> None:
    dispatcher: Dispatcher = build_dispatcher(router, settings or _settings())
    bot = _bot()
    try:
        await dispatcher.feed_update(bot, update)
    finally:
        await bot.session.close()


@pytest.mark.asyncio
async def test_admission_commands_are_not_mirrored():
    router = FakeInternalRouter()
    for command in ("/bak", "/mag", "/report", "/full", "/login"):
        await _feed(router, Update(update_id=1, message=_message(command)))
    assert router.started == []
    assert router.inbound == []
    assert router.callbacks == []
    assert router.commands == []


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["/help", "/admin-help", "/admin_help"])
async def test_bot_commands_reach_sender_service(command):
    router = FakeInternalRouter()
    await _feed(router, Update(update_id=1, message=_message(command)))
    assert router.commands == [
        {"command": command, "target": {"user_id": 5}, "user_id": 5}
    ]
    # Команда не должна уйти ещё и в ленту как обычное сообщение.
    assert router.inbound == []


def test_a_command_addressed_to_the_bot_keeps_its_name():
    """`/help@iris_bot` — то же `/help`: в беседах Telegram дописывает имя бота."""
    assert command_word("/help@iris_bot") == "/help"
    assert command_word("/ADMIN-HELP") == "/admin-help"
    assert command_word("") == ""


@pytest.mark.asyncio
async def test_bot_commands_outside_a_private_chat_are_ignored():
    router = FakeInternalRouter()
    await _feed(
        router, Update(update_id=1, message=_message("/help", chat_type="group"))
    )
    assert router.commands == []


@pytest.mark.asyncio
async def test_plain_text_goes_to_inbound_messages():
    router = FakeInternalRouter()
    await _feed(router, Update(update_id=1, message=_message("Иванов Иван Иванович")))
    assert len(router.inbound) == 1
    assert router.inbound[0]["target"] == {"user_id": 5}
    assert router.inbound[0]["text"] == "Иванов Иван Иванович"


@pytest.mark.asyncio
async def test_plain_text_outside_a_private_chat_is_not_treated_as_registration():
    router = FakeInternalRouter()
    await _feed(
        router,
        Update(
            update_id=1,
            message=_message(
                "Иванов Иван Иванович", chat_type="group", user_id=-100500
            ),
        ),
    )
    assert router.inbound == []


@pytest.mark.asyncio
async def test_start_forwards_bot_started_without_auto_registration():
    router = FakeInternalRouter()
    await _feed(router, Update(update_id=1, message=_message("/start")))
    assert router.started[0]["user_id"] == 5
    assert router.start_payloads == [""]
    assert router.bot_users == []


@pytest.mark.asyncio
async def test_start_carries_the_deep_link_token_to_registration():
    """`https://t.me/<бот>?start=<токен>` приходит текстом `/start <токен>`."""
    router = FakeInternalRouter()
    await _feed(router, Update(update_id=1, message=_message("/start abc-TOKEN_123")))
    assert router.start_payloads == ["abc-TOKEN_123"]


@pytest.mark.asyncio
async def test_start_outside_a_private_chat_is_ignored():
    router = FakeInternalRouter()
    await _feed(
        router, Update(update_id=1, message=_message("/start", chat_type="group"))
    )
    assert router.started == []
    assert router.bot_users == []


@pytest.mark.asyncio
async def test_start_registers_the_profile_when_enabled():
    router = FakeInternalRouter()
    await _feed(
        router,
        Update(update_id=1, message=_message("/start")),
        _settings(AUTO_REGISTER_BOT_USERS=True),
    )
    assert router.bot_users[0]["user_id"] == 5


@pytest.mark.asyncio
async def test_callback_carries_the_composite_id():
    router = FakeInternalRouter()
    query = CallbackQuery(
        id="q7",
        from_user=User(id=5, is_bot=False, first_name="Иван"),
        chat_instance="ci",
        data="login:confirm:3",
        message=_message("Это вы?", message_id=42),
    )
    await _feed(router, Update(update_id=1, callback_query=query))
    assert len(router.callbacks) == 1
    assert router.callbacks[0]["user_id"] == 5
    assert router.callbacks[0]["payload"] == "login:confirm:3"
    assert router.callbacks[0]["callback_id"] == "q7:5:42"
    assert router.callbacks[0]["actor_name"] == "Иван"
    # Личная переписка беседой не считается: там ответ по-прежнему уходит
    # сообщением, и chat_id для этого пустой.
    assert router.callbacks[0]["chat_id"] == ""


@pytest.mark.asyncio
async def test_callback_from_a_group_carries_the_chat_id():
    """Нажатие в группе помечено беседой: ответ там виден всем, значит нужен alert."""
    router = FakeInternalRouter()
    query = CallbackQuery(
        id="q8",
        from_user=User(id=5, is_bot=False, first_name="Иван"),
        chat_instance="ci",
        data="btn:1",
        message=_message(
            "Опрос", chat_type="supergroup", user_id=-1001, message_id=42
        ),
    )
    await _feed(router, Update(update_id=1, callback_query=query))
    assert router.callbacks[0]["chat_id"] == "-1001"
    assert router.callbacks[0]["user_id"] == 5
