from base64 import b64decode
from io import BytesIO

import pytest
from openpyxl import load_workbook

from src.api.routers.profiles import ProfileExportRequest, export_profiles
from src.api.routers.directions import DirectionsExportRequest, export_directions
from src.api.routers.study_groups import (
    StudyGroupsExportRequest,
    export_group_students,
    export_study_groups,
)
from src.core.security import hash_password
from src.db.models import EMPLOYEE_ROLE, STUDENT_ROLE, SUBDIVISION_TYPE_DEPARTMENT
from src.permissions.catalog import (
    PERM_DIRECTIONS_VIEW_UNIT,
    PERM_GROUPS_VIEW_UNIT,
    PERM_PROFILES_VIEW_UNIT,
    PERM_SYSTEM_ADMIN,
)
from src.repositories.account_repository import AccountRepository
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.structure_repository import (
    DirectionRepository,
    StudyGroupRepository,
    SubdivisionRepository,
)
from src.services.auth_service import VerifiedIdentity
from src.services.policy import build_context


def _identity(user_id: int) -> VerifiedIdentity:
    return VerifiedIdentity(
        user_id=user_id,
        username="actor",
        roles=[],
        highest_role="",
        permissions=[],
    )


def _rows(payload: dict[str, str]) -> list[tuple]:
    workbook = load_workbook(BytesIO(b64decode(payload["content_base64"])))
    return list(workbook.active.iter_rows(values_only=True))


def _workbook(payload: dict[str, str]):
    return load_workbook(BytesIO(b64decode(payload["content_base64"])))


@pytest.mark.asyncio
async def test_direction_summary_groups_codes_and_respects_scope(db_session):
    data = await _two_departments(db_session)
    own, foreign = data["directions"]
    duplicate = await DirectionRepository(db_session).create(
        name=own.name, code=own.code, group_prefix="ДРБО", slug="another-profile", subdivision_id=own.subdivision_id,
    )
    await db_session.commit()
    result = await export_directions(
        DirectionsExportRequest(ids=[foreign.id, own.id, duplicate.id, own.id], kind="directions"),
        session=db_session, identity=_identity(data["manager"].id),
        context=build_context([PERM_DIRECTIONS_VIEW_UNIT], data["manager"]),
    )
    assert _rows(result) == [
        ("№", "Шифр направления", "Название направления", "Префиксы групп"),
        (1, own.code, own.name, "СВБО, ДРБО"),
    ]


@pytest.mark.asyncio
async def test_employee_export_keeps_selected_order_and_technical_ids(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    employee_role = await roles.get_by_code(EMPLOYEE_ROLE)

    profiles = ProfileRepository(db_session)
    employee = await profiles.create(
        surname="Иванов",
        first_name="Иван",
        patronymic="Иванович",
        full_name="Иванов Иван Иванович",
        max_user_id=9_223_372_036_854_775_000,
        telegram_user_id=9_007_199_254_740_993,
    )
    await profiles.set_roles(employee, [employee_role.id])
    await AccountRepository(db_session).create(
        profile_id=employee.id,
        username="ivanov",
        password_hash=hash_password("password"),
        is_active=False,
    )
    await db_session.commit()
    employee = await profiles.get_by_id(employee.id)

    body = ProfileExportRequest(
        kind="employees",
        fields=["login", "access_status", "max_id", "tg_id", "surname"],
        profile_ids=[employee.id],
    )
    payload = await export_profiles(
        body,
        session=db_session,
        identity=_identity(employee.id),
        context=build_context([PERM_SYSTEM_ADMIN], employee),
    )

    assert payload["format"] == "xlsx"
    assert _rows(payload) == [
        ("Логин", "Статус доступа", "MAX ID", "Telegram ID", "Фамилия"),
        (
            "ivanov",
            "Доступ заблокирован",
            "9223372036854775000",
            "9007199254740993",
            "Иванов",
        ),
    ]


@pytest.mark.asyncio
async def test_student_export_omits_foreign_scope_and_staff_profiles(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    student_role = await roles.get_by_code(STUDENT_ROLE)
    employee_role = await roles.get_by_code(EMPLOYEE_ROLE)

    subdivisions = SubdivisionRepository(db_session)
    own = await subdivisions.create(
        name="Своё подразделение",
        slug="own",
        type=SUBDIVISION_TYPE_DEPARTMENT,
    )
    foreign = await subdivisions.create(
        name="Чужое подразделение",
        slug="foreign",
        type=SUBDIVISION_TYPE_DEPARTMENT,
    )
    directions = DirectionRepository(db_session)
    own_direction = await directions.create(
        name="Своё направление",
        code="01.01.01",
        group_prefix="СВ",
        slug="own-direction",
        subdivision_id=own.id,
    )
    foreign_direction = await directions.create(
        name="Чужое направление",
        code="02.02.02",
        group_prefix="ЧЖ",
        slug="foreign-direction",
        subdivision_id=foreign.id,
    )
    groups = StudyGroupRepository(db_session)
    own_group = await groups.create(
        title="СВБО-01-26",
        slug="own-group",
        direction_id=own_direction.id,
    )
    foreign_group = await groups.create(
        title="ЧЖБО-01-26",
        slug="foreign-group",
        direction_id=foreign_direction.id,
    )

    profiles = ProfileRepository(db_session)
    manager = await profiles.create(full_name="Руководитель")
    await profiles.set_roles(manager, [employee_role.id])
    await profiles.set_subdivisions(manager, [own.id])
    own_student = await profiles.create(full_name="Свой студент", study_group_id=own_group.id)
    await profiles.set_roles(own_student, [student_role.id])
    foreign_student = await profiles.create(
        full_name="Чужой студент", study_group_id=foreign_group.id
    )
    await profiles.set_roles(foreign_student, [student_role.id])
    staff_student = await profiles.create(
        full_name="Сотрудник с группой", study_group_id=own_group.id
    )
    await profiles.set_roles(staff_student, [student_role.id, employee_role.id])
    await db_session.commit()
    manager = await profiles.get_by_id(manager.id)

    payload = await export_profiles(
        ProfileExportRequest(
            kind="students",
            fields=["id", "full_name", "study_group"],
            profile_ids=[foreign_student.id, staff_student.id, own_student.id],
        ),
        session=db_session,
        identity=_identity(manager.id),
        context=build_context([PERM_PROFILES_VIEW_UNIT], manager),
    )

    assert _rows(payload) == [
        ("ID", "ФИО", "Учебная группа"),
        (own_student.id, "Свой студент", "СВБО-01-26"),
    ]


@pytest.mark.asyncio
async def test_employee_export_includes_folder_link_and_curated_groups(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    employee_role = await roles.get_by_code(EMPLOYEE_ROLE)

    subdivision = await SubdivisionRepository(db_session).create(
        name="Кафедра информатики",
        slug="informatics-export",
        type=SUBDIVISION_TYPE_DEPARTMENT,
    )
    direction = await DirectionRepository(db_session).create(
        name="Прикладная информатика",
        code="09.03.03",
        group_prefix="ПИ",
        slug="applied-informatics-export",
        subdivision_id=subdivision.id,
    )
    groups = StudyGroupRepository(db_session)
    second = await groups.create(
        title="ПИБО-02-26",
        slug="pibo-02-26-export",
        direction_id=direction.id,
    )
    first = await groups.create(
        title="ПИБО-01-26",
        slug="pibo-01-26-export",
        direction_id=direction.id,
    )

    profiles = ProfileRepository(db_session)
    folder_url = "https://cloud.mirea.ru/index.php/s/abc123"
    curator = await profiles.create(
        full_name="Куратор",
        personal_folder_url=folder_url,
    )
    await profiles.set_roles(curator, [employee_role.id])
    await groups.set_curators(second, [curator.id])
    await groups.set_curators(first, [curator.id])
    await db_session.commit()
    curator = await profiles.get_by_id(curator.id)

    payload = await export_profiles(
        ProfileExportRequest(
            kind="employees",
            fields=["personal_folder_url", "curated_groups"],
            profile_ids=[curator.id],
        ),
        session=db_session,
        identity=_identity(curator.id),
        context=build_context([PERM_SYSTEM_ADMIN], curator),
    )

    workbook = _workbook(payload)
    sheet = workbook.active
    assert list(sheet.iter_rows(values_only=True)) == [
        ("Личная папка", "Курируемые группы"),
        (folder_url, "ПИБО-01-26, ПИБО-02-26"),
    ]
    assert sheet["A2"].hyperlink.target == folder_url


@pytest.mark.asyncio
async def test_group_roster_export_repeats_group_columns_in_every_row(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    student_role = await roles.get_by_code(STUDENT_ROLE)

    subdivision = await SubdivisionRepository(db_session).create(
        name="Кафедра информатики",
        slug="informatics",
        type=SUBDIVISION_TYPE_DEPARTMENT,
    )
    direction = await DirectionRepository(db_session).create(
        name="Прикладная информатика",
        code="09.03.03",
        group_prefix="ПИ",
        slug="applied-informatics",
        subdivision_id=subdivision.id,
    )
    group = await StudyGroupRepository(db_session).create(
        title="ПИБО-01-26",
        slug="pibo-01-26",
        direction_id=direction.id,
        course=2,
    )

    profiles = ProfileRepository(db_session)
    headman = await profiles.create(
        full_name="Яковлев Пётр", study_group_id=group.id, funding_type="contract"
    )
    student = await profiles.create(
        full_name="Абрамова Анна", study_group_id=group.id, funding_type="budget"
    )
    nameless = await profiles.create(full_name="Борисов Борис", study_group_id=group.id)
    for person in (headman, student, nameless):
        await profiles.set_roles(person, [student_role.id])
    await StudyGroupRepository(db_session).set_headman(group, headman.id)
    await db_session.commit()

    actor = await profiles.get_by_id(headman.id)
    payload = await export_group_students(
        group.id,
        session=db_session,
        identity=_identity(actor.id),
        context=build_context([PERM_SYSTEM_ADMIN], actor),
    )

    assert payload["format"] == "xlsx"
    assert _rows(payload) == [
        ("№", "ФИО", "Вид затрат", "Учебная группа", "Направление", "Профиль", "Кафедра", "Курс"),
        (
            1,
            "Яковлев Пётр",
            "По договору",
            "ПИБО-01-26",
            "Прикладная информатика",
            "Прикладная информатика",
            "Кафедра информатики",
            2,
        ),
        (
            2,
            "Абрамова Анна",
            "Бюджет",
            "ПИБО-01-26",
            "Прикладная информатика",
            "Прикладная информатика",
            "Кафедра информатики",
            2,
        ),
        (
            3,
            "Борисов Борис",
            None,
            "ПИБО-01-26",
            "Прикладная информатика",
            "Прикладная информатика",
            "Кафедра информатики",
            2,
        ),
    ]


async def _two_departments(db_session):
    """Две кафедры с направлением и группой в каждой и руководитель первой."""
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    employee_role = await roles.get_by_code(EMPLOYEE_ROLE)
    student_role = await roles.get_by_code(STUDENT_ROLE)

    subdivisions = SubdivisionRepository(db_session)
    own = await subdivisions.create(
        name="Своя кафедра", slug="own", type=SUBDIVISION_TYPE_DEPARTMENT
    )
    foreign = await subdivisions.create(
        name="Чужая кафедра", slug="foreign", type=SUBDIVISION_TYPE_DEPARTMENT
    )
    directions = DirectionRepository(db_session)
    own_direction = await directions.create(
        name="Своё направление",
        code="01.03.01",
        group_prefix="СВБО",
        slug="own-direction",
        subdivision_id=own.id,
    )
    foreign_direction = await directions.create(
        name="Чужое направление",
        code="02.03.02",
        group_prefix="ЧЖБО",
        slug="foreign-direction",
        subdivision_id=foreign.id,
    )
    groups = StudyGroupRepository(db_session)
    first = await groups.create(
        title="СВБО-01-26",
        slug="own-1",
        direction_id=own_direction.id,
        course=1,
        education_level="bachelor",
    )
    second = await groups.create(
        title="СВБО-02-26", slug="own-2", direction_id=own_direction.id
    )
    foreign_group = await groups.create(
        title="ЧЖБО-01-26", slug="foreign-1", direction_id=foreign_direction.id
    )

    profiles = ProfileRepository(db_session)
    manager = await profiles.create(full_name="Руководитель")
    await profiles.set_roles(manager, [employee_role.id])
    await profiles.set_subdivisions(manager, [own.id])
    student = await profiles.create(full_name="Студент", study_group_id=first.id)
    await profiles.set_roles(student, [student_role.id])
    await groups.set_curators(first, [manager.id])
    await db_session.commit()
    return {
        "manager": await profiles.get_by_id(manager.id),
        "groups": (first, second, foreign_group),
        "directions": (own_direction, foreign_direction),
    }


@pytest.mark.asyncio
async def test_study_groups_export_keeps_order_and_drops_foreign_scope(db_session):
    data = await _two_departments(db_session)
    first, second, foreign_group = data["groups"]
    manager = data["manager"]

    payload = await export_study_groups(
        StudyGroupsExportRequest(
            ids=[second.id, foreign_group.id, first.id, second.id, 999_999]
        ),
        session=db_session,
        identity=_identity(manager.id),
        context=build_context([PERM_GROUPS_VIEW_UNIT], manager),
    )

    rows = _rows(payload)
    assert rows[0][:4] == ("№", "Группа", "Уровень образования", "Курс")
    assert [(row[0], row[1]) for row in rows[1:]] == [
        (1, "СВБО-02-26"),
        (2, "СВБО-01-26"),
    ]
    first_row = dict(zip(rows[0], rows[2]))
    assert first_row["Уровень образования"] == "Бакалавриат"
    assert first_row["Курс"] == 1
    assert first_row["Шифр направления"] == "01.03.01"
    assert first_row["Кафедра"] == "Своя кафедра"
    assert first_row["Кураторы"] == "Руководитель"
    assert first_row["Студентов"] == 1


@pytest.mark.asyncio
async def test_directions_export_keeps_order_and_counts_groups(db_session):
    data = await _two_departments(db_session)
    own_direction, foreign_direction = data["directions"]
    manager = data["manager"]

    scoped = await export_directions(
        DirectionsExportRequest(ids=[foreign_direction.id, own_direction.id]),
        session=db_session,
        identity=_identity(manager.id),
        context=build_context([PERM_DIRECTIONS_VIEW_UNIT], manager),
    )
    assert _rows(scoped) == [
        ("№", "Шифр", "Направление", "Профиль", "Кафедра", "Префикс групп", "Учебных групп"),
        (1, "01.03.01", "Своё направление", "Своё направление", "Своя кафедра", "СВБО", 2),
    ]

    admin = await export_directions(
        DirectionsExportRequest(ids=[foreign_direction.id, own_direction.id]),
        session=db_session,
        identity=_identity(manager.id),
        context=build_context([PERM_SYSTEM_ADMIN], manager),
    )
    assert [row[1] for row in _rows(admin)[1:]] == ["02.03.02", "01.03.01"]
