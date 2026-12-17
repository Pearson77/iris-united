import pytest
from sqlalchemy import select

from src.db.models import (
    Broadcast,
    BroadcastButton,
    BroadcastButtonResponse,
    BroadcastLog,
    Employee,
)
from src.repositories.broadcast_repository import BroadcastRepository
from src.repositories.employee_repository import EmployeeRepository
from src.services.callback_handler import DEFAULT_BUTTON_REPLY, CallbackHandler
from src.services.channels import CHANNEL_MAX, CHANNEL_TELEGRAM, ChannelRegistry

class BoundEmployeeUsers:
    def __init__(self, session): self.session = session
    async def get_profile_by_messenger(self, user_id, *, channel="max", strict=False):
        if channel != "max": return None
        employee = await EmployeeRepository(self.session).get_by_max_user_id(user_id)
        return {"profile_id":501, "full_name":employee.full_name} if employee else None

class SendingClient:

    async def send_message(self, *args, **kwargs): return [{"message_id":1}]
    async def answer_callback(self, *args, **kwargs): pass



class TestCallbackHandler:
    @pytest.mark.asyncio
    async def test_handle_basic(self, db_session):
        result = await CallbackHandler.handle(
            db_session,
            employee_id=1,
            broadcast_id=1,
            button_id=1,
            payload="test_payload",
        )
        assert result["status"] == "handled"
        assert result["payload"] == "test_payload"

    @pytest.mark.asyncio
    async def test_handle_webhook_answers_callback_with_notification(self, db_session):
        employee = Employee(
            max_user_id=42,
            full_name="Иванов Иван Иванович",
            surname="Иванов",
            first_name="Иван",
            patronymic="Иванович",
        )
        broadcast = Broadcast(
            title="Test", content="Hello", status="draft", created_by="admin"
        )
        db_session.add_all([employee, broadcast])
        await db_session.flush()
        button = BroadcastButton(
            broadcast_id=broadcast.id,
            text="Кнопка",
            payload="payload:test:42",
            notification="Готово",
            reply_text="",
            row=0,
            position=0,
            sort_order=0,
        )
        db_session.add(button)
        await db_session.commit()

        class DummyClient:
            def __init__(self) -> None:
                self.answers = []
                self.messages = []

            async def answer_callback(
                self, callback_id, notification=None, message=None
            ):
                self.answers.append(
                    {
                        "callback_id": callback_id,
                        "notification": notification,
                        "message": message,
                    }
                )


            async def send_message(self, target, text, attachments=None, keyboard=None):
                self.messages.append((target, text))
                return [{"message_id": len(self.messages)}]

        client = DummyClient()
        handler = CallbackHandler(
            BroadcastRepository(db_session),
            EmployeeRepository(db_session),
            client=client,
            session=db_session,
            users_client=BoundEmployeeUsers(db_session),
        )

        result = await handler.handle_webhook(42, "payload:test:42", callback_id="cb-1")

        assert result["status"] == "handled"
        assert client.answers == [
            {"callback_id": "cb-1", "notification": "Готово", "message": None}
        ]
        responses = list(
            (await db_session.scalars(select(BroadcastButtonResponse))).all()
        )
        logs = list((await db_session.scalars(select(BroadcastLog))).all())
        assert len(responses) == 1
        assert responses[0].channel == CHANNEL_MAX
        assert logs == []

    @pytest.mark.asyncio
    async def test_telegram_click_is_attributed_by_channel_not_by_a_bare_id(
        self, db_session
    ):

        db_session.add(
            Employee(
                max_user_id=42,
                full_name="Чужой Человек",
                surname="",
                first_name="",
                patronymic="",
            )
        )
        broadcast = Broadcast(
            title="Test", content="Hello", status="draft", created_by="admin"
        )
        db_session.add(broadcast)
        await db_session.flush()
        db_session.add(
            BroadcastButton(
                broadcast_id=broadcast.id,
                text="Кнопка",
                payload="btn:1",
                notification="Принято",
                reply_text="Спасибо!",
                row=0,
                position=0,
                sort_order=0,
            )
        )
        await db_session.commit()

        class DummyClient:
            def __init__(self, name):
                self.name = name
                self.answers = []
                self.messages = []

            async def answer_callback(
                self, callback_id, notification=None, message=None
            ):
                self.answers.append(notification)


            async def send_message(self, target, text, attachments=None, keyboard=None):
                self.messages.append((target, text))
                return [{"message_id": len(self.messages)}]

        class StubUsersClient:
            async def get_profile_by_messenger(self, user_id, *, channel="max", strict=False):
                if channel == CHANNEL_TELEGRAM and user_id == 42:
                    return {"profile_id": 77, "full_name": "Настоящий Кликер"}
                return None

        max_client, telegram_client = DummyClient("max"), DummyClient("tg")
        handler = CallbackHandler(
            BroadcastRepository(db_session),
            EmployeeRepository(db_session),
            client=max_client,
            session=db_session,
            channels=ChannelRegistry.build(max_client, telegram_client),
            users_client=StubUsersClient(),
        )

        result = await handler.handle_webhook(
            42, "btn:1", callback_id="cb-tg", channel=CHANNEL_TELEGRAM
        )

        assert result["status"] == "handled"
        response = (await db_session.scalars(select(BroadcastButtonResponse))).one()
        assert response.channel == CHANNEL_TELEGRAM
        assert response.recipient_profile_id == 77

        assert response.employee_id is None

        assert telegram_client.answers == ["Принято"]
        assert telegram_client.messages == [({"user_id": 42}, "Настоящий Кликер,\nСпасибо!")]
        assert max_client.answers == []
        assert max_client.messages == []

    @pytest.mark.asyncio
    async def test_button_without_reply_text_answers_with_the_default_reply(
        self, db_session
    ):
        db_session.add(
            Employee(
                max_user_id=42,
                full_name="Иванов Иван",
                surname="",
                first_name="",
                patronymic="",
            )
        )
        broadcast = Broadcast(
            title="Test", content="Hello", status="draft", created_by="admin"
        )
        db_session.add(broadcast)
        await db_session.flush()
        db_session.add(
            BroadcastButton(
                broadcast_id=broadcast.id,
                text="Кнопка",
                payload="btn:no-reply",
                notification="",
                reply_text="   ",
                row=0,
                position=0,
                sort_order=0,
            )
        )
        await db_session.commit()

        class DummyClient:
            def __init__(self) -> None:
                self.messages = []

            async def answer_callback(
                self, callback_id, notification=None, message=None
            ):
                return None


            async def send_message(self, target, text, attachments=None, keyboard=None):
                self.messages.append((target, text))
                return [{"message_id": len(self.messages)}]

        client = DummyClient()
        handler = CallbackHandler(
            BroadcastRepository(db_session),
            EmployeeRepository(db_session),
            client=client,
            session=db_session,
            users_client=BoundEmployeeUsers(db_session),
        )

        await handler.handle_webhook(42, "btn:no-reply", callback_id="cb-1")

        assert client.messages == [({"user_id": 42}, "Иванов Иван,\n" + DEFAULT_BUTTON_REPLY)]

    @pytest.mark.asyncio
    async def test_max_click_by_a_legacy_employee_also_records_the_profile_id(
        self, db_session
    ):
        employee = Employee(
            max_user_id=42,
            full_name="Иванов Иван",
            surname="",
            first_name="",
            patronymic="",
        )
        broadcast = Broadcast(
            title="Test", content="Hello", status="draft", created_by="admin"
        )
        db_session.add_all([employee, broadcast])
        await db_session.flush()
        db_session.add(
            BroadcastButton(
                broadcast_id=broadcast.id,
                text="Кнопка",
                payload="btn:legacy",
                notification="",
                reply_text="Спасибо!",
                row=0,
                position=0,
                sort_order=0,
            )
        )
        await db_session.commit()

        class StubUsersClient:
            async def get_profile_by_messenger(self, user_id, *, channel="max", strict=False):
                if channel == CHANNEL_MAX and user_id == 42:
                    return {"profile_id": 501, "full_name": "Иванов Иван Иванович"}
                return None

        handler = CallbackHandler(
            BroadcastRepository(db_session),
            EmployeeRepository(db_session),
            session=db_session,
            users_client=StubUsersClient(),
            client=SendingClient(),
        )

        await handler.handle_webhook(42, "btn:legacy", callback_id="cb-1")

        response = (await db_session.scalars(select(BroadcastButtonResponse))).one()
        assert response.employee_id == employee.id
        assert response.recipient_profile_id == 501

        rows = await BroadcastRepository(db_session).get_button_responses(broadcast.id)
        assert [(r["recipient_profile_id"], r["employee_name"]) for r in rows] == [
            (501, "Иванов Иван Иванович")
        ]

    @pytest.mark.asyncio
    async def test_click_without_employee_or_plan_keeps_the_name_in_the_journal(
        self, db_session
    ):
        """Имя нажавшего остаётся в журнале и без локальных источников.

        Кнопку нажал человек, которого нет ни в `employees`, ни в плане доставки
        (так выглядит нажатие в беседе), а на чтении журнала users-service
        недоступен. Раньше в столбце «Сотрудник» оставалось «Профиль #501».
        """
        broadcast = Broadcast(
            title="Test", content="Hello", status="sent", created_by="admin"
        )
        db_session.add(broadcast)
        await db_session.flush()
        db_session.add(
            BroadcastButton(
                broadcast_id=broadcast.id,
                text="Поеду",
                payload="btn:chat-click",
                notification="",
                reply_text="Принято",
                row=0,
                position=0,
                sort_order=0,
            )
        )
        await db_session.commit()

        class StubUsersClient:
            async def get_profile_by_messenger(self, user_id, *, channel="max", strict=False):
                return {"profile_id": 501, "full_name": "Петров Пётр Петрович"}

        handler = CallbackHandler(
            BroadcastRepository(db_session),
            EmployeeRepository(db_session),
            session=db_session,
            users_client=StubUsersClient(),
            client=SendingClient(),
        )

        await handler.handle_webhook(42, "btn:chat-click", callback_id="cb-2")

        response = (await db_session.scalars(select(BroadcastButtonResponse))).one()
        assert response.employee_id is None
        assert response.recipient_name == "Петров Пётр Петрович"

        rows = await BroadcastRepository(db_session).get_button_responses(broadcast.id)
        assert [(r["recipient_profile_id"], r["employee_name"]) for r in rows] == [
            (501, "Петров Пётр Петрович")
        ]

    @pytest.mark.asyncio
    async def test_auto_reply_uses_the_same_substitutions_as_the_message(
        self, db_session
    ):
        """Автоответ — тот же текст рассылки: подстановки в нём берутся из плана."""
        broadcast = Broadcast(
            title="Test", content="Hello", status="sent", created_by="admin"
        )
        db_session.add(broadcast)
        await db_session.flush()
        db_session.add(
            BroadcastButton(
                broadcast_id=broadcast.id,
                text="Хочу в чат",
                payload="btn:chat",
                notification="Готово, {first_name}",
                reply_text="Ваш чат: {chat_link}",
                row=0,
                position=0,
                sort_order=0,
            )
        )
        await BroadcastRepository(db_session).add_delivery_plans(
            [
                {
                    "broadcast_id": broadcast.id,
                    "recipient_key": "profile:501",
                    "recipient_type": "employee",
                    "recipient_profile_id": 501,
                    "recipient_max_user_id": 42,
                    "recipient_name": "Иванов Иван Иванович",
                    "recipient_address": "42",
                    "recipient_meta": {
                        "first_name": "Иван",
                        "chat_link": "https://max.ru/join/token",
                    },
                    "sources": [],
                    "status": "sent",
                }
            ]
        )
        await db_session.commit()

        class DummyClient:
            def __init__(self) -> None:
                self.answers = []
                self.messages = []

            async def answer_callback(
                self, callback_id, notification=None, message=None
            ):
                self.answers.append(notification)


            async def send_message(self, target, text, attachments=None, keyboard=None):
                self.messages.append((target, text))
                return [{"message_id": len(self.messages)}]

        class StubUsersClient:
            async def get_profile_by_messenger(self, user_id, *, channel="max", strict=False):
                return {"profile_id": 501, "full_name": "Иванов Иван Иванович"}

        client = DummyClient()
        handler = CallbackHandler(
            BroadcastRepository(db_session),
            EmployeeRepository(db_session),
            client=client,
            session=db_session,
            users_client=StubUsersClient(),
        )

        await handler.handle_webhook(42, "btn:chat", callback_id="cb-1")

        assert client.messages == [
            ({"user_id": 42}, "Иванов Иван Иванович,\nВаш чат: https://max.ru/join/token")
        ]
        assert client.answers == ["Готово, Иван"]

    @pytest.mark.asyncio
    async def test_auto_reply_without_a_plan_row_uses_empty_placeholder(
        self, db_session
    ):
        """План пересчитан или нажали кнопку старой рассылки — ответ всё равно уходит."""
        broadcast = Broadcast(
            title="Test", content="Hello", status="sent", created_by="admin"
        )
        db_session.add(broadcast)
        await db_session.flush()
        db_session.add(
            BroadcastButton(
                broadcast_id=broadcast.id,
                text="Хочу в чат",
                payload="btn:orphan",
                notification="",
                reply_text="{full_name}, ваш чат: {chat_link}",
                row=0,
                position=0,
                sort_order=0,
            )
        )
        await db_session.commit()

        class DummyClient:
            def __init__(self) -> None:
                self.messages = []

            async def answer_callback(
                self, callback_id, notification=None, message=None
            ):
                pass


            async def send_message(self, target, text, attachments=None, keyboard=None):
                self.messages.append((target, text))
                return [{"message_id": len(self.messages)}]

        class StubUsersClient:
            async def get_profile_by_messenger(self, user_id, *, channel="max", strict=False):
                return {"profile_id": 501, "full_name": "Иванов Иван Иванович"}

        client = DummyClient()
        handler = CallbackHandler(
            BroadcastRepository(db_session),
            EmployeeRepository(db_session),
            client=client,
            session=db_session,
            users_client=StubUsersClient(),
        )

        await handler.handle_webhook(42, "btn:orphan", callback_id="cb-1")

        assert client.messages == [
            ({"user_id": 42}, "Иванов Иван Иванович, ваш чат:")
        ]

    @pytest.mark.asyncio
    async def test_unresolvable_clicker_is_ignored(self, db_session):
        class StubUsersClient:
            async def get_profile_by_messenger(self, user_id, *, channel="max", strict=False):
                return None

        handler = CallbackHandler(
            BroadcastRepository(db_session),
            EmployeeRepository(db_session),
            session=db_session,
            users_client=StubUsersClient(),
            client=SendingClient(),
        )
        assert await handler.handle_webhook(999, "btn:missing") is None


class TestButtonPressedInAChat:
    """Нажатие в беседе: ответ уходит нажавшему в личную переписку, а не в беседу.

    Всплывающего окна у бота MAX нет -- `POST /answers` с `notification` отвечает
    `success: true` и не показывает ничего. Личное сообщение остаётся единственным
    способом ответить одному человеку, не показав ответ всей беседе.
    """

    @staticmethod
    def _client_class():
        class DummyClient:
            def __init__(self) -> None:
                self.answers = []
                self.messages = []

            async def answer_callback(
                self, callback_id, notification=None, message=None
            ):
                self.answers.append(
                    {
                        "callback_id": callback_id,
                        "notification": notification,
                        "message": message,
                    }
                )


            async def send_message(self, target, text, attachments=None, keyboard=None):
                self.messages.append((target, text))
                return [{"message_id": len(self.messages)}]

        return DummyClient

    @staticmethod
    async def _button(db_session, **fields):
        db_session.add(
            Employee(
                max_user_id=42,
                full_name="Иванов Иван",
                surname="",
                first_name="",
                patronymic="",
            )
        )
        broadcast = Broadcast(
            title="Test", content="Hello", status="sent", created_by="admin"
        )
        db_session.add(broadcast)
        await db_session.flush()
        db_session.add(
            BroadcastButton(
                broadcast_id=broadcast.id,
                text="Кнопка",
                payload="btn:chat",
                row=0,
                position=0,
                sort_order=0,
                **fields,
            )
        )
        await db_session.commit()
        return broadcast

    def _handler(self, db_session, client=None, dialog_service=None):
        return CallbackHandler(
            BroadcastRepository(db_session),
            EmployeeRepository(db_session),
            client=client if client is not None else self._client_class()(),
            session=db_session,
            dialog_service=dialog_service,
            users_client=BoundEmployeeUsers(db_session),
        )

    @pytest.mark.asyncio
    async def test_the_reply_goes_to_the_source_chat(self, db_session):
        await self._button(db_session, notification="", reply_text="Записали, спасибо")
        client = self._client_class()()
        handler = self._handler(db_session, client)

        result = await handler.handle_webhook(
            42, "btn:chat", callback_id="cb-1", chat_id="-70"
        )

        assert result["status"] == "handled"
        # Адресат ответа -- человек, а не беседа, из которой пришло нажатие.
        assert client.messages == [({"chat_id": "-70"}, "Иванов Иван,\nЗаписали, спасибо")]

    @pytest.mark.asyncio
    async def test_a_press_in_a_chat_is_answered_the_same_way_as_in_a_dialog(
        self, db_session
    ):
        """Место нажатия на доставку не влияет: разной её делать больше нечем."""
        await self._button(db_session, notification="Готово", reply_text="Спасибо!")
        in_chat, in_dialog = self._client_class()(), self._client_class()()

        await self._handler(db_session, in_chat).handle_webhook(
            42, "btn:chat", callback_id="cb-1", chat_id="-70"
        )
        await self._handler(db_session, in_dialog).handle_webhook(
            42, "btn:chat", callback_id="cb-2"
        )

        assert in_chat.messages == [({"chat_id": "-70"}, "Иванов Иван,\nСпасибо!")]
        assert in_dialog.messages == [({"user_id": 42}, "Иванов Иван,\nВаш ответ на этот опрос уже учтён ранее. Повторное нажатие не учитывается.")]
        assert in_chat.answers[0]["notification"] == "Готово"
        assert in_chat.answers[0]["message"] is None

    @pytest.mark.asyncio
    async def test_the_press_and_the_reply_reach_the_dialog_feed(self, db_session):
        await self._button(db_session, notification="", reply_text="Записали")

        class DialogSpy:
            def __init__(self) -> None:
                self.events = []
                self.replies = []

            async def record_event(self, *, channel, user_id, text, external_key):
                self.events.append(text)

            async def record_bot_reply(self, *, channel, user_id, text, external_key):
                self.replies.append(text)

        dialogs = DialogSpy()
        handler = self._handler(db_session, dialog_service=dialogs)

        await handler.handle_webhook(42, "btn:chat", callback_id="cb-1", chat_id="-70")

        assert dialogs.events == ["Нажата кнопка «Кнопка» в чате -70. Ответ отправлен в этот чат."]
        assert dialogs.replies == []

    @pytest.mark.asyncio
    async def test_the_chat_of_the_press_is_recorded_in_the_journal(self, db_session):
        """На доставку беседа не влияет, но в журнале «где нажали» должно быть."""
        await self._button(db_session, notification="", reply_text="Записали")
        recorded: list[dict] = []

        class ActionLogSpy:
            async def record(self, **kwargs):
                recorded.append(kwargs)

        handler = CallbackHandler(
            BroadcastRepository(db_session),
            EmployeeRepository(db_session),
            client=self._client_class()(),
            session=db_session,
            action_log_service=ActionLogSpy(),
            users_client=BoundEmployeeUsers(db_session),
        )

        await handler.handle_webhook(42, "btn:chat", callback_id="cb-1", chat_id="-70")

        assert recorded[0]["details_json"]["chat_id"] == "-70"
