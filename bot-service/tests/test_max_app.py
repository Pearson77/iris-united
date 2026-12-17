import asyncio
from unittest.mock import AsyncMock

from src.channels.max.handlers import dispatch
from src.config import Settings


def test_max_app_private_menu():
    router, client = AsyncMock(), AsyncMock()
    settings = Settings(MAX_BOT_USERNAME="@iris_demo")
    message = {"sender": {"user_id": 17}, "body": {"text": "/app"},
               "recipient": {"chat_type": "dialog"}}
    event = {"update_type": "message_created", "message": message}
    asyncio.run(dispatch(event, router, settings, client))
    client.send_message.assert_awaited_once_with({"user_id": 17}, "Выберите раздел ИРИС", keyboard=[
        [{"type": "open_app", "web_app": "iris_demo", "text": "Инициативный студент", "payload": "proactive"}],
        [{"type": "open_app", "web_app": "iris_demo", "text": "Заявки", "payload": "requests"}],
    ])
    message["recipient"] = {"chat_type": "chat", "chat_id": 44}
    asyncio.run(dispatch(event, router, settings, client))
    assert client.send_message.await_count == 1
    router.forward_bot_command.assert_not_awaited()
