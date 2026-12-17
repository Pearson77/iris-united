"""Одобрение заявки на регистрацию: `/internal/registration/approve`.

Заявку ведёт sender-service, а профиль заводится здесь. Проверяется ровно то, за что
этот маршрут отвечает: студент получает роль, группу и привязанный мессенджер, а
чужой или занятый профиль он занять не даёт. Гонку двух одобрений ловит UNIQUE, а не
проверка в коде, поэтому повторный вызов обязан отвечать отказом, а не падать.
"""

from __future__ import annotations

import pytest

from src.api.routers.internal import (
    RegistrationApproveIn,
    registration_approve,
)
from src.app_logger import ROUTING_KEY_ACTIONS, AppLogger, set_app_logger
from src.db.models import (
    CURATOR_ROLE,
    STUDENT_ROLE,
    Direction,
    MessengerAccount,
    StudyGroup,
    Subdivision,
)
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository


class FakePublisher:
    def __init__(self) -> None:
        self.messages: list[tuple[str, dict]] = []

    def publish(self, routing_key, payload):
        self.messages.append((routing_key, payload))
        return True

    def actions(self) -> list[dict]:
        return [
            payload
            for routing_key, payload in self.messages
            if routing_key == ROUTING_KEY_ACTIONS
        ]


@pytest.fixture
def fake_logger():
    fake = FakePublisher()
    set_app_logger(AppLogger("users", "amqp://rabbitmq", publisher=fake))
    try:
        yield fake
    finally:
        set_app_logger(None)


async def _seed_roles(session) -> dict[str, int]:
    roles = RoleRepository(session)
    await roles.ensure_seed()
    await session.commit()
    return {
        code: (await roles.get_by_code(code)).id
        for code in (CURATOR_ROLE, STUDENT_ROLE)
    }


async def _make_group(session, *, title: str = "ИКБО-01-24", slug: str = "a") -> int:
    subdivision = Subdivision(name="Кафедра ИП", slug=f"sub-{slug}", type="department")
    session.add(subdivision)
    await session.flush()
    direction = Direction(
        name="Направление", slug=f"dir-{slug}", subdivision_id=subdivision.id
    )
    session.add(direction)
    await session.flush()
    group = StudyGroup(title=title, slug=f"grp-{slug}", direction_id=direction.id)
    session.add(group)
    await session.flush()
    await session.commit()
    return group.id


async def _make_profile(session, full_name, role_ids, **kwargs) -> int:
    repo = ProfileRepository(session)
    profile = await repo.create(full_name=full_name, **kwargs)
    await repo.set_roles(profile, role_ids)
    profile_id = profile.id
    await session.commit()
    session.expire_all()
    return profile_id


def _body(**overrides) -> RegistrationApproveIn:
    payload = {
        "request_id": 7,
        "user_id": 555,
        "surname": "Петров",
        "first_name": "Пётр",
        "patronymic": "Петрович",
        "actor_id": 1,
        "actor_name": "admin",
    }
    payload.update(overrides)
    return RegistrationApproveIn(**payload)


@pytest.mark.asyncio
async def test_approve_creates_student_with_group_and_binding(db_session, fake_logger):
    await _seed_roles(db_session)
    group_id = await _make_group(db_session)

    result = await registration_approve(
        _body(study_group_id=group_id), session=db_session
    )

    assert result["status"] == "ok"
    assert result["created"] is True
    assert result["study_group_title"] == "ИКБО-01-24"
    profile = await ProfileRepository(db_session).get_by_id(result["profile_id"])
    assert profile.full_name == "Петров Пётр Петрович"
    assert profile.role_codes == [STUDENT_ROLE]
    assert profile.study_group_id == group_id
    assert profile.max_user_id == 555
    assert profile.is_active is True


@pytest.mark.asyncio
async def test_approve_records_the_messenger_account_snapshot(db_session, fake_logger):
    await _seed_roles(db_session)
    db_session.add(MessengerAccount(channel="max", user_id=555, display_name="Пётр"))
    await db_session.commit()

    result = await registration_approve(_body(), session=db_session)

    account = await db_session.get(MessengerAccount, 1)
    assert account.profile_id == result["profile_id"]


@pytest.mark.asyncio
async def test_approve_journals_the_decision_with_its_author(db_session, fake_logger):
    await _seed_roles(db_session)

    await registration_approve(_body(), session=db_session)

    action = fake_logger.actions()[-1]
    assert action["action"] == "registration_request_approve"
    assert action["actor_name"] == "admin"
    assert action["details_json"]["created"] is True
    assert action["details_json"]["request_id"] == 7


@pytest.mark.asyncio
async def test_personal_number_is_dropped_while_hiding_is_on(db_session, fake_logger):
    await _seed_roles(db_session)

    result = await registration_approve(
        _body(personal_number="24У0123"), session=db_session
    )

    profile = await ProfileRepository(db_session).get_by_id(result["profile_id"])
    assert profile.personal_number == ""


@pytest.mark.asyncio
async def test_personal_number_is_stored_when_hiding_is_off(
    db_session, fake_logger, personal_fields_visible
):
    await _seed_roles(db_session)

    result = await registration_approve(
        _body(personal_number="24У0123"), session=db_session
    )

    profile = await ProfileRepository(db_session).get_by_id(result["profile_id"])
    assert profile.personal_number == "24У0123"


@pytest.mark.asyncio
async def test_approve_links_an_existing_unbound_student(db_session, fake_logger):
    roles = await _seed_roles(db_session)
    group_id = await _make_group(db_session)
    profile_id = await _make_profile(
        db_session, "Петров Пётр Петрович", [roles[STUDENT_ROLE]]
    )

    result = await registration_approve(
        _body(profile_id=profile_id, study_group_id=group_id), session=db_session
    )

    assert result["status"] == "ok"
    assert result["created"] is False
    assert result["profile_id"] == profile_id
    profile = await ProfileRepository(db_session).get_by_id(profile_id)
    assert profile.max_user_id == 555
    assert profile.study_group_id == group_id


@pytest.mark.asyncio
async def test_linking_keeps_the_group_when_the_admin_left_it_blank(
    db_session, fake_logger
):
    roles = await _seed_roles(db_session)
    group_id = await _make_group(db_session)
    repo = ProfileRepository(db_session)
    profile = await repo.create(full_name="Петров Пётр Петрович")
    await repo.set_roles(profile, [roles[STUDENT_ROLE]])
    await repo.set_study_group(profile, group_id)
    profile_id = profile.id
    await db_session.commit()
    db_session.expire_all()

    result = await registration_approve(
        _body(profile_id=profile_id), session=db_session
    )

    assert result["study_group_title"] == "ИКБО-01-24"
    refreshed = await ProfileRepository(db_session).get_by_id(profile_id)
    assert refreshed.study_group_id == group_id


@pytest.mark.asyncio
async def test_approve_refuses_a_missing_profile(db_session, fake_logger):
    await _seed_roles(db_session)

    result = await registration_approve(_body(profile_id=404), session=db_session)

    assert result["status"] == "not_found"


@pytest.mark.asyncio
async def test_approve_refuses_a_staff_profile(db_session, fake_logger):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )

    result = await registration_approve(
        _body(profile_id=profile_id), session=db_session
    )

    assert result["status"] == "ineligible"


@pytest.mark.asyncio
async def test_approve_refuses_a_disabled_profile(db_session, fake_logger):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Петров Пётр Петрович", [roles[STUDENT_ROLE]], is_active=False
    )

    result = await registration_approve(
        _body(profile_id=profile_id), session=db_session
    )

    assert result["status"] == "ineligible"


@pytest.mark.asyncio
async def test_approve_refuses_a_profile_bound_to_someone_else(db_session, fake_logger):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session,
        "Петров Пётр Петрович",
        [roles[STUDENT_ROLE]],
        max_user_id=999,
    )

    result = await registration_approve(
        _body(profile_id=profile_id), session=db_session
    )

    assert result["status"] == "conflict"
    assert result["reason"] == "target_already_linked"


@pytest.mark.asyncio
async def test_approve_names_the_profile_that_already_holds_the_messenger_id(
    db_session, fake_logger
):
    roles = await _seed_roles(db_session)
    holder_id = await _make_profile(
        db_session,
        "Петров Пётр Петрович",
        [roles[STUDENT_ROLE]],
        max_user_id=555,
    )

    result = await registration_approve(_body(), session=db_session)

    assert result["status"] == "conflict"
    assert result["reason"] == "messenger_id_in_use"
    # Держателя называем намеренно: по нему sender закрывает заявку, не спрашивая
    # администратора второй раз.
    assert result["profile_id"] == holder_id
    assert result["full_name"] == "Петров Пётр Петрович"


@pytest.mark.asyncio
async def test_second_approve_of_the_same_request_conflicts(db_session, fake_logger):
    await _seed_roles(db_session)

    first = await registration_approve(_body(), session=db_session)
    second = await registration_approve(_body(), session=db_session)

    assert first["status"] == "ok"
    assert second["status"] == "conflict"
    assert second["profile_id"] == first["profile_id"]


@pytest.mark.asyncio
async def test_approve_refuses_an_unknown_group(db_session, fake_logger):
    await _seed_roles(db_session)

    result = await registration_approve(_body(study_group_id=404), session=db_session)

    assert result["status"] == "invalid_group"


@pytest.mark.asyncio
async def test_approve_refuses_an_empty_name(db_session, fake_logger):
    await _seed_roles(db_session)

    result = await registration_approve(
        _body(surname="", first_name="", patronymic=""), session=db_session
    )

    assert result["status"] == "invalid"
    assert result["reason"] == "empty_name"


@pytest.mark.asyncio
async def test_approve_refuses_an_unknown_funding_type(db_session, fake_logger):
    await _seed_roles(db_session)

    result = await registration_approve(
        _body(funding_type="grant"), session=db_session
    )

    assert result["status"] == "invalid"
    assert result["reason"] == "invalid_funding_type"
