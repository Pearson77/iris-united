"""Снимок принадлежности профиля для sender-service.

sender-service не может присоединить таблицы users-service, поэтому область
видимости диалога он хранит снимком. Ключевое требование к этому эндпоинту:
у студента подразделение достаётся цепочкой группа -> направление -> подразделение,
а не из `profile_subdivisions`, где его нет.
"""

import pytest

from src.api.routers.internal import ScopeInfoIn, profiles_scope_info
from src.db.models import (
    EMPLOYEE_ROLE,
    STUDENT_ROLE,
    Direction,
    StudyGroup,
    Subdivision,
)
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository


async def _seed_roles(session) -> dict[str, int]:
    roles = RoleRepository(session)
    await roles.ensure_seed()
    await session.commit()
    return {
        STUDENT_ROLE: (await roles.get_by_code(STUDENT_ROLE)).id,
        EMPLOYEE_ROLE: (await roles.get_by_code(EMPLOYEE_ROLE)).id,
    }


async def _make_group(session) -> tuple[StudyGroup, int]:
    subdivision = Subdivision(name="Кафедра ИП", slug="sub-scope", type="department")
    session.add(subdivision)
    await session.flush()
    direction = Direction(
        name="Направление", slug="dir-scope", subdivision_id=subdivision.id
    )
    session.add(direction)
    await session.flush()
    group = StudyGroup(title="ИП-101", slug="grp-scope", direction_id=direction.id)
    session.add(group)
    await session.flush()
    return group, subdivision.id


@pytest.mark.asyncio
async def test_student_subdivision_comes_from_the_study_group(db_session):
    roles = await _seed_roles(db_session)
    group, subdivision_id = await _make_group(db_session)
    repo = ProfileRepository(db_session)
    student = await repo.create(
        full_name="Иванов Иван Иванович", max_user_id=555, study_group_id=group.id
    )
    await repo.set_roles(student, [roles[STUDENT_ROLE]])
    student_id, group_id = student.id, group.id
    await db_session.commit()
    db_session.expire_all()

    payload = await profiles_scope_info(
        ScopeInfoIn(profile_ids=[student_id]), session=db_session
    )

    item = payload["items"][0]
    assert item["kind"] == "student"
    assert item["study_group_id"] == group_id
    assert item["study_group_title"] == "ИП-101"
    assert item["subdivision_ids"] == [subdivision_id]
    assert item["study_group_subdivision_id"] == subdivision_id
    assert item["max_user_id"] == 555


@pytest.mark.asyncio
async def test_employee_subdivisions_come_from_memberships(db_session):
    roles = await _seed_roles(db_session)
    _group, subdivision_id = await _make_group(db_session)
    repo = ProfileRepository(db_session)
    employee = await repo.create(full_name="Петров Пётр", telegram_user_id=42)
    await repo.set_roles(employee, [roles[EMPLOYEE_ROLE]])
    await repo.set_subdivisions(employee, [subdivision_id])
    employee_id = employee.id
    await db_session.commit()
    db_session.expire_all()

    payload = await profiles_scope_info(
        ScopeInfoIn(profile_ids=[employee_id]), session=db_session
    )

    item = payload["items"][0]
    assert item["kind"] == "employee"
    assert item["study_group_id"] is None
    assert item["study_group_subdivision_id"] is None
    assert item["subdivision_ids"] == [subdivision_id]
    assert item["telegram_user_id"] == 42


@pytest.mark.asyncio
async def test_unknown_and_empty_requests_return_nothing(db_session):
    await _seed_roles(db_session)

    assert (await profiles_scope_info(ScopeInfoIn(), session=db_session))["items"] == []
    missing = await profiles_scope_info(
        ScopeInfoIn(profile_ids=[9999]), session=db_session
    )
    assert missing["items"] == []
