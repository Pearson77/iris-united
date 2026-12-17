import pytest
from fastapi.testclient import TestClient

from src.main import app


class FakeInternalRouter:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.identity_calls: list[dict] = []

    async def close(self) -> None:
        pass

    async def forward_chat_event(self, **kwargs):
        pass

    async def forward_callback(self, *, user_id, payload, callback_id, chat_id="", actor_name="", thread_id=None):
        self.calls.append(
            (
                "callback",
                {
                    "user_id": user_id,
                    "payload": payload,
                    "callback_id": callback_id,
                    "chat_id": chat_id,
                },
            )
        )

    async def forward_bot_started(self, *, user, payload=""):
        self.calls.append(("bot_started", {"user": user, "payload": payload}))

    async def forward_messenger_identity(self, *, user):
        self.identity_calls.append(user)

    async def forward_inbound_message(self, *, target, text, raw_message):
        self.calls.append(("inbound_message", {"target": target, "text": text}))

    async def forward_bot_command(self, *, command, target):
        self.calls.append(("bot_command", {"command": command, "target": target}))

    async def forward_sender_command(self, *, command, target, user_id):
        self.calls.append(
            (
                "sender_command",
                {"command": command, "target": target, "user_id": user_id},
            )
        )


def test_webhook_rejects_bad_signature():
    with TestClient(app) as client:
        response = client.post(
            "/api/bot/webhook",
            json={"update_type": "bot_started"},
            headers={"X-Max-Bot-Api-Secret": "wrong"},
        )
        assert response.status_code == 403


def test_webhook_rejects_invalid_json_and_oversized_payload():
    with TestClient(app) as client:
        invalid = client.post(
            "/api/bot/webhook",
            content=b"not-json",
            headers={
                "Content-Type": "application/json",
                "X-Max-Bot-Api-Secret": "hook-secret",
            },
        )
        oversized = client.post(
            "/api/bot/webhook",
            content=b"x" * (1024 * 1024 + 1),
            headers={
                "Content-Type": "application/json",
                "X-Max-Bot-Api-Secret": "hook-secret",
            },
        )

    assert invalid.status_code == 400
    assert oversized.status_code == 413


def test_webhook_routes_callback_to_sender_service():
    with TestClient(app) as client:
        fake = FakeInternalRouter()
        app.state.max_router = fake
        response = client.post(
            "/api/bot/webhook",
            json={
                "update_type": "message_callback",
                "callback": {
                    "user": {"user_id": 5},
                    "payload": "yes",
                    "callback_id": "cb1",
                },
            },
            headers={"X-Max-Bot-Api-Secret": "hook-secret"},
        )
        assert response.status_code == 200
        assert fake.calls == [
            (
                "callback",
                {
                    "user_id": 5,
                    "payload": "yes",
                    "callback_id": "cb1",
                    "chat_id": "",
                },
            )
        ]
        assert fake.identity_calls == [{"user_id": 5}]


def test_webhook_marks_a_callback_pressed_in_a_chat():
    """Нажатие в беседе доезжает до sender-service вместе с её идентификатором."""
    with TestClient(app) as client:
        fake = FakeInternalRouter()
        app.state.max_router = fake
        response = client.post(
            "/api/bot/webhook",
            json={
                "update_type": "message_callback",
                "callback": {
                    "user": {"user_id": 5},
                    "payload": "yes",
                    "callback_id": "cb2",
                },
                "message": {
                    "recipient": {"chat_id": -70, "chat_type": "chat"},
                    "body": {"mid": "m1"},
                },
            },
            headers={"X-Max-Bot-Api-Secret": "hook-secret"},
        )
        assert response.status_code == 200
        assert fake.calls == [
            (
                "callback",
                {
                    "user_id": 5,
                    "payload": "yes",
                    "callback_id": "cb2",
                    "chat_id": "-70",
                },
            )
        ]


def test_webhook_routes_slash_command_to_priem_service():
    with TestClient(app) as client:
        fake = FakeInternalRouter()
        app.state.max_router = fake
        response = client.post(
            "/api/bot/webhook",
            json={
                "update_type": "message_created",
                "message": {
                    "body": {"text": "/stats"},
                    "recipient": {"chat_id": "42", "chat_type": "chat"},
                    "sender": {"user_id": 1, "is_bot": False},
                },
            },
            headers={"X-Max-Bot-Api-Secret": "hook-secret"},
        )
        assert response.status_code == 200
        assert fake.calls == [
            ("bot_command", {"command": "/stats", "target": {"chat_id": "42"}})
        ]


def test_webhook_routes_report_command_to_sender_service():
    with TestClient(app) as client:
        fake = FakeInternalRouter()
        app.state.max_router = fake
        response = client.post(
            "/api/bot/webhook",
            json={
                "update_type": "message_created",
                "message": {
                    "body": {"text": "/report"},
                    "recipient": {"chat_id": "9", "chat_type": "dialog"},
                    "sender": {"user_id": 9, "is_bot": False},
                },
            },
            headers={"X-Max-Bot-Api-Secret": "hook-secret"},
        )
        assert response.status_code == 200
        assert fake.calls == [
            (
                "sender_command",
                {"command": "/report", "target": {"user_id": 9}, "user_id": 9},
            )
        ]


def test_webhook_routes_help_as_help_to_sender_service():
    with TestClient(app) as client:
        fake = FakeInternalRouter()
        app.state.max_router = fake
        response = client.post(
            "/api/bot/webhook",
            json={
                "update_type": "message_created",
                "message": {
                    "body": {"text": "/help"},
                    "recipient": {"chat_id": "9", "chat_type": "dialog"},
                    "sender": {"user_id": 9, "is_bot": False},
                },
            },
            headers={"X-Max-Bot-Api-Secret": "hook-secret"},
        )
        assert response.status_code == 200
        assert fake.calls == [
            (
                "sender_command",
                {"command": "/help", "target": {"user_id": 9}, "user_id": 9},
            )
        ]


def test_webhook_routes_start_with_bot_mention_to_registration():
    with TestClient(app) as client:
        fake = FakeInternalRouter()
        app.state.max_router = fake
        response = client.post(
            "/api/bot/webhook",
            json={
                "update_type": "message_created",
                "message": {
                    "body": {"text": "/start@iris_bot"},
                    "recipient": {"chat_id": "9", "chat_type": "dialog"},
                    "sender": {
                        "user_id": 9,
                        "first_name": "Иван",
                        "is_bot": False,
                    },
                },
            },
            headers={"X-Max-Bot-Api-Secret": "hook-secret"},
        )
        assert response.status_code == 200
        assert fake.calls == [
            (
                "bot_started",
                {
                    "user": {
                        "user_id": 9,
                        "first_name": "Иван",
                        "is_bot": False,
                    },
                    "payload": "",
                },
            )
        ]


def test_webhook_routes_public_command_with_bot_mention_to_sender_service():
    with TestClient(app) as client:
        fake = FakeInternalRouter()
        app.state.max_router = fake
        for command in ("/help@iris_bot", "/admin_help@iris_bot"):
            response = client.post(
                "/api/bot/webhook",
                json={
                    "update_type": "message_created",
                    "message": {
                        "body": {"text": command},
                        "recipient": {"chat_id": "9", "chat_type": "dialog"},
                        "sender": {"user_id": 9, "is_bot": False},
                    },
                },
                headers={"X-Max-Bot-Api-Secret": "hook-secret"},
            )
            assert response.status_code == 200
        assert fake.calls == [
            (
                "sender_command",
                {
                    "command": "/help@iris_bot",
                    "target": {"user_id": 9},
                    "user_id": 9,
                },
            ),
            (
                "sender_command",
                {
                    "command": "/admin_help@iris_bot",
                    "target": {"user_id": 9},
                    "user_id": 9,
                },
            )
        ]


def test_webhook_routes_the_removed_login_command_to_priem_service():
    with TestClient(app) as client:
        fake = FakeInternalRouter()
        app.state.max_router = fake
        response = client.post(
            "/api/bot/webhook",
            json={
                "update_type": "message_created",
                "message": {
                    "body": {"text": "/login"},
                    "recipient": {"chat_id": "3", "chat_type": "dialog"},
                    "sender": {"user_id": 3, "is_bot": False},
                },
            },
            headers={"X-Max-Bot-Api-Secret": "hook-secret"},
        )
        assert response.status_code == 200
        assert fake.calls == [
            ("bot_command", {"command": "/login", "target": {"user_id": 3}})
        ]


def test_webhook_bot_started_does_not_auto_register_by_default():
    with TestClient(app) as client:
        fake = FakeInternalRouter()
        app.state.max_router = fake
        response = client.post(
            "/api/bot/webhook",
            json={
                "update_type": "bot_started",
                "user": {"user_id": 11, "name": "Тест"},
            },
            headers={"X-Max-Bot-Api-Secret": "hook-secret"},
        )
        assert response.status_code == 200

        assert fake.calls == [
            ("bot_started", {"user": {"user_id": 11, "name": "Тест"}, "payload": ""})
        ]


def test_webhook_bot_started_carries_the_deep_link_payload():
    """MAX кладёт токен ссылки прямо в апдейт запуска бота."""
    with TestClient(app) as client:
        fake = FakeInternalRouter()
        app.state.max_router = fake
        response = client.post(
            "/api/bot/webhook",
            json={
                "update_type": "bot_started",
                "user": {"user_id": 11},
                "payload": "abc-TOKEN_123",
            },
            headers={"X-Max-Bot-Api-Secret": "hook-secret"},
        )
        assert response.status_code == 200
        assert fake.calls == [
            ("bot_started", {"user": {"user_id": 11}, "payload": "abc-TOKEN_123"})
        ]


@pytest.mark.parametrize(
    "payload",
    [
        "start=abc-TOKEN_123",
        "/start=abc-TOKEN_123",
        "/start abc-TOKEN_123",
        "https://max.ru/iris_bot?start=abc-TOKEN_123",
    ],
)
def test_webhook_normalizes_wrapped_deep_link_payload(payload):
    with TestClient(app) as client:
        fake = FakeInternalRouter()
        app.state.max_router = fake
        response = client.post(
            "/api/bot/webhook",
            json={
                "update_type": "bot_started",
                "user": {"user_id": 11},
                "payload": payload,
            },
            headers={"X-Max-Bot-Api-Secret": "hook-secret"},
        )

        assert response.status_code == 200
        assert fake.calls == [
            ("bot_started", {"user": {"user_id": 11}, "payload": "abc-TOKEN_123"})
        ]


def test_webhook_routes_equals_style_start_command_to_registration():
    with TestClient(app) as client:
        fake = FakeInternalRouter()
        app.state.max_router = fake
        response = client.post(
            "/api/bot/webhook",
            json={
                "update_type": "message_created",
                "message": {
                    "body": {"text": "/start=abc-TOKEN_123"},
                    "recipient": {"chat_id": "9", "chat_type": "dialog"},
                    "sender": {"user_id": 9, "is_bot": False},
                },
            },
            headers={"X-Max-Bot-Api-Secret": "hook-secret"},
        )

        assert response.status_code == 200
        assert fake.calls == [
            (
                "bot_started",
                {
                    "user": {"user_id": 9, "is_bot": False},
                    "payload": "abc-TOKEN_123",
                },
            )
        ]


def test_webhook_routes_free_text_to_sender_service_as_inbound_message():
    with TestClient(app) as client:
        fake = FakeInternalRouter()
        app.state.max_router = fake
        response = client.post(
            "/api/bot/webhook",
            json={
                "update_type": "message_created",
                "message": {
                    "body": {"text": "у меня вопрос по поступлению"},
                    "recipient": {"chat_id": "42", "chat_type": "dialog"},
                    "sender": {"user_id": 7, "is_bot": False},
                },
            },
            headers={"X-Max-Bot-Api-Secret": "hook-secret"},
        )
        assert response.status_code == 200
        assert fake.calls == [
            (
                "inbound_message",
                {"target": {"user_id": 7}, "text": "у меня вопрос по поступлению"},
            )
        ]
