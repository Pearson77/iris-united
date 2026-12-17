"""`{my_max_profile}` в рассылке: профиль автора попадает в план и в сообщение.

Ссылка снимается один раз при построении плана (`recipient_meta`) и оттуда идёт и
в отправку, и в правку отправленного — как `{chat_link}` получателя. Иначе
отложенная рассылка подставила бы то, что стало правдой к моменту отправки, а не
то, что автор видел, когда её собирал.
"""

import pytest

from src.repositories.employee_repository import EmployeeRepository
from tests.conftest import FakeUsersClient, make_broadcast_service
from tests.test_broadcast_delivery_plan import RecordingClient


async def _author_and_recipient(db_session):
    """Автор и получатель — оба с привязкой MAX: у автора она нужна для ссылки."""
    employees = EmployeeRepository(db_session)
    author = await employees.create(
        max_user_id=900, full_name="Веселова Мария Владимировна"
    )
    recipient = await employees.create(
        max_user_id=101, full_name="Студентов Пётр Петрович"
    )
    await db_session.flush()
    return author, recipient


@pytest.mark.asyncio
async def test_author_profile_is_planned_and_rendered(db_session):
    users_client = FakeUsersClient(db_session)
    author, recipient = await _author_and_recipient(db_session)
    users_client.max_display_names[author.id] = "Мария Веселова"
    users_client.max_display_names[recipient.id] = "Пётр Студентов"

    client = RecordingClient()
    service = make_broadcast_service(db_session, client, users_client=users_client)

    created = await service.create(
        title="Broadcast",
        content="Вопросы: {my_max_profile}",
        scheduled_at=None,
        target_type="person",
        target_ids=[recipient.id],
        targets=[{"type": "person", "ids": [recipient.id]}],
        buttons=[],
        created_by="alekhina",
        created_by_id=author.id,
    )

    broadcast = await service.broadcast_repo.get_by_id(created["id"])
    plan = next(iter(broadcast.delivery_plans))
    assert plan.recipient_meta.get("author_max_user_id") == 900
    assert plan.recipient_meta.get("author_max_display_name") == "Мария Веселова"

    await service.send(db_session, created["id"])
    texts = {call["target"]["user_id"]: call["text"] for call in client.calls}
    assert texts[101] == 'Вопросы: <a href="max://user/900">Мария Веселова</a>'


@pytest.mark.asyncio
async def test_author_without_max_leaves_placeholder_empty(db_session):
    """У автора без привязки MAX подставлять нечего — как и у `{max_profile_link}`."""
    users_client = FakeUsersClient(db_session)
    employees = EmployeeRepository(db_session)
    # max_user_id — обязательная колонка таблицы сотрудников, поэтому «нет
    # привязки» изображается отсутствием подписи профиля: ссылку без неё не
    # собрать, и это ровно тот случай, что отдаёт users-service.
    author = await employees.create(max_user_id=900, full_name="Автор Без MAX")
    recipient = await employees.create(max_user_id=101, full_name="Студентов Пётр")
    await db_session.flush()
    users_client.max_display_names[author.id] = ""

    client = RecordingClient()
    service = make_broadcast_service(db_session, client, users_client=users_client)

    created = await service.create(
        title="Broadcast",
        content="Вопросы: {my_max_profile}",
        scheduled_at=None,
        target_type="person",
        target_ids=[recipient.id],
        targets=[{"type": "person", "ids": [recipient.id]}],
        buttons=[],
        created_by="author",
        created_by_id=author.id,
    )

    await service.send(db_session, created["id"])
    texts = {call["target"]["user_id"]: call["text"] for call in client.calls}
    assert texts[101] == "Вопросы: "
