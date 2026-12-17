"""Проверяет роль «Куратор-студент» и её область доступа.

Куратор-студент — младший куратор группы: та же связь `curator_groups`, что и у
куратора-преподавателя, но из области `curated` ему открыт только просмотр. Ниже
проверяется и то, что он видит (свои группы и их состав), и то, чего не видит
(чужие группы, рассылки, переписка, справочник людей).
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from src.api.routers.study_groups import (
    StudyGroupUpdate,
    list_group_students,
    list_study_groups,
    update_study_group,
)
from src.db.models import (
    ADMIN_ROLE,
    CURATOR_ROLE,
    ROLES,
    STUDENT_CURATOR_ROLE,
    STUDENT_ROLE,
)
from src.permissions.catalog import (
    PERM_REQUESTS_CREATE_OWN,
    PERM_ACCOUNT_MANAGE_SELF,
    PERM_BROADCASTS_CREATE_CURATED,
    PERM_DIALOGS_VIEW_CURATED,
    PERM_GROUPS_MANAGE_GLOBAL,
    PERM_GROUPS_VIEW_CURATED,
    PERM_GROUPS_VIEW_UNIT,
    PERM_PROACTIVE_VIEW_OWN,
    PERM_PROFILES_VIEW_UNIT,
    PERM_SYSTEM_ADMIN,
    closure,
)
from src.permissions.roles import ROLE_DEFAULT_PERMISSIONS
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.structure_repository import (
    DirectionRepository,
    StudyGroupRepository,
    SubdivisionRepository,
)
from src.services.auth_service import VerifiedIdentity
from src.services.policy import ACT_VIEW, RES_GROUPS, build_context

# --- каталог ---------------------------------------------------------------------------


def test_role_is_seeded_between_student_and_employee():
    by_code = {code: (name, level) for code, name, _desc, level, _perms in ROLES}
    assert by_code[STUDENT_CURATOR_ROLE][0] == "Куратор-студент"
    assert by_code[STUDENT_ROLE][1] < by_code[STUDENT_CURATOR_ROLE][1]
    assert by_code[STUDENT_CURATOR_ROLE][1] < by_code[CURATOR_ROLE][1]


def test_role_grants_only_self_management_and_curated_group_view():
    assert set(ROLE_DEFAULT_PERMISSIONS[STUDENT_CURATOR_ROLE]) == {
        PERM_ACCOUNT_MANAGE_SELF,
        PERM_REQUESTS_CREATE_OWN,
        PERM_GROUPS_VIEW_CURATED,
        PERM_PROACTIVE_VIEW_OWN,
    }


def test_curated_group_view_does_not_leak_into_other_resources():
    effective = closure(set(ROLE_DEFAULT_PERMISSIONS[STUDENT_CURATOR_ROLE]))
    # Просмотр своих групп не тянет за собой ни справочник людей, ни рассылки,
    # ни переписку с ботом — это разные ресурсы, а не «то же самое пошире».
    assert not effective & {
        PERM_PROFILES_VIEW_UNIT,
        PERM_GROUPS_VIEW_UNIT,
        PERM_BROADCASTS_CREATE_CURATED,
        PERM_DIALOGS_VIEW_CURATED,
    }


def test_unit_group_view_covers_the_curated_one():
    assert PERM_GROUPS_VIEW_CURATED in closure({PERM_GROUPS_VIEW_UNIT})


# --- область доступа -------------------------------------------------------------------


def _identity(uid: int = 1) -> VerifiedIdentity:
    return VerifiedIdentity(
        user_id=uid,
        username="admin",
        roles=[ADMIN_ROLE],
        highest_role=ADMIN_ROLE,
        permissions=[PERM_SYSTEM_ADMIN],
    )


async def _two_groups_with_students(db_session):
    """Две группы одной кафедры: курируемая студентом и посторонняя."""
    await RoleRepository(db_session).ensure_seed()
    subs = SubdivisionRepository(db_session)
    sub = await subs.create(
        name="Кафедра ЭФБО", type="department", slug=await subs.make_slug("ЭФБО")
    )
    dirs = DirectionRepository(db_session)
    direction = await dirs.create(
        name="Информатика",
        code="09.03.01",
        group_prefix="ЭФБО",
        slug=await dirs.make_slug("Информатика"),
        subdivision_id=sub.id,
    )
    groups = StudyGroupRepository(db_session)
    curated = await groups.create(
        title="ЭФБО-01-26",
        slug=await groups.make_slug("ЭФБО-01-26"),
        direction_id=direction.id,
    )
    foreign = await groups.create(
        title="ЭФБО-02-26",
        slug=await groups.make_slug("ЭФБО-02-26"),
        direction_id=direction.id,
    )
    profiles = ProfileRepository(db_session)
    await profiles.create(full_name="Петров Пётр", study_group_id=curated.id)
    await profiles.create(full_name="Сидоров Сидор", study_group_id=foreign.id)

    roles = RoleRepository(db_session)
    student_curator_role = await roles.get_by_code(STUDENT_CURATOR_ROLE)
    # Куратор-студент сам учится — на втором курсе, в группе набора прошлых лет.
    senior = await groups.create(
        title="ЭФБО-01-25",
        slug=await groups.make_slug("ЭФБО-01-25"),
        direction_id=direction.id,
    )
    student_curator = await profiles.create(
        full_name="Банк Александра", study_group_id=senior.id
    )
    await profiles.set_roles(student_curator, [student_curator_role.id])
    await groups.set_curators(curated, [student_curator.id])
    await db_session.commit()
    return curated, foreign, await profiles.get_by_id(student_curator.id)


def _student_curator_context(profile):
    return build_context(
        ROLE_DEFAULT_PERMISSIONS[STUDENT_CURATOR_ROLE], profile, profile_id=profile.id
    )


@pytest.mark.asyncio
async def test_scope_is_curated(db_session):
    _curated, _foreign, profile = await _two_groups_with_students(db_session)
    context = _student_curator_context(profile)
    assert context.scope_for(RES_GROUPS, ACT_VIEW) == "curated"


@pytest.mark.asyncio
async def test_only_curated_groups_are_listed(db_session):
    curated, _foreign, profile = await _two_groups_with_students(db_session)
    payload = await list_study_groups(
        limit=None,
        offset=0,
        session=db_session,
        context=_student_curator_context(profile),
    )
    # Ни посторонней группы кафедры, ни собственной учебной группы: список — это
    # именно кураторство, а не «всё, с чем человек связан».
    assert [item["title"] for item in payload["items"]] == [curated.title]
    assert payload["total"] == 1


@pytest.mark.asyncio
async def test_roster_of_a_curated_group_is_open(db_session, personal_fields_visible):
    curated, _foreign, profile = await _two_groups_with_students(db_session)
    items = (
        await list_group_students(
            curated.id, db_session, _student_curator_context(profile)
        )
    )["items"]
    assert [item["full_name"] for item in items] == ["Петров Пётр"]
    # Состав группы — срезанный профиль: ни учётных данных, ни прав.
    assert not {"username", "permissions", "has_account"} & set(items[0])


@pytest.mark.asyncio
async def test_roster_of_a_foreign_group_is_refused(db_session):
    _curated, foreign, profile = await _two_groups_with_students(db_session)
    with pytest.raises(HTTPException) as exc_info:
        await list_group_students(
            foreign.id, db_session, _student_curator_context(profile)
        )
    assert exc_info.value.status_code == 403


@pytest.mark.asyncio
async def test_a_curated_group_stays_read_only(db_session):
    curated, _foreign, profile = await _two_groups_with_students(db_session)
    context = _student_curator_context(profile)
    with pytest.raises(HTTPException) as exc_info:
        await update_study_group(
            curated.id,
            StudyGroupUpdate(title="ЭФБО-99-26"),
            db_session,
            _identity(uid=profile.id),
            context,
        )
    assert exc_info.value.status_code == 403


# --- выдача карточки группы ------------------------------------------------------------


@pytest.mark.asyncio
async def test_student_curators_are_serialized_apart_from_teachers(db_session):
    curated, _foreign, student_curator = await _two_groups_with_students(db_session)
    roles = RoleRepository(db_session)
    profiles = ProfileRepository(db_session)
    teacher = await profiles.create(full_name="Иванова Мария")
    await profiles.set_roles(teacher, [(await roles.get_by_code(CURATOR_ROLE)).id])
    await db_session.commit()

    admin = build_context([PERM_SYSTEM_ADMIN], None, profile_id=1)
    payload = await update_study_group(
        curated.id,
        StudyGroupUpdate(curator_ids=[teacher.id]),
        db_session,
        _identity(),
        admin,
    )
    # Преподаватель — в `curators` (интерфейс берёт оттуда `curators[0]`),
    # студент — отдельным списком и, главное, не потерян: редактор группы
    # прислал только преподавателя.
    assert [c["id"] for c in payload["curators"]] == [teacher.id]
    assert [c["id"] for c in payload["student_curators"]] == [student_curator.id]


@pytest.mark.asyncio
async def test_the_curated_link_survives_a_group_edit(db_session):
    curated, _foreign, student_curator = await _two_groups_with_students(db_session)
    admin = build_context([PERM_GROUPS_MANAGE_GLOBAL], None, profile_id=1)
    await update_study_group(
        curated.id,
        StudyGroupUpdate(curator_ids=[]),
        db_session,
        _identity(),
        admin,
    )
    profiles = ProfileRepository(db_session)
    context = _student_curator_context(await profiles.get_by_id(student_curator.id))
    payload = await list_study_groups(
        limit=None, offset=0, session=db_session, context=context
    )
    assert [item["id"] for item in payload["items"]] == [curated.id]


@pytest.mark.asyncio
async def test_student_curators_are_replaced_by_their_own_list(db_session):
    """`student_curator_ids` управляет только студентами, `curator_ids` — только
    преподавателями, хотя связь у них одна на двоих."""
    curated, _foreign, student_curator = await _two_groups_with_students(db_session)
    roles = RoleRepository(db_session)
    profiles = ProfileRepository(db_session)
    teacher = await profiles.create(full_name="Иванова Мария")
    await profiles.set_roles(teacher, [(await roles.get_by_code(CURATOR_ROLE)).id])
    replacement = await profiles.create(full_name="Никитина Александра")
    await profiles.set_roles(
        replacement, [(await roles.get_by_code(STUDENT_CURATOR_ROLE)).id]
    )
    await db_session.commit()

    admin = build_context([PERM_SYSTEM_ADMIN], None, profile_id=1)
    await update_study_group(
        curated.id,
        StudyGroupUpdate(curator_ids=[teacher.id]),
        db_session,
        _identity(),
        admin,
    )
    payload = await update_study_group(
        curated.id,
        StudyGroupUpdate(student_curator_ids=[replacement.id]),
        db_session,
        _identity(),
        admin,
    )
    # Преподаватель на месте: его списка в payload не было.
    assert [c["id"] for c in payload["curators"]] == [teacher.id]
    assert [c["id"] for c in payload["student_curators"]] == [replacement.id]
    assert student_curator.id not in {c["id"] for c in payload["student_curators"]}

    # Пустой список — это снятие, а не «оставить как есть».
    cleared = await update_study_group(
        curated.id,
        StudyGroupUpdate(student_curator_ids=[]),
        db_session,
        _identity(),
        admin,
    )
    assert cleared["student_curators"] == []
    assert [c["id"] for c in cleared["curators"]] == [teacher.id]
