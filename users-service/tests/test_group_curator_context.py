from __future__ import annotations

import pytest

from src.db.models import (
    CURATOR_ROLE,
    STUDENT_CURATOR_ROLE,
    STUDENT_ROLE,
    CuratorGroup,
    MessengerAccount,
)
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.structure_repository import (
    DirectionRepository,
    StudyGroupRepository,
    SubdivisionRepository,
)
from src.services.group_curator_context import build_group_curator_contexts


@pytest.mark.asyncio
async def test_context_separates_roles_contacts_and_max_identity(db_session):
    await RoleRepository(db_session).ensure_seed()
    subdivisions = SubdivisionRepository(db_session)
    subdivision = await subdivisions.create(
        name="Кафедра", type="department", slug=await subdivisions.make_slug("Кафедра")
    )
    directions = DirectionRepository(db_session)
    direction = await directions.create(
        name="Направление",
        code="09.03.01",
        group_prefix="ЭФБО",
        slug=await directions.make_slug("Направление"),
        subdivision_id=subdivision.id,
    )
    groups = StudyGroupRepository(db_session)
    group = await groups.create(
        title="ЭФБО-01-26",
        slug=await groups.make_slug("ЭФБО-01-26"),
        direction_id=direction.id,
    )
    profiles = ProfileRepository(db_session)
    roles = RoleRepository(db_session)

    teacher = await profiles.create(
        full_name="Иванова Мария Петровна",
        surname="Иванова",
        first_name="Мария",
        patronymic="Петровна",
        max_user_id=101,
    )
    await profiles.set_roles(teacher, [(await roles.get_by_code(CURATOR_ROLE)).id])
    await profiles.set_contacts(teacher, [("email", "teacher@mirea.ru")])
    db_session.add(
        MessengerAccount(
            profile_id=teacher.id,
            channel="max",
            user_id=101,
            display_name="Мария Иванова",
        )
    )

    student = await profiles.create(
        full_name="Петров Иван Сергеевич",
        surname="Петров",
        first_name="Иван",
        patronymic="Сергеевич",
        max_user_id=202,
    )
    await profiles.set_roles(
        student, [(await roles.get_by_code(STUDENT_CURATOR_ROLE)).id]
    )
    await profiles.set_study_group(student, group.id)
    await profiles.set_contacts(
        student,
        [
            ("phone", "+7 (900) 000-00-00"),
            ("email", "student@mirea.ru"),
            ("telegram", "https://t.me/student"),
            ("vk", "https://vk.com/student"),
        ],
    )
    db_session.add(
        MessengerAccount(
            profile_id=student.id,
            channel="max",
            user_id=202,
            display_name="Иван Петров",
        )
    )

    unregistered = await profiles.create(
        full_name="Андреев Алексей Андреевич",
        surname="Андреев",
        first_name="Алексей",
        patronymic="Андреевич",
        study_group_id=group.id,
    )
    await profiles.set_roles(unregistered, [(await roles.get_by_code(STUDENT_ROLE)).id])
    fallback_name = await profiles.create(
        full_name="Жуков Жан Игоревич",
        surname="Жуков",
        first_name="Жан",
        patronymic="Игоревич",
        max_user_id=303,
        study_group_id=group.id,
    )
    await profiles.set_roles(
        fallback_name, [(await roles.get_by_code(STUDENT_ROLE)).id]
    )
    db_session.add(
        MessengerAccount(
            profile_id=fallback_name.id,
            channel="max",
            user_id=303,
            display_name="",
        )
    )
    inactive = await profiles.create(
        full_name="Баранов Борис Борисович",
        surname="Баранов",
        first_name="Борис",
        patronymic="Борисович",
        study_group_id=group.id,
        is_active=False,
    )
    await profiles.set_roles(inactive, [(await roles.get_by_code(STUDENT_ROLE)).id])
    db_session.add_all(
        [
            CuratorGroup(profile_id=teacher.id, study_group_id=group.id),
            CuratorGroup(profile_id=student.id, study_group_id=group.id),
        ]
    )
    await db_session.commit()

    context = (await build_group_curator_contexts(db_session, [group.id]))[group.id]

    assert context["group_title"] == "ЭФБО-01-26"
    assert context["teacher_curators"][0]["max_display_name"] == "Мария Иванова"
    assert context["teacher_curators"][0]["contacts"]["email"] == [
        "teacher@mirea.ru"
    ]
    assert context["student_curators"][0]["contacts"] == {
        "email": ["student@mirea.ru"],
        "phone": ["+7 (900) 000-00-00"],
        "telegram": ["https://t.me/student"],
        "vk": ["https://vk.com/student"],
    }
    assert [item["full_name"] for item in context["students"]] == [
        "Андреев Алексей Андреевич",
        "Жуков Жан Игоревич",
        "Петров Иван Сергеевич",
    ]
    assert context["students"][0]["max_user_id"] is None
    assert context["students"][1]["max_display_name"] == "Жуков Жан"
    assert context["students"][2]["max_display_name"] == "Иван Петров"


@pytest.mark.asyncio
async def test_unknown_group_is_not_returned(db_session):
    assert await build_group_curator_contexts(db_session, [999999]) == {}
