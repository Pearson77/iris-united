"""Сопоставление ответственного за мероприятие с профилем сотрудника.

Найденный профиль получает право вести мероприятие, поэтому проверяется
прежде всего то, чего матчинг делать не должен: цеплять студента,
однофамильца или человека с опечаткой в фамилии.
"""

from __future__ import annotations

import pytest

from src.api.routers.internal import MatchStaffIn, StaffNameIn, match_staff
from src.db.models import EMPLOYEE_ROLE, STUDENT_ROLE, ProfileSubdivision, Subdivision
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.services.staff_matching import (
    MATCH_AMBIGUOUS,
    MATCH_MATCHED,
    MATCH_NOT_FOUND,
    strip_position,
)


async def _seed(session) -> dict:
    roles = RoleRepository(session)
    await roles.ensure_seed()
    employee = (await roles.get_by_code(EMPLOYEE_ROLE)).id
    student = (await roles.get_by_code(STUDENT_ROLE)).id

    cat = Subdivision(name="Кафедра ЦАТ", slug="cat-staff", type="department")
    ip = Subdivision(name="Кафедра ИП", slug="ip-staff", type="department")
    session.add_all([cat, ip])
    await session.flush()

    repo = ProfileRepository(session)

    async def person(full_name: str, role: int, subdivision: int | None = None, active=True):
        profile = await repo.create(full_name=full_name, is_active=active)
        await repo.set_roles(profile, [role])
        if subdivision is not None:
            session.add(ProfileSubdivision(profile_id=profile.id, subdivision_id=subdivision))
            await session.flush()
        return profile.id

    ids = {
        "petrov": await person("Петров Пётр Петрович", employee, cat.id),
        "ivanov_cat": await person("Иванов Иван Иванович", employee, cat.id),
        "ivanov_ip": await person("Иванов Илья Игоревич", employee, ip.id),
        "sidorov_student": await person("Сидоров Семён Семёнович", student),
        "orlov_retired": await person("Орлов Олег Олегович", employee, cat.id, active=False),
        "cat": cat.id,
        "ip": ip.id,
    }
    await session.commit()
    return ids


async def _match(session, full_name: str, subdivision_id: int | None = None) -> dict:
    body = MatchStaffIn(
        items=[StaffNameIn(full_name=full_name, subdivision_id=subdivision_id, key="k")]
    )
    return (await match_staff(body, session))["items"][0]


@pytest.mark.asyncio
async def test_full_name_resolves_an_employee(db_session):
    ids = await _seed(db_session)
    result = await _match(db_session, "Петров Пётр Петрович")
    assert result["match_status"] == MATCH_MATCHED
    assert result["profile_id"] == ids["petrov"]
    assert result["key"] == "k"


@pytest.mark.asyncio
async def test_initials_and_position_resolve_an_employee(db_session):
    ids = await _seed(db_session)
    result = await _match(db_session, "доц. Петров П.П.")
    assert result["match_status"] == MATCH_MATCHED
    assert result["profile_id"] == ids["petrov"]
    assert result["full_name"] == "Петров Пётр Петрович"


@pytest.mark.asyncio
async def test_namesakes_are_told_apart_by_the_event_subdivision(db_session):
    ids = await _seed(db_session)
    # «Иванов И.И.» подходит обоим Ивановым: без кафедры это не выбор.
    assert (await _match(db_session, "Иванов И.И."))["match_status"] == MATCH_AMBIGUOUS
    result = await _match(db_session, "Иванов И.И.", ids["ip"])
    assert result["match_status"] == MATCH_MATCHED
    assert result["profile_id"] == ids["ivanov_ip"]


@pytest.mark.asyncio
async def test_students_inactive_and_typos_are_not_matched(db_session):
    await _seed(db_session)
    assert (await _match(db_session, "Сидоров Семён Семёнович"))["match_status"] == MATCH_NOT_FOUND
    assert (await _match(db_session, "Орлов Олег Олегович"))["match_status"] == MATCH_NOT_FOUND
    # Опечатку участникам прощаем, ответственному — нет: совпадение даёт права.
    assert (await _match(db_session, "Петро Пётр Петрович"))["match_status"] == MATCH_NOT_FOUND
    assert (await _match(db_session, ""))["match_status"] == MATCH_NOT_FOUND


def test_strip_position_keeps_only_the_name():
    assert strip_position("ст. преп. Иванов И.И.") == "Иванов И.И."
    assert strip_position("к.т.н., доцент Петров Пётр Петрович") == "Петров Пётр Петрович"
    assert strip_position("Иванов И.И.") == "Иванов И.И."
