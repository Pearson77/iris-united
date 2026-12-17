"""Регистрация поступивших: ветка `audience="student"` в логине бота.

До появления кнопок «Куратор» / «Студент» логин был только для сотрудников: поиск
отбрасывал профили с одной лишь ролью «Студент», а привязка отвечала `ineligible`.
Теперь ветку выбирает нажатая кнопка, и обе стороны должны быть закрыты друг от
друга: студент не занимает профиль сотрудника, сотрудник не проходит студентом.
"""

from __future__ import annotations

import pytest

from src.api.routers.internal import (
    LoginBindIn,
    LoginCandidateIn,
    LoginSearchIn,
    login_bind,
    login_candidate,
    login_search,
)
from src.db.models import (
    CURATOR_ROLE,
    STUDENT_CURATOR_ROLE,
    STUDENT_ROLE,
)
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository


async def _seed_roles(session) -> dict[str, int]:
    roles = RoleRepository(session)
    await roles.ensure_seed()
    await session.commit()
    return {
        code: (await roles.get_by_code(code)).id
        for code in (CURATOR_ROLE, STUDENT_ROLE, STUDENT_CURATOR_ROLE)
    }


async def _make_profile(session, full_name: str, role_ids: list[int]) -> int:
    repo = ProfileRepository(session)
    profile = await repo.create(full_name=full_name)
    await repo.set_roles(profile, role_ids)
    profile_id = profile.id
    await session.commit()
    session.expire_all()
    return profile_id


@pytest.mark.asyncio
async def test_student_is_found_only_under_the_student_button(db_session):
    roles = await _seed_roles(db_session)
    await _make_profile(db_session, "Петров Пётр Петрович", [roles[STUDENT_ROLE]])

    as_student = await login_search(
        LoginSearchIn(full_name="Петров Пётр Петрович", audience="student"),
        session=db_session,
    )
    as_staff = await login_search(
        LoginSearchIn(full_name="Петров Пётр Петрович"), session=db_session
    )

    assert len(as_student["candidates"]) == 1
    assert as_staff["candidates"] == []


@pytest.mark.asyncio
async def test_student_without_patronymic_is_found_by_full_name(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Петров Пётр", [roles[STUDENT_ROLE]]
    )

    result = await login_search(
        LoginSearchIn(
            full_name="Петров Пётр Петрович",
            audience="student",
        ),
        session=db_session,
    )

    assert [candidate["profile_id"] for candidate in result["candidates"]] == [
        profile_id
    ]


@pytest.mark.asyncio
async def test_curator_is_not_offered_under_the_student_button(db_session):
    roles = await _seed_roles(db_session)
    await _make_profile(db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]])

    result = await login_search(
        LoginSearchIn(full_name="Иванов Иван Иванович", audience="student"),
        session=db_session,
    )

    assert result["candidates"] == []


@pytest.mark.asyncio
async def test_student_curator_passes_as_staff_by_two_word_name(db_session):
    """Куратор-студент вводит «Фамилия Имя» — отчества в его книге нет."""
    roles = await _seed_roles(db_session)
    await _make_profile(
        db_session,
        "Сидорова Анна",
        [roles[STUDENT_ROLE], roles[STUDENT_CURATOR_ROLE]],
    )

    result = await login_search(
        LoginSearchIn(full_name="Сидорова Анна"), session=db_session
    )

    assert [c["full_name"] for c in result["candidates"]] == ["Сидорова Анна"]


@pytest.mark.asyncio
async def test_student_binds_and_becomes_unavailable_for_a_second_account(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Петров Пётр Петрович", [roles[STUDENT_ROLE]]
    )

    bound = await login_bind(
        LoginBindIn(profile_id=profile_id, user_id=555, audience="student"),
        session=db_session,
    )
    assert bound["status"] == "ok"
    assert bound["profile"]["full_name"] == "Петров Пётр Петрович"

    db_session.expire_all()
    again = await login_search(
        LoginSearchIn(full_name="Петров Пётр Петрович", audience="student"),
        session=db_session,
    )
    assert again["candidates"] == []


@pytest.mark.asyncio
async def test_bind_refuses_a_student_profile_under_the_curator_button(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Петров Пётр Петрович", [roles[STUDENT_ROLE]]
    )

    refused = await login_bind(
        LoginBindIn(profile_id=profile_id, user_id=777), session=db_session
    )

    assert refused["status"] == "ineligible"


@pytest.mark.asyncio
async def test_bind_refuses_a_staff_profile_under_the_student_button(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Иванов Иван Иванович", [roles[CURATOR_ROLE]]
    )

    refused = await login_bind(
        LoginBindIn(profile_id=profile_id, user_id=778, audience="student"),
        session=db_session,
    )

    assert refused["status"] == "ineligible"


@pytest.mark.asyncio
async def test_candidate_lookup_respects_the_chosen_audience(db_session):
    roles = await _seed_roles(db_session)
    profile_id = await _make_profile(
        db_session, "Петров Пётр Петрович", [roles[STUDENT_ROLE]]
    )

    as_student = await login_candidate(
        LoginCandidateIn(profile_id=profile_id, audience="student"), session=db_session
    )
    as_staff = await login_candidate(
        LoginCandidateIn(profile_id=profile_id), session=db_session
    )

    assert as_student["candidate"]["profile_id"] == profile_id
    assert as_staff["candidate"] is None
