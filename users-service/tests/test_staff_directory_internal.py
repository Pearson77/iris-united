"""Справочник сотрудников для science-service.

Проверяется то, на чём держится доступ: студенты в справочник не попадают,
фильтр по подразделениям сужает, а пустая область не превращается в весь штат.
"""

from __future__ import annotations

import pytest

from src.api.routers.internal import StaffDirectoryIn, staff_directory
from src.db.models import EMPLOYEE_ROLE, STUDENT_ROLE, ProfileSubdivision, Subdivision
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository


async def _seed(session) -> dict:
    roles = RoleRepository(session)
    await roles.ensure_seed()
    employee = (await roles.get_by_code(EMPLOYEE_ROLE)).id
    student = (await roles.get_by_code(STUDENT_ROLE)).id
    student_curator = (await roles.get_by_code("student_curator")).id

    cat = Subdivision(name="Кафедра ЦАТ", slug="cat-dir", type="department")
    ip = Subdivision(name="Кафедра ИП", slug="ip-dir", type="department")
    session.add_all([cat, ip])
    await session.flush()
    repo = ProfileRepository(session)

    async def person(full_name, role_ids, subdivision=None, active=True):
        surname, first, patronymic = (full_name.split() + ["", "", ""])[:3]
        profile = await repo.create(
            full_name=full_name,
            surname=surname,
            first_name=first,
            patronymic=patronymic,
            is_active=active,
        )
        await repo.set_roles(profile, role_ids)
        if subdivision is not None:
            session.add(ProfileSubdivision(profile_id=profile.id, subdivision_id=subdivision))
            await session.flush()
        return profile.id

    ids = {
        "petrov": await person("Петров Пётр Петрович", [employee], cat.id),
        "ivanova": await person("Иванова Ирина Игоревна", [employee], ip.id),
        "student": await person("Сидоров Семён Семёнович", [student], cat.id),
        "student_curator": await person(
            "Орлова Ольга Олеговна", [student, student_curator], cat.id
        ),
        "retired": await person("Кузнецов Кирилл Котович", [employee], cat.id, active=False),
        "cat": cat.id,
        "ip": ip.id,
    }
    await session.commit()
    return ids


@pytest.mark.asyncio
async def test_staff_directory_lists_only_active_staff(db_session):
    ids = await _seed(db_session)
    result = await staff_directory(StaffDirectoryIn(), db_session)
    profile_ids = {item["profile_id"] for item in result["items"]}
    assert ids["petrov"] in profile_ids and ids["ivanova"] in profile_ids
    assert ids["student"] not in profile_ids
    assert ids["student_curator"] not in profile_ids
    assert ids["retired"] not in profile_ids
    petrov = next(i for i in result["items"] if i["profile_id"] == ids["petrov"])
    assert petrov["surname"] == "Петров"
    assert petrov["first_name"] == "Пётр"
    assert petrov["subdivision_ids"] == [ids["cat"]]
    assert set(petrov) == {
        "profile_id", "surname", "first_name", "patronymic", "full_name", "subdivision_ids",
    }


@pytest.mark.asyncio
async def test_staff_directory_filters_by_subdivision(db_session):
    ids = await _seed(db_session)
    result = await staff_directory(StaffDirectoryIn(subdivision_ids=[ids["ip"]]), db_session)
    assert [item["profile_id"] for item in result["items"]] == [ids["ivanova"]]


@pytest.mark.asyncio
async def test_empty_scope_never_becomes_whole_staff(db_session):
    await _seed(db_session)
    result = await staff_directory(StaffDirectoryIn(subdivision_ids=[]), db_session)
    assert result["items"] == []


@pytest.mark.asyncio
async def test_staff_directory_filters_by_profile_ids(db_session):
    ids = await _seed(db_session)
    result = await staff_directory(
        StaffDirectoryIn(profile_ids=[ids["petrov"], ids["student"]]), db_session
    )
    assert [item["profile_id"] for item in result["items"]] == [ids["petrov"]]
