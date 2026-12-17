"""Сущность чата: синхронизация с MAX и привязка к учебной группе."""

import pytest
from sqlalchemy import select

from src.db.models import (
    CHAT_BOT_ACTIVE,
    CHAT_BOT_NOT_FOUND,
    CHAT_BOT_REMOVED,
    CHAT_BOT_UNKNOWN,
    CHAT_SYNC_ERROR,
    Conversation,
)
from src.services.chat_service import ChatError, ChatService
from src.services.max_client import MaxApiError
from tests.conftest import FakeUsersClient


class FakeMaxClient:
    """Подменяет bot-service: наружу отдаёт уже нормализованные беседы."""

    def __init__(self, chats=None, *, error=None):
        self.chats = chats or []
        self.error = error
        self.get_calls: list[str] = []
        self.list_calls = 0

    async def list_chats(self):
        self.list_calls += 1
        if self.error is not None:
            raise self.error
        return self.chats

    async def get_chat(self, max_chat_id):
        self.get_calls.append(max_chat_id)
        if self.error is not None:
            raise self.error
        for chat in self.chats:
            if str(chat.get("chat_id")) == str(max_chat_id):
                return {"status": "ok", "chat": chat, "bot_is_member": True}
        return {"status": "not_found", "chat": None}


def _snapshot(chat_id="7788", title="ИКБО-01-24", participants=31):
    return {
        "chat_id": chat_id,
        "type": "chat",
        "status": "active",
        "title": title,
        "link": "",
        "description": "",
        "participants_count": participants,
        "owner_id": 42,
        "last_event_at": None,
        "is_public": False,
    }


def _service(db_session, max_client=None, users_client=None) -> ChatService:
    return ChatService(
        db_session,
        max_client=max_client,
        users_client=users_client or FakeUsersClient(db_session),
    )


async def _chats(db_session) -> list[Conversation]:
    return list(await db_session.scalars(select(Conversation)))


@pytest.mark.asyncio
async def test_sync_does_not_discover_chats_via_retired_max_list_endpoint(db_session):
    """MAX retired GET /chats; discovery belongs to signed webhook events."""
    client = FakeMaxClient([_snapshot()])
    service = _service(db_session, client)

    result = await service.sync_all()

    assert result["discovered"] == 0
    assert await _chats(db_session) == []
    assert client.list_calls == 0
    assert client.get_calls == []


@pytest.mark.asyncio
async def test_sync_marks_missing_chats_not_found_without_deleting_them(db_session):
    """A missing chat is not proof of a bot-left event; preserve its binding."""
    db_session.add(
        Conversation(
            name="Своё имя",
            max_chat_id="7788",
            bot_status=CHAT_BOT_ACTIVE,
            is_active=True,
            study_group_id=10,
            study_group_title="ИКБО-01-24",
        )
    )
    await db_session.flush()

    client = FakeMaxClient([])
    result = await _service(db_session, client).sync_all()

    assert result["left"] == 1
    chat = (await _chats(db_session))[0]
    assert chat.bot_status == CHAT_BOT_NOT_FOUND
    assert chat.is_active is False
    assert chat.study_group_id == 10
    assert client.get_calls == ["7788"]
    assert client.list_calls == 0


@pytest.mark.asyncio
async def test_sync_keeps_a_local_name_and_refreshes_the_max_title(db_session):
    db_session.add(Conversation(name="Первый курс", max_chat_id="7788"))
    await db_session.flush()

    await _service(db_session, FakeMaxClient([_snapshot(title="ИКБО-01-25")])).sync_all()

    chat = (await _chats(db_session))[0]
    assert chat.name == "Первый курс"
    assert chat.title == "ИКБО-01-25"


@pytest.mark.asyncio
async def test_refresh_records_a_missing_chat_instead_of_failing(db_session):
    db_session.add(Conversation(name="Опечатка", max_chat_id="0000"))
    await db_session.flush()

    result = await _service(db_session, FakeMaxClient([_snapshot()])).refresh(1)

    assert result["bot_status"] == CHAT_BOT_NOT_FOUND
    assert result["is_active"] is False


@pytest.mark.asyncio
async def test_refresh_survives_an_unreachable_max(db_session):
    """Список чатов обязан открываться и тогда, когда мессенджер молчит."""
    db_session.add(Conversation(name="Чат", max_chat_id="7788"))
    await db_session.flush()
    client = FakeMaxClient(error=MaxApiError("bot-service /chats returned 502"))

    result = await _service(db_session, client).refresh(1)

    assert result["sync_status"] == CHAT_SYNC_ERROR
    assert "502" in result["sync_error"]
    # Состояние бота не выдумывается: неизвестно — значит неизвестно.
    assert result["bot_status"] == CHAT_BOT_UNKNOWN


@pytest.mark.asyncio
async def test_bot_added_event_creates_the_chat(db_session):
    service = _service(db_session)

    status = await service.apply_event(
        event="bot_added", max_chat_id="7788", chat=_snapshot()
    )

    assert status == "ok"
    chat = (await _chats(db_session))[0]
    assert chat.bot_status == CHAT_BOT_ACTIVE
    assert chat.participants_count == 31


@pytest.mark.asyncio
async def test_bot_removed_event_keeps_the_record(db_session):
    db_session.add(
        Conversation(
            name="Чат", max_chat_id="7788", bot_status=CHAT_BOT_ACTIVE, is_active=True
        )
    )
    await db_session.flush()
    service = _service(db_session)

    assert await service.apply_event(event="bot_removed", max_chat_id="7788") == "ok"

    chat = (await _chats(db_session))[0]
    assert chat.bot_status == CHAT_BOT_REMOVED
    assert chat.is_active is False


@pytest.mark.asyncio
async def test_bot_removed_from_an_unknown_chat_is_ignored(db_session):
    service = _service(db_session)

    assert (
        await service.apply_event(event="bot_removed", max_chat_id="7788") == "ignored"
    )
    assert await _chats(db_session) == []


@pytest.mark.asyncio
async def test_title_change_and_membership_counters(db_session):
    db_session.add(
        Conversation(name="Чат", max_chat_id="7788", participants_count=31)
    )
    await db_session.flush()
    service = _service(db_session)

    await service.apply_event(
        event="chat_title_changed", max_chat_id="7788", title="ИКБО-01-25"
    )
    await service.apply_event(event="user_added", max_chat_id="7788")
    await service.apply_event(event="user_removed", max_chat_id="7788")
    await service.apply_event(event="user_removed", max_chat_id="7788")

    chat = (await _chats(db_session))[0]
    assert chat.title == "ИКБО-01-25"
    assert chat.participants_count == 30


@pytest.mark.asyncio
async def test_a_fresh_snapshot_beats_the_counter_arithmetic(db_session):
    """Пропущенные события уводят счётчик в сторону — снимок его выправляет."""
    db_session.add(Conversation(name="Чат", max_chat_id="7788", participants_count=5))
    await db_session.flush()

    await _service(db_session).apply_event(
        event="user_added", max_chat_id="7788", chat=_snapshot(participants=31)
    )

    assert (await _chats(db_session))[0].participants_count == 31


@pytest.mark.asyncio
async def test_an_unknown_event_is_ignored_not_refused(db_session):
    assert (
        await _service(db_session).apply_event(event="message_pinned", max_chat_id="1")
        == "ignored"
    )


@pytest.mark.asyncio
async def test_binding_a_study_group_stores_a_title_snapshot(db_session):
    users_client = FakeUsersClient(db_session)
    users_client.add_study_group(10, "ИКБО-01-24")
    db_session.add(Conversation(name="Чат", max_chat_id="7788"))
    await db_session.flush()
    service = _service(db_session, users_client=users_client)

    result = await service.bind_study_group(1, 10, actor_name="admin")

    assert result["study_group_id"] == 10
    assert result["study_group_title"] == "ИКБО-01-24"


@pytest.mark.asyncio
async def test_a_group_can_hold_only_one_chat(db_session):
    users_client = FakeUsersClient(db_session)
    users_client.add_study_group(10, "ИКБО-01-24")
    db_session.add(Conversation(name="Первый", max_chat_id="1"))
    db_session.add(Conversation(name="Второй", max_chat_id="2"))
    await db_session.flush()
    service = _service(db_session, users_client=users_client)

    await service.bind_study_group(1, 10, actor_name="admin")

    with pytest.raises(ChatError, match="уже привязан"):
        await service.bind_study_group(2, 10, actor_name="admin")


@pytest.mark.asyncio
async def test_binding_to_a_missing_group_is_refused(db_session):
    db_session.add(Conversation(name="Чат", max_chat_id="7788"))
    await db_session.flush()
    service = _service(db_session)

    with pytest.raises(ChatError, match="не найдена"):
        await service.bind_study_group(1, 999, actor_name="admin")


@pytest.mark.asyncio
async def test_unbinding_clears_the_snapshot(db_session):
    users_client = FakeUsersClient(db_session)
    users_client.add_study_group(10, "ИКБО-01-24")
    db_session.add(Conversation(name="Чат", max_chat_id="7788"))
    await db_session.flush()
    service = _service(db_session, users_client=users_client)
    await service.bind_study_group(1, 10, actor_name="admin")

    result = await service.bind_study_group(1, None, actor_name="admin")

    assert result["study_group_id"] is None
    assert result["study_group_title"] == ""


@pytest.mark.asyncio
async def test_a_duplicate_max_chat_id_is_refused(db_session):
    service = _service(db_session, FakeMaxClient([]))
    await service.create_chat("Первый", "7788", actor_name="admin")

    with pytest.raises(ChatError, match="уже заведён"):
        await service.create_chat("Второй", "7788", actor_name="admin")


@pytest.mark.asyncio
async def test_a_manually_created_chat_is_verified_immediately(db_session):
    """Опечатку в chat_id надо видеть сразу, а не из упавшей рассылки."""
    service = _service(db_session, FakeMaxClient([_snapshot()]))

    created = await service.create_chat("Мой чат", "7788", actor_name="admin")

    assert created["max_chat_id"] == "7788"
    chat = (await _chats(db_session))[0]
    assert chat.bot_status == CHAT_BOT_ACTIVE
    assert chat.title == "ИКБО-01-24"


@pytest.mark.asyncio
async def test_changing_the_chat_id_resets_what_was_read_from_the_old_one(db_session):
    service = _service(db_session, FakeMaxClient([_snapshot()]))
    await service.create_chat("Мой чат", "7788", actor_name="admin")

    await service.update_chat(1, max_chat_id="9999", actor_name="admin")

    chat = (await _chats(db_session))[0]
    assert chat.bot_status == CHAT_BOT_UNKNOWN
    assert chat.is_active is False
