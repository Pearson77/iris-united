"""Переписка с ботом: запись сообщений и отправка от лица бота.

Главное, что здесь проверяется, — история не теряется и не задваивается: вебхук
мессенджера приходит по несколько раз, а регистрация меняет профильный снимок,
не меняя ключ и историю аккаунта.
"""

import pytest

from src.db.models import (
    DIALOG_DIRECTION_IN,
    DIALOG_DIRECTION_OUT,
    DIALOG_MESSAGE_AUTO,
    DIALOG_MESSAGE_BROADCAST,
    DIALOG_MESSAGE_EVENT,
    dialog_key_for_messenger,
)
from src.repositories.dialog_repository import DialogRepository
from src.services.channels import ChannelRegistry
from src.services.dialog_service import DialogService


class StubUsersClient:
    """Отдаёт профили по идентификатору мессенджера и снимок принадлежности."""

    def __init__(self) -> None:
        self.bindings: dict[tuple[str, int], int] = {}
        self.scope: dict[int, dict] = {}

    def bind(self, channel: str, user_id: int, profile_id: int) -> None:
        self.bindings[(channel, user_id)] = profile_id

    def unbind(self, channel: str, user_id: int) -> None:
        self.bindings.pop((channel, user_id), None)

    async def get_profile_by_messenger(self, user_id, *, channel="max"):
        profile_id = self.bindings.get((channel, int(user_id)))
        if profile_id is None:
            return None
        info = self.scope.get(profile_id, {})
        return {
            "profile_id": profile_id,
            "full_name": info.get("full_name", ""),
            "max_user_id": user_id if channel == "max" else None,
            "telegram_user_id": user_id if channel == "telegram" else None,
        }

    async def get_profiles_scope_info(self, profile_ids):
        return {pid: self.scope[pid] for pid in profile_ids if pid in self.scope}


class RecordingChannelClient:
    def __init__(self) -> None:
        self.sent: list[tuple[dict, str]] = []

    async def send_message(self, target, text, attachments=None, keyboard=None):
        self.sent.append((target, text))
        return {"body": {"mid": f"mid-{len(self.sent)}"}}


def make_service(db_session, users_client=None, client=None) -> DialogService:
    return DialogService(
        DialogRepository(db_session),
        users_client=users_client,
        channels=ChannelRegistry.max_only(client) if client else None,
    )


# --- входящие ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_inbound_from_unbound_user_creates_a_thread(db_session):
    service = make_service(db_session, StubUsersClient())

    await service.record_inbound(
        channel="max", user_id=777, text="Здравствуйте", external_message_id="m1"
    )

    dialog = await service.repo.get_by_key(dialog_key_for_messenger("max", 777))
    assert dialog is not None
    assert dialog.profile_id is None
    assert dialog.unread_count == 1
    assert dialog.last_direction == DIALOG_DIRECTION_IN
    assert dialog.last_message_preview == "Здравствуйте"

    messages = await service.repo.messages(dialog.id)
    assert [m.text_body for m in messages] == ["Здравствуйте"]
    assert messages[0].status == "received"


@pytest.mark.asyncio
async def test_inbound_is_idempotent_by_external_key(db_session):
    service = make_service(db_session, StubUsersClient())

    await service.record_inbound(channel="max", user_id=1, text="раз", external_message_id="m1")
    repeated = await service.record_inbound(
        channel="max", user_id=1, text="раз", external_message_id="m1"
    )

    assert repeated is None
    dialog = await service.repo.get_by_key(dialog_key_for_messenger("max", 1))
    assert len(await service.repo.messages(dialog.id)) == 1
    # Повтор вебхука не должен добавлять и непрочитанное.
    assert dialog.unread_count == 1


@pytest.mark.asyncio
async def test_inbound_from_bound_user_keeps_the_messenger_thread(db_session):
    users = StubUsersClient()
    users.bind("max", 42, 100)
    users.scope[100] = {
        "profile_id": 100,
        "full_name": "Иванов Иван",
        "kind": "student",
        "study_group_id": 7,
        "study_group_title": "ИС-21",
        "subdivision_ids": [3],
        "max_user_id": 42,
        "telegram_user_id": None,
    }
    service = make_service(db_session, users)

    await service.record_inbound(channel="max", user_id=42, text="привет")

    dialog = await service.repo.get_by_key(dialog_key_for_messenger("max", 42))
    assert dialog is not None
    assert dialog.counterpart_name == "Иванов Иван"
    assert dialog.study_group_id == 7
    assert dialog.subdivision_ids == [3]


@pytest.mark.asyncio
async def test_thread_keeps_its_identity_after_binding(db_session):
    users = StubUsersClient()
    service = make_service(db_session, users)

    await service.record_inbound(channel="max", user_id=55, text="до регистрации")
    before = await service.repo.get_by_key(dialog_key_for_messenger("max", 55))

    # Человек прошёл регистрацию: меняется профильный снимок, но не сам тред.
    users.bind("max", 55, 200)
    users.scope[200] = {
        "profile_id": 200,
        "full_name": "Петров Пётр",
        "kind": "employee",
        "study_group_id": None,
        "study_group_title": "",
        "subdivision_ids": [1, 2],
        "max_user_id": 55,
        "telegram_user_id": None,
    }
    await service.merge_after_bind(profile_id=200, channel="max", user_id=55)
    await service.record_inbound(channel="max", user_id=55, text="после регистрации")

    dialog = await service.repo.get_by_key(dialog_key_for_messenger("max", 55))
    assert dialog.id == before.id
    assert dialog.profile_id == 200
    texts = [m.text_body for m in await service.repo.messages(dialog.id)]
    assert sorted(texts) == ["до регистрации", "после регистрации"]
    assert dialog.subdivision_ids == [1, 2]


@pytest.mark.asyncio
async def test_rebinding_changes_counterpart_but_keeps_max_dialog(db_session):
    users = StubUsersClient()
    users.bind("max", 55, 200)
    users.scope[200] = {
        "profile_id": 200,
        "full_name": "Первый Пользователь",
        "kind": "student",
        "role": "student",
        "role_name": "Студент",
        "study_group_id": 7,
        "study_group_title": "ИС-21",
        "subdivision_ids": [1],
        "max_user_id": 55,
        "telegram_user_id": None,
    }
    service = make_service(db_session, users)
    await service.record_inbound(channel="max", user_id=55, text="первое")
    dialog = await service.repo.get_by_key(dialog_key_for_messenger("max", 55))
    dialog_id = dialog.id

    users.bind("max", 55, 201)
    users.scope[201] = {
        "profile_id": 201,
        "full_name": "Второй Пользователь",
        "kind": "employee",
        "role": "curator",
        "role_name": "Куратор",
        "study_group_id": None,
        "study_group_title": "",
        "subdivision_ids": [2],
        "max_user_id": 55,
        "telegram_user_id": None,
    }
    await service.record_inbound(channel="max", user_id=55, text="второе")

    rebound = await service.repo.get_by_key(dialog_key_for_messenger("max", 55))
    assert rebound.id == dialog_id
    assert rebound.profile_id == 201
    assert rebound.counterpart_name == "Второй Пользователь"
    assert rebound.counterpart_role_name == "Куратор"
    assert rebound.subdivision_ids == [2]

    users.unbind("max", 55)
    await service.record_inbound(
        channel="max", user_id=55, text="без привязки", sender_name="Имя из MAX"
    )

    unbound = await service.repo.get_by_key(dialog_key_for_messenger("max", 55))
    assert unbound.id == dialog_id
    assert unbound.profile_id is None
    assert unbound.counterpart_name == "Имя из MAX"
    assert unbound.counterpart_role_name == ""
    assert unbound.subdivision_ids == []
    assert [m.text_body for m in await service.repo.messages(dialog_id)] == [
        "без привязки",
        "второе",
        "первое",
    ]


@pytest.mark.asyncio
async def test_manual_binding_change_moves_metadata_not_dialog_history(db_session):
    users = StubUsersClient()
    service = make_service(db_session, users)
    await service.record_inbound(channel="max", user_id=55, text="старый аккаунт")
    old_dialog = await service.repo.get_by_key(dialog_key_for_messenger("max", 55))
    old_dialog.profile_id = 200

    users.bind("max", 56, 200)
    users.scope[200] = {
        "profile_id": 200,
        "full_name": "Новый владелец",
        "kind": "employee",
        "role": "curator",
        "role_name": "Куратор",
        "study_group_id": None,
        "study_group_title": "",
        "subdivision_ids": [2],
        "max_user_id": 56,
        "telegram_user_id": None,
    }

    await service.apply_binding_change(
        profile_id=200,
        full_name="Новый владелец",
        channel="max",
        old_user_id=55,
        new_user_id=56,
    )

    detached = await service.repo.get_by_key(dialog_key_for_messenger("max", 55))
    attached = await service.repo.get_by_key(dialog_key_for_messenger("max", 56))
    assert detached.id == old_dialog.id
    assert detached.profile_id is None
    assert [m.text_body for m in await service.repo.messages(detached.id)] == [
        "старый аккаунт"
    ]
    assert attached.profile_id == 200
    assert attached.counterpart_name == "Новый владелец"
    assert attached.counterpart_role_name == "Куратор"


# --- исходящие --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_send_message_goes_to_the_messenger_and_into_the_feed(db_session):
    users = StubUsersClient()
    users.bind("max", 9, 300)
    users.scope[300] = {
        "profile_id": 300,
        "full_name": "Сидоров Сидор",
        "kind": "student",
        "study_group_id": 5,
        "study_group_title": "ИС-22",
        "subdivision_ids": [4],
        "max_user_id": 9,
        "telegram_user_id": None,
    }
    client = RecordingChannelClient()
    service = make_service(db_session, users, client)
    dialog = await service.ensure_messenger_dialog("max", 9, profile_id=300)

    result = await service.send_message(
        dialog, text="Ответ куратора", author_profile_id=11, author_name="Куратор"
    )

    assert client.sent == [({"user_id": 9}, "Ответ куратора")]
    assert not result.errors
    message = result.messages[0]
    assert message.direction == DIALOG_DIRECTION_OUT
    assert message.author_profile_id == 11
    assert message.external_message_id == "mid-1"
    # Исходящее не добавляет непрочитанного: его читает собеседник, а не сотрудник.
    assert dialog.unread_count == 0


@pytest.mark.asyncio
async def test_failed_send_is_recorded_as_a_failed_message(db_session):
    class FailingClient:
        async def send_message(self, target, text, attachments=None, keyboard=None):
            raise RuntimeError("мессенджер недоступен")

    users = StubUsersClient()
    service = make_service(db_session, users, FailingClient())
    dialog = await service.ensure_messenger_dialog("max", 12, profile_id=301)

    result = await service.send_message(
        dialog, text="Не дойдёт", author_profile_id=1, author_name="Куратор"
    )

    assert result.errors and "мессенджер недоступен" in result.errors[0]
    assert result.messages[0].status == "failed"


@pytest.mark.asyncio
async def test_send_without_a_configured_channel_reports_an_error(db_session):
    service = make_service(db_session, StubUsersClient(), RecordingChannelClient())
    dialog = await service.ensure_messenger_dialog("telegram", 13, profile_id=302)

    result = await service.send_message(
        dialog, text="Некуда", author_profile_id=1, author_name="Куратор"
    )

    assert not result.messages
    assert result.errors == ["У получателя нет привязанного мессенджера"]


@pytest.mark.asyncio
async def test_reply_cannot_cross_the_dialog_channel(db_session):
    users = StubUsersClient()
    users.bind("telegram", 70, 303)
    users.scope[303] = {
        "profile_id": 303,
        "full_name": "Двухканальный",
        "kind": "employee",
        "study_group_id": None,
        "study_group_title": "",
        "subdivision_ids": [],
        "max_user_id": 71,
        "telegram_user_id": 70,
    }
    service = make_service(db_session, users, RecordingChannelClient())
    await service.record_inbound(channel="telegram", user_id=70, text="из телеграма")
    dialog = await service.repo.get_by_key(dialog_key_for_messenger("telegram", 70))

    assert dialog.last_channel == "telegram"
    assert service.channels_for(dialog, "max") == []


@pytest.mark.asyncio
async def test_feed_signs_a_message_with_the_full_name_of_its_author(db_session):
    """Подпись автора собирается из справочника, а не из логина учётки.

    В сообщении лежит `X-User-Name` от api-gateway — логин; интерфейсу нужно ФИО,
    из которого он делает «Фамилия И.О.» и ссылку на карточку.
    """
    users = StubUsersClient()
    users.bind("max", 9, 300)
    users.scope[300] = {
        "profile_id": 300,
        "full_name": "Сидоров Сидор",
        "kind": "student",
        "study_group_id": 5,
        "study_group_title": "ИС-22",
        "subdivision_ids": [4],
        "max_user_id": 9,
        "telegram_user_id": None,
    }
    users.scope[11] = {
        "profile_id": 11,
        "full_name": "Веселов Михаил Алексеевич",
        "kind": "employee",
        "study_group_id": None,
        "study_group_title": "",
        "subdivision_ids": [4],
        "max_user_id": None,
        "telegram_user_id": None,
    }
    service = make_service(db_session, users, RecordingChannelClient())
    dialog = await service.ensure_messenger_dialog("max", 9, profile_id=300)

    result = await service.send_message(
        dialog, text="Ответ куратора", author_profile_id=11, author_name="alekhin"
    )
    authors = await service.author_names(result.messages)

    assert service.serialize_message(result.messages[0], authors)["author"] == {
        "profile_id": 11,
        "name": "alekhin",
        "full_name": "Веселов Михаил Алексеевич",
    }


@pytest.mark.asyncio
async def test_author_without_a_profile_keeps_what_the_message_stored(db_session):
    """Профиль автора могли удалить — тогда подписью остаётся сохранённый логин."""
    users = StubUsersClient()
    users.bind("max", 9, 310)
    service = make_service(db_session, users, RecordingChannelClient())
    dialog = await service.ensure_messenger_dialog("max", 9, profile_id=310)

    result = await service.send_message(
        dialog, text="Ответ куратора", author_profile_id=11, author_name="alekhin"
    )
    authors = await service.author_names(result.messages)

    assert authors == {}
    author = service.serialize_message(result.messages[0], authors)["author"]
    assert author["name"] == "alekhin"
    assert author["full_name"] == ""


# --- прочие источники ленты -------------------------------------------------------------


@pytest.mark.asyncio
async def test_bot_reply_button_press_and_broadcast_land_in_the_feed(db_session):
    users = StubUsersClient()
    users.bind("max", 88, 400)
    users.scope[400] = {
        "profile_id": 400,
        "full_name": "Получатель",
        "kind": "student",
        "study_group_id": 2,
        "study_group_title": "ИС-23",
        "subdivision_ids": [6],
        "max_user_id": 88,
        "telegram_user_id": None,
    }
    service = make_service(db_session, users)

    await service.record_bot_reply(channel="max", user_id=88, text="Информация принята")
    await service.record_event(
        channel="max", user_id=88, text="Нажата кнопка «Пойду»", external_key="cb:1"
    )
    await service.record_broadcast_delivery(
        channel="max",
        profile_id=400,
        user_id=88,
        text="Всем студентам",
        broadcast_id=5,
        plan_id=9,
        author_profile_id=2,
        author_name="Деканат",
    )

    dialog = await service.repo.get_by_key(dialog_key_for_messenger("max", 88))
    kinds = {m.kind for m in await service.repo.messages(dialog.id)}
    assert kinds == {DIALOG_MESSAGE_AUTO, DIALOG_MESSAGE_EVENT, DIALOG_MESSAGE_BROADCAST}


@pytest.mark.asyncio
async def test_broadcast_mirror_is_written_once_per_delivery(db_session):
    users = StubUsersClient()
    service = make_service(db_session, users)

    first = await service.record_broadcast_delivery(
        channel="max",
        profile_id=401,
        user_id=401,
        text="Повтор",
        broadcast_id=5,
        plan_id=9,
    )
    repeated = await service.record_broadcast_delivery(
        channel="max",
        profile_id=401,
        user_id=401,
        text="Повтор",
        broadcast_id=5,
        plan_id=9,
    )

    assert first is not None and repeated is None


@pytest.mark.asyncio
async def test_marking_read_clears_the_counter(db_session):
    service = make_service(db_session, StubUsersClient())
    await service.record_inbound(channel="max", user_id=91, text="раз")
    await service.record_inbound(channel="max", user_id=91, text="два")
    dialog = await service.repo.get_by_key(dialog_key_for_messenger("max", 91))
    assert dialog.unread_count == 2

    await service.mark_read(dialog, actor_id=15)

    assert dialog.unread_count == 0
    assert dialog.last_read_by_profile_id == 15


# --- вызов администратора ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_help_flags_the_thread_and_leaves_a_trace(db_session):
    service = make_service(db_session, StubUsersClient())

    dialog = await service.request_admin_help(
        channel="max", user_id=91, text="Вызван администратор"
    )

    assert dialog.admin_help_requested_at is not None
    assert service.serialize_dialog(dialog)["admin_help"] is True
    messages = await service.repo.messages(dialog.id)
    assert [(m.kind, m.text_body) for m in messages] == [
        (DIALOG_MESSAGE_EVENT, "Вызван администратор")
    ]


@pytest.mark.asyncio
async def test_reading_the_thread_clears_the_admin_call(db_session):
    service = make_service(db_session, StubUsersClient())
    dialog = await service.request_admin_help(
        channel="max", user_id=91, text="Вызван администратор"
    )

    await service.mark_read(dialog, actor_id=15)

    assert dialog.admin_help_requested_at is None
    assert service.serialize_dialog(dialog)["admin_help"] is False


@pytest.mark.asyncio
async def test_answering_the_thread_clears_the_admin_call(db_session):
    client = RecordingChannelClient()
    users = StubUsersClient()
    users.bind("max", 91, 100)
    users.scope[100] = {"profile_id": 100, "full_name": "Петров Пётр", "kind": "student"}
    service = make_service(db_session, users, client)
    dialog = await service.request_admin_help(
        channel="max", user_id=91, text="Вызван администратор"
    )
    assert dialog.admin_help_requested_at is not None

    await service.send_message(
        dialog, text="Здравствуйте", author_profile_id=15, author_name="admin"
    )

    assert dialog.admin_help_requested_at is None


@pytest.mark.asyncio
async def test_only_admin_help_filter_narrows_the_list(db_session):
    service = make_service(db_session, StubUsersClient())
    await service.record_inbound(channel="max", user_id=1, text="просто вопрос")
    called = await service.request_admin_help(
        channel="max", user_id=2, text="Вызван администратор"
    )
    repo = DialogRepository(db_session)

    waiting = await repo.list(everything=True, only_admin_help=True)

    assert [d.id for d in waiting] == [called.id]
    assert await repo.count(everything=True, only_admin_help=True) == 1


@pytest.mark.asyncio
async def test_channel_pages_reach_every_dialog_without_mixing_tabs(db_session):
    service = make_service(db_session, StubUsersClient())
    for user_id in range(1, 66):
        await service.ensure_messenger_dialog(
            "max", user_id, refresh_scope=False
        )
    for user_id in range(1, 4):
        await service.ensure_messenger_dialog(
            "telegram", 1000 + user_id, refresh_scope=False
        )
    await db_session.commit()

    first = await service.repo.list(
        everything=True, channel="max", limit=50, offset=0
    )
    second = await service.repo.list(
        everything=True, channel="max", limit=50, offset=50
    )

    assert len(first) == 50
    assert len(second) == 15
    assert len({dialog.id for dialog in [*first, *second]}) == 65
    assert all(dialog.max_user_id is not None for dialog in [*first, *second])
    assert await service.repo.count(everything=True, channel="max") == 65
    assert await service.repo.count(everything=True, channel="telegram") == 3


# --- область видимости ------------------------------------------------------------------


async def _seed_scope_fixtures(db_session) -> dict[str, int]:
    """Три переписки: студент курируемой группы, сотрудник кафедры и аноним."""
    service = make_service(db_session, StubUsersClient())
    repo = service.repo
    student = await repo.create(
        dialog_key=dialog_key_for_messenger("max", 101),
        profile_id=1,
        counterpart_name="Студент",
        study_group_id=10,
        max_user_id=101,
    )
    employee = await repo.create(
        dialog_key=dialog_key_for_messenger("telegram", 202),
        profile_id=2,
        counterpart_name="Сотрудник",
        telegram_user_id=202,
    )
    await repo.set_subdivisions(employee, [20])
    stranger = await repo.create(
        dialog_key=dialog_key_for_messenger("max", 500),
        counterpart_name="Неизвестный",
        max_user_id=500,
    )
    await db_session.commit()
    return {"student": student.id, "employee": employee.id, "stranger": stranger.id}


@pytest.mark.asyncio
async def test_curator_sees_only_the_threads_of_curated_groups(db_session):
    ids = await _seed_scope_fixtures(db_session)
    repo = DialogRepository(db_session)

    visible = await repo.list(
        everything=False, subdivision_ids=None, study_group_ids={10}
    )

    assert [d.id for d in visible] == [ids["student"]]


@pytest.mark.asyncio
async def test_unit_scope_sees_the_threads_of_its_subdivision(db_session):
    ids = await _seed_scope_fixtures(db_session)
    repo = DialogRepository(db_session)

    visible = await repo.list(
        everything=False, subdivision_ids={20}, study_group_ids=set()
    )

    assert [d.id for d in visible] == [ids["employee"]]


@pytest.mark.asyncio
async def test_global_scope_sees_everything_including_unregistered(db_session):
    ids = await _seed_scope_fixtures(db_session)
    repo = DialogRepository(db_session)

    visible = await repo.list(everything=True)

    assert set(d.id for d in visible) == set(ids.values())
    assert await repo.count(everything=True) == 3


@pytest.mark.asyncio
async def test_empty_scope_sees_nothing(db_session):
    await _seed_scope_fixtures(db_session)
    repo = DialogRepository(db_session)

    assert await repo.list(everything=False, subdivision_ids=set(), study_group_ids=set()) == []
    assert await repo.count(everything=False, subdivision_ids=set(), study_group_ids=set()) == 0
