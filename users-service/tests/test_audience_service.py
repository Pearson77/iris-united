from io import BytesIO

import pytest
from openpyxl import Workbook

from src.db.models import (
    CURATOR_ROLE,
    DEPUTY_DEPARTMENT_HEAD_ROLE,
    EMPLOYEE_ROLE,
    STUDENT_CURATOR_ROLE,
    STUDENT_ROLE,
    CuratorGroup,
    BroadcastEnrollment,
)
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.structure_repository import (
    DirectionRepository,
    StudyGroupRepository,
    SubdivisionRepository,
)
from src.services.audience_service import (
    ActorScope,
    AudienceService,
    build_actor_scope,
    encode_course,
    restricts_group_students,
    restricts_placeholders,
)


async def _make_org(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    subs = SubdivisionRepository(db_session)
    sub = await subs.create(
        name="Кафедра ИКБО",
        type="department",
        slug=await subs.make_slug("Кафедра ИКБО"),
    )
    dirs = DirectionRepository(db_session)
    direction = await dirs.create(
        name="Программная инженерия",
        code="09.03.04",
        group_prefix="ИКБО",
        slug=await dirs.make_slug("Программная инженерия"),
        subdivision_id=sub.id,
    )
    groups = StudyGroupRepository(db_session)
    group = await groups.create(
        title="ИКБО-01-21",
        slug=await groups.make_slug("ИКБО-01-21"),
        direction_id=direction.id,
        course=2,
        education_level="bachelor",
    )
    group.broadcast_roster_verified = True
    profiles = ProfileRepository(db_session)
    student_role = await roles.get_by_code(STUDENT_ROLE)
    employee_role = await roles.get_by_code(EMPLOYEE_ROLE)

    student = await profiles.create(full_name="Иванов Иван", max_user_id=1001)
    await profiles.set_roles(student, [student_role.id])
    await profiles.set_study_group(student, group.id)
    student.broadcast_education_allowed = True
    db_session.add(BroadcastEnrollment(profile_id=student.id, study_group_id=group.id, source_sha256="a" * 64))

    employee = await profiles.create(full_name="Петров Пётр", max_user_id=1002)
    await profiles.set_roles(employee, [employee_role.id])
    await profiles.set_subdivisions(employee, [sub.id])

    await db_session.commit()
    return {
        "sub": sub,
        "direction": direction,
        "group": group,
        "student": student,
        "employee": employee,
        "student_role": student_role,
    }


@pytest.mark.asyncio
async def test_resolve_audience_all_target_types(db_session):
    org = await _make_org(db_session)
    svc = AudienceService(db_session)
    scope = ActorScope(institute_wide=True)

    async def ids(item):
        res = await svc.resolve([item], scope)
        return sorted(r["profile_id"] for r in res["recipients"])

    assert await ids({"type": "all_students"}) == [org["student"].id]
    assert await ids({"type": "all_employees"}) == [org["employee"].id]
    assert await ids({"type": "role", "ids": [org["student_role"].id]}) == [
        org["student"].id
    ]
    assert await ids({"type": "study_group", "ids": [org["group"].id]}) == [
        org["student"].id
    ]
    assert await ids({"type": "direction", "ids": [org["direction"].id]}) == [
        org["student"].id
    ]

    assert await ids({"type": "course", "ids": [encode_course(2, "bachelor")]}) == [
        org["student"].id
    ]

    assert await ids({"type": "course", "ids": [encode_course(3, "bachelor")]}) == []
    assert await ids({"type": "course", "ids": [encode_course(2, "master")]}) == []
    # department = students of the кафедра + its staff
    assert await ids({"type": "department", "ids": [org["sub"].id]}) == sorted(
        [org["student"].id, org["employee"].id]
    )
    assert await ids({"type": "person", "ids": [org["employee"].id]}) == [
        org["employee"].id
    ]


@pytest.mark.asyncio
async def test_recipient_carries_the_group_chat_link(db_session):
    """`{chat_link}` в рассылке собирается из ссылки на чат группы получателя."""
    org = await _make_org(db_session)
    link = "https://max.ru/join/token"
    org["group"].max_chat_link = link
    await db_session.commit()

    svc = AudienceService(db_session)
    scope = ActorScope(institute_wide=True)
    by_id = {
        r["profile_id"]: r
        for r in (
            await svc.resolve(
                [{"type": "all_students"}, {"type": "all_employees"}], scope
            )
        )["recipients"]
    }

    assert by_id[org["student"].id]["study_group_chat_link"] == link
    # У сотрудника учебной группы нет — ссылке взяться неоткуда.
    assert by_id[org["employee"].id]["study_group_chat_link"] == ""


@pytest.mark.asyncio
async def test_recipient_carries_curator_chats_and_personal_folder(db_session):
    """`{curator_chat_links}` и `{cloud_folder}` собираются из данных куратора."""
    org = await _make_org(db_session)
    org["group"].max_chat_link = "https://max.ru/join/one"
    groups = StudyGroupRepository(db_session)
    silent = await groups.create(
        title="ИКБО-02-21",
        slug=await groups.make_slug("ИКБО-02-21"),
        direction_id=org["direction"].id,
        course=2,
        education_level="bachelor",
    )
    silent.broadcast_roster_verified = True
    await groups.set_curators(org["group"], [org["employee"].id])
    await groups.set_curators(silent, [org["employee"].id])
    org["employee"].personal_folder_url = "https://cloud.mirea.ru/index.php/s/abc"
    await db_session.commit()

    svc = AudienceService(db_session)
    scope = ActorScope(institute_wide=True)
    by_id = {
        r["profile_id"]: r
        for r in (
            await svc.resolve(
                [{"type": "all_students"}, {"type": "all_employees"}], scope
            )
        )["recipients"]
    }

    curator = by_id[org["employee"].id]
    # Группа без ссылки на чат в список не попадает: строка без адреса бесполезна.
    assert curator["curator_chat_links"] == [
        {"title": "ИКБО-01-21", "link": "https://max.ru/join/one"}
    ]
    assert curator["personal_folder_url"] == "https://cloud.mirea.ru/index.php/s/abc"
    assert [item["group_title"] for item in curator["group_curator_context"]] == [
        "ИКБО-01-21",
        "ИКБО-02-21",
    ]

    student = by_id[org["student"].id]
    assert student["curator_chat_links"] == []
    assert student["personal_folder_url"] == ""
    assert [item["group_title"] for item in student["group_curator_context"]] == [
        "ИКБО-01-21"
    ]

    # Куратор-студент связан с группой той же таблицей `curator_groups`, поэтому
    # список чатов у него собирается ровно так же, как у куратора-преподавателя.
    profiles = ProfileRepository(db_session)
    roles = RoleRepository(db_session)
    student_curator = await profiles.create(full_name="Банк Александра", max_user_id=1003)
    await profiles.set_roles(
        student_curator, [(await roles.get_by_code(STUDENT_CURATOR_ROLE)).id]
    )
    student_curator.broadcast_education_allowed = True
    db_session.add(BroadcastEnrollment(profile_id=student_curator.id, study_group_id=org["group"].id, source_sha256="a" * 64))
    await groups.set_curators(org["group"], [org["employee"].id, student_curator.id])
    await db_session.commit()

    resolved = await svc.resolve([{"type": "person", "ids": [student_curator.id]}], scope)
    assert resolved["recipients"][0]["curator_chat_links"] == [
        {"title": "ИКБО-01-21", "link": "https://max.ru/join/one"}
    ]
    assert [
        item["group_title"]
        for item in resolved["recipients"][0]["group_curator_context"]
    ] == ["ИКБО-01-21"]


@pytest.mark.asyncio
async def test_a_curator_author_gets_no_roles_folder_or_curator_chats(db_session):
    """Автору-куратору три плейсхолдера приходят пустыми.

    Конструктор их такому автору не показывает, но вписать `{roles}` руками ему
    ничто не мешает, а сохранённые ранее шаблоны их уже содержат. Пустое
    значение здесь -- то же правило, доведённое до данных: шаблонизатор
    подставит на его месте пустую строку.
    """
    org = await _make_org(db_session)
    org["group"].max_chat_link = "https://max.ru/join/one"
    groups = StudyGroupRepository(db_session)
    await groups.set_curators(org["group"], [org["employee"].id])
    org["employee"].personal_folder_url = "https://cloud.mirea.ru/index.php/s/abc"
    await db_session.commit()

    svc = AudienceService(db_session)
    scope = ActorScope(institute_wide=True)
    item = {"type": "person", "ids": [org["employee"].id]}

    wide = (await svc.resolve([item], scope, restricted=False))["recipients"][0]
    assert wide["roles"]
    assert wide["personal_folder_url"] == "https://cloud.mirea.ru/index.php/s/abc"
    assert wide["curator_chat_links"]

    narrow = (await svc.resolve([item], scope, restricted=True))["recipients"][0]
    assert narrow["roles"] == []
    assert narrow["personal_folder_url"] == ""
    assert narrow["curator_chat_links"] == []
    # Остальные поля получателя сужение не трогает: сузили набор плейсхолдеров,
    # а не саму аудиторию.
    assert narrow["full_name"] == wide["full_name"]
    assert narrow["max_user_id"] == wide["max_user_id"]
    # `{chat_link}` -- чат группы самого получателя, он куратору доступен и
    # под сужение не попадает.
    assert narrow["study_group_chat_link"] == wide["study_group_chat_link"]


@pytest.mark.asyncio
async def test_group_students_survive_the_curator_placeholder_limit(db_session):
    """`{group_students}` живёт по своему праву, а не по порогу рассылок.

    Сужение набора плейсхолдеров -- про роли, личную папку и чаты курируемых
    групп. Состав учебной группы под него не подпадает: куратор-преподаватель
    читает ту же таблицу на карточке группы, и в рассылке она у него остаётся.
    """
    org = await _make_org(db_session)
    profiles = ProfileRepository(db_session)
    roles = RoleRepository(db_session)
    await profiles.set_roles(
        org["employee"], [(await roles.get_by_code(CURATOR_ROLE)).id]
    )
    groups = StudyGroupRepository(db_session)
    await groups.set_curators(org["group"], [org["employee"].id])
    await db_session.commit()

    svc = AudienceService(db_session)
    scope = ActorScope(institute_wide=True)
    item = {"type": "person", "ids": [org["student"].id]}

    wide = (await svc.resolve([item], scope, restricted=False))["recipients"][0]
    context = wide["group_curator_context"][0]
    assert [person["profile_id"] for person in context["students"]] == [
        org["student"].id
    ]
    assert [person["profile_id"] for person in context["teacher_curators"]] == [
        org["employee"].id
    ]

    # Автор-куратор: три плейсхолдера сужены, состав группы -- нет.
    curated = (await svc.resolve([item], scope, restricted=True))["recipients"][0]
    curated_context = curated["group_curator_context"][0]
    assert [person["profile_id"] for person in curated_context["students"]] == [
        org["student"].id
    ]
    assert "students_restricted" not in curated_context

    # Автор без права видеть учебные группы: состав вычищен и помечен.
    narrow = (
        await svc.resolve([item], scope, restricted=True, students_restricted=True)
    )["recipients"][0]
    narrow_context = narrow["group_curator_context"][0]
    assert narrow_context["students"] == []
    # Пометка отличает отказ по правам от пустой группы: без неё шаблонизатор
    # написал бы получателю «Нет активных студентов».
    assert narrow_context["students_restricted"] is True
    # Кураторы группы сужением не затронуты -- это по-прежнему его группа.
    assert [
        person["profile_id"] for person in narrow_context["teacher_curators"]
    ] == [org["employee"].id]
    # Сужение делает копию, а не правит общий снимок группы: следующая рассылка
    # с полными правами по-прежнему видит её состав.
    again = (await svc.resolve([item], scope, restricted=False))["recipients"][0]
    assert again["group_curator_context"][0]["students"]


def test_only_broadcasts_beyond_curated_lift_the_placeholder_limit():
    """Границу задаёт право рассылать шире курируемых групп, а не роль."""
    assert restricts_placeholders(set()) is True
    assert restricts_placeholders({"broadcasts.create.curated"}) is True
    assert restricts_placeholders({"broadcasts.create.unit"}) is False
    assert restricts_placeholders({"broadcasts.create.global"}) is False
    assert restricts_placeholders({"system.admin"}) is False


def test_group_students_are_measured_by_the_right_to_see_study_groups():
    """Состав группы открыт тому, кому открыты сами группы.

    У куратора-преподавателя это `structure.groups.view.unit`, поэтому порог
    рассылок его здесь не касается: одного `broadcasts.create.curated` мало,
    а одного просмотра групп -- достаточно.
    """
    assert restricts_group_students(set()) is True
    assert restricts_group_students({"broadcasts.create.curated"}) is True
    assert restricts_group_students({"structure.groups.view.curated"}) is False
    assert restricts_group_students({"structure.groups.view.unit"}) is False
    assert restricts_group_students({"structure.groups.view.global"}) is False


@pytest.mark.asyncio
async def test_resolve_summary_counts_deliverable(db_session):
    await _make_org(db_session)
    # Профиль без привязанного мессенджера недоступен для рассылки.
    profiles = ProfileRepository(db_session)
    no_bot = await profiles.create(full_name="Без бота", max_user_id=None)
    roles = RoleRepository(db_session)
    await profiles.set_roles(no_bot, [(await roles.get_by_code(EMPLOYEE_ROLE)).id])
    await db_session.commit()

    svc = AudienceService(db_session)
    res = await svc.resolve(
        [{"type": "all_employees"}], ActorScope(institute_wide=True)
    )
    assert res["summary"]["total"] == 2
    assert res["summary"]["deliverable"] == 1
    assert res["summary"]["undeliverable"] == 1


@pytest.mark.asyncio
async def test_resolve_counts_telegram_only_profile_as_deliverable(db_session):
    org = await _make_org(db_session)  # noqa: F841
    profiles = ProfileRepository(db_session)
    roles = RoleRepository(db_session)
    tg_only = await profiles.create(full_name="Только TG", telegram_user_id=9001)
    await profiles.set_roles(tg_only, [(await roles.get_by_code(EMPLOYEE_ROLE)).id])
    await db_session.commit()

    svc = AudienceService(db_session)
    res = await svc.resolve(
        [{"type": "all_employees"}], ActorScope(institute_wide=True)
    )
    assert res["summary"]["total"] == 2
    assert res["summary"]["deliverable"] == 2
    assert res["summary"]["undeliverable"] == 0
    by_name = {r["full_name"]: r for r in res["recipients"]}
    assert by_name["Только TG"]["telegram_user_id"] == 9001
    assert by_name["Только TG"]["max_user_id"] is None


@pytest.mark.asyncio
async def test_lookup_matches_groups_people_and_unmatched(db_session):
    org = await _make_org(db_session)
    svc = AudienceService(db_session)
    res = await svc.lookup(
        ["ИКБО-01-21", "Иванов", "Петров", "нет такого"],
        ActorScope(institute_wide=True),
    )
    assert [g["id"] for g in res["groups"]] == [org["group"].id]
    assert sorted(p["id"] for p in res["people"]) == sorted(
        [org["student"].id, org["employee"].id]
    )
    assert res["unmatched"] == ["нет такого"]


@pytest.mark.asyncio
async def test_lookup_selected_profile_returns_messenger_bindings(db_session):
    org = await _make_org(db_session)
    svc = AudienceService(db_session)

    res = await svc.lookup(
        [],
        ActorScope(institute_wide=True),
        profile_ids=[org["student"].id],
    )

    assert res["groups"] == []
    assert res["unmatched"] == []
    assert res["people"] == [
        {
            "id": org["student"].id,
            "full_name": "Иванов Иван",
            "kind": "student",
            "max_user_id": 1001,
            "telegram_user_id": None,
        }
    ]


@pytest.mark.asyncio
async def test_import_spreadsheet_matches_names_and_builds_placeholders(db_session):
    org = await _make_org(db_session)
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["ФИО", "Номер договора", "Корпус / кабинет"])
    sheet.append(["Иванов Иван", 123, "А-101"])
    sheet["B2"].number_format = "00000"
    sheet.append(["Неизвестный Человек", "999", "Б-202"])
    content = BytesIO()
    workbook.save(content)

    result = await AudienceService(db_session).import_spreadsheet(
        content.getvalue(), "recipients.xlsx", ActorScope(institute_wide=True)
    )

    assert result["columns"] == [
        {"header": "Номер договора", "key": "номер_договора"},
        {"header": "Корпус / кабинет", "key": "корпус_кабинет"},
    ]
    assert result["summary"] == {
        "matched": 1,
        "unmatched": 1,
        "ambiguous": 0,
        "duplicate": 0,
        "total": 2,
    }
    matched = result["rows"][0]
    assert matched["profile"]["id"] == org["student"].id
    assert matched["values"] == {
        "номер_договора": "00123",
        "корпус_кабинет": "А-101",
    }


@pytest.mark.asyncio
async def test_import_spreadsheet_does_not_guess_ambiguous_or_duplicate_names(
    db_session,
):
    org = await _make_org(db_session)
    profiles = ProfileRepository(db_session)
    duplicate = await profiles.create(full_name="Иванов Иван", max_user_id=3001)
    roles = RoleRepository(db_session)
    await profiles.set_roles(duplicate, [(await roles.get_by_code(STUDENT_ROLE)).id])
    duplicate.broadcast_education_allowed = True
    db_session.add(BroadcastEnrollment(profile_id=duplicate.id, study_group_id=org["group"].id, source_sha256="b" * 64))
    await db_session.commit()

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["ФИО", "Баллы"])
    sheet.append(["Иванов Иван", 100])
    content = BytesIO()
    workbook.save(content)

    result = await AudienceService(db_session).import_spreadsheet(
        content.getvalue(), "recipients.xlsx", ActorScope(institute_wide=True)
    )

    assert result["rows"][0]["status"] == "ambiguous"
    assert len(result["rows"][0]["candidates"]) == 2


@pytest.mark.asyncio
async def test_lookup_narrows_out_of_scope_matches(db_session):
    org = await _make_org(db_session)
    profiles = ProfileRepository(db_session)
    roles = RoleRepository(db_session)
    curator = await profiles.create(full_name="Куратор Чужой", max_user_id=1003)
    await profiles.set_roles(curator, [(await roles.get_by_code(CURATOR_ROLE)).id])
    await db_session.commit()

    curator = await profiles.get_by_id(curator.id)
    svc = AudienceService(db_session)
    scope = build_actor_scope(curator, set(curator.permission_codes))
    assert scope.institute_wide is False
    res = await svc.lookup(
        ["ИКБО-01-21", "Иванов"],
        scope,
        profile_ids=[org["student"].id],
    )
    assert res["groups"] == []
    assert res["people"] == []
    assert sorted(res["unmatched"]) == sorted(["ИКБО-01-21", "Иванов"])


@pytest.mark.asyncio
async def test_course_target_narrows_to_department_scope(db_session):
    org = await _make_org(db_session)
    profiles = ProfileRepository(db_session)
    roles = RoleRepository(db_session)

    subs = SubdivisionRepository(db_session)
    other_sub = await subs.create(
        name="Каф Б", type="department", slug=await subs.make_slug("Каф Б")
    )
    head = await profiles.create(full_name="Зав Чужой", max_user_id=1004)
    await profiles.set_roles(head, [(await roles.get_by_code(EMPLOYEE_ROLE)).id])
    await profiles.set_subdivisions(head, [other_sub.id])
    await db_session.commit()

    svc = AudienceService(db_session)
    item = {"type": "course", "ids": [encode_course(2, "bachelor")]}

    res = await svc.resolve([item], ActorScope(institute_wide=True))
    assert sorted(r["profile_id"] for r in res["recipients"]) == [org["student"].id]

    # Head of the student's own кафедра reaches them.
    res = await svc.resolve([item], ActorScope(subdivision_ids={org["sub"].id}))
    assert sorted(r["profile_id"] for r in res["recipients"]) == [org["student"].id]

    # Head of another кафедра does not.
    res = await svc.resolve([item], ActorScope(subdivision_ids={other_sub.id}))
    assert res["recipients"] == []

    res = await svc.resolve([item], ActorScope(group_ids={org["group"].id}))
    assert res["recipients"] == []


@pytest.mark.asyncio
async def test_person_target_is_filtered_by_scope(db_session):
    org = await _make_org(db_session)
    subs = SubdivisionRepository(db_session)
    other_sub = await subs.create(
        name="Каф Б", type="department", slug=await subs.make_slug("Каф Б")
    )
    svc = AudienceService(db_session)
    item = {"type": "person", "ids": [org["employee"].id, org["student"].id]}

    # A head of another кафедра typing their ids reaches nobody.
    res = await svc.resolve([item], ActorScope(subdivision_ids={other_sub.id}))
    assert res["recipients"] == []

    res = await svc.resolve([item], ActorScope(subdivision_ids={org["sub"].id}))
    assert len(res["recipients"]) == 2


@pytest.mark.asyncio
async def test_role_target_is_filtered_by_scope(db_session):
    org = await _make_org(db_session)
    subs = SubdivisionRepository(db_session)
    other_sub = await subs.create(
        name="Каф Б", type="department", slug=await subs.make_slug("Каф Б")
    )
    svc = AudienceService(db_session)
    item = {"type": "role", "ids": [org["student_role"].id]}

    res = await svc.resolve([item], ActorScope(subdivision_ids={other_sub.id}))
    assert res["recipients"] == []
    res = await svc.resolve([item], ActorScope(subdivision_ids={org["sub"].id}))
    assert [r["profile_id"] for r in res["recipients"]] == [org["student"].id]


@pytest.mark.asyncio
async def test_institute_wide_targets_collapse_to_the_actor_scope(db_session):
    org = await _make_org(db_session)
    subs = SubdivisionRepository(db_session)
    other_sub = await subs.create(
        name="Каф Б", type="department", slug=await subs.make_slug("Каф Б")
    )
    svc = AudienceService(db_session)

    res = await svc.resolve(
        [{"type": "all_students"}], ActorScope(subdivision_ids={other_sub.id})
    )
    assert res["recipients"] == []
    res = await svc.resolve(
        [{"type": "all_employees"}], ActorScope(subdivision_ids={org["sub"].id})
    )
    assert [r["profile_id"] for r in res["recipients"]] == [org["employee"].id]


@pytest.mark.asyncio
async def test_an_unknown_actor_addresses_nobody(db_session):
    org = await _make_org(db_session)
    scope = build_actor_scope(None, set())
    assert scope.is_empty
    svc = AudienceService(db_session)
    res = await svc.resolve([{"type": "all_students"}], scope)
    assert res["recipients"] == []
    assert res["summary"]["total"] == 0
    assert org["student"].id


@pytest.mark.asyncio
async def test_a_unit_sender_without_membership_addresses_nobody(db_session):
    from src.permissions.catalog import PERM_BROADCASTS_CREATE_UNIT

    org = await _make_org(db_session)  # noqa: F841
    profiles = ProfileRepository(db_session)
    sender = await profiles.create(full_name="Без кафедры")
    await db_session.commit()
    scope = build_actor_scope(
        await profiles.get_by_id(sender.id), {PERM_BROADCASTS_CREATE_UNIT}
    )
    assert scope.is_empty


@pytest.mark.asyncio
async def test_scope_narrows_study_group_to_curated_groups(db_session):
    org = await _make_org(db_session)
    profiles = ProfileRepository(db_session)
    roles = RoleRepository(db_session)

    curator = await profiles.create(full_name="Куратор Чужой", max_user_id=1003)
    await profiles.set_roles(curator, [(await roles.get_by_code(CURATOR_ROLE)).id])
    await db_session.commit()

    curator = await profiles.get_by_id(curator.id)
    svc = AudienceService(db_session)
    scope = build_actor_scope(curator, set(curator.permission_codes))
    assert scope.institute_wide is False
    res = await svc.resolve([{"type": "study_group", "ids": [org["group"].id]}], scope)
    assert res["recipients"] == []


@pytest.mark.asyncio
async def test_recipient_carries_the_study_group(db_session):
    """По группе получателя sender-service находит чат, заменяющий личные сообщения."""
    org = await _make_org(db_session)
    svc = AudienceService(db_session)

    resolved = await svc.resolve(
        [{"type": "department", "ids": [org["sub"].id]}],
        ActorScope(institute_wide=True),
    )
    by_id = {r["profile_id"]: r for r in resolved["recipients"]}

    assert by_id[org["student"].id]["study_group_id"] == org["group"].id
    # У сотрудника группы нет — его рассылка всегда достаёт лично.
    assert by_id[org["employee"].id]["study_group_id"] is None


@pytest.mark.asyncio
async def test_student_curator_context_contains_own_and_curated_groups(db_session):
    org = await _make_org(db_session)
    profiles = ProfileRepository(db_session)
    roles = RoleRepository(db_session)
    groups = StudyGroupRepository(db_session)
    curated = await groups.create(
        title="ИКБО-02-21",
        slug=await groups.make_slug("ИКБО-02-21"),
        direction_id=org["direction"].id,
    )
    curated.broadcast_roster_verified = True
    await profiles.set_roles(
        org["student"],
        [
            (await roles.get_by_code(STUDENT_ROLE)).id,
            (await roles.get_by_code(STUDENT_CURATOR_ROLE)).id,
        ],
    )
    db_session.add(
        CuratorGroup(profile_id=org["student"].id, study_group_id=curated.id)
    )
    await db_session.commit()

    resolved = await AudienceService(db_session).resolve(
        [{"type": "person", "ids": [org["student"].id]}],
        ActorScope(institute_wide=True),
    )

    assert [
        item["group_title"]
        for item in resolved["recipients"][0]["group_curator_context"]
    ] == ["ИКБО-01-21", "ИКБО-02-21"]


async def _foreign_org(db_session, org):
    """Вторая кафедра со своим направлением и группой — «чужая» для org."""
    subs = SubdivisionRepository(db_session)
    other_sub = await subs.create(
        name="Кафедра ИППО",
        type="department",
        slug=await subs.make_slug("Кафедра ИППО"),
    )
    dirs = DirectionRepository(db_session)
    other_direction = await dirs.create(
        name="Прикладная информатика",
        code="09.03.03",
        group_prefix="ИППО",
        slug=await dirs.make_slug("Прикладная информатика"),
        subdivision_id=other_sub.id,
    )
    groups = StudyGroupRepository(db_session)
    other_group = await groups.create(
        title="ИППО-01-21",
        slug=await groups.make_slug("ИППО-01-21"),
        direction_id=other_direction.id,
        course=2,
        education_level="bachelor",
    )
    other_group.broadcast_roster_verified = True
    await db_session.commit()
    return {"sub": other_sub, "direction": other_direction, "group": other_group}


@pytest.mark.asyncio
async def test_scope_violations_name_the_group_outside_the_curated_set(db_session):
    """Чужая группа — явный отказ, а не молча пустая рассылка."""
    org = await _make_org(db_session)
    foreign = await _foreign_org(db_session, org)
    groups = StudyGroupRepository(db_session)
    await groups.set_curators(org["group"], [org["employee"].id])
    await db_session.commit()

    svc = AudienceService(db_session)
    scope = ActorScope(group_ids={org["group"].id})

    assert await svc.scope_violations(
        [{"type": "study_group", "ids": [org["group"].id]}], scope
    ) == []
    assert await svc.scope_violations(
        [{"type": "study_group", "ids": [foreign["group"].id]}], scope
    ) == ["Учебная группа «ИППО-01-21»"]
    # Институтская область не ограничивает ничего.
    assert await svc.scope_violations(
        [{"type": "study_group", "ids": [foreign["group"].id]}],
        ActorScope(institute_wide=True),
    ) == []


@pytest.mark.asyncio
async def test_scope_violations_cover_every_kind_of_target(db_session):
    org = await _make_org(db_session)
    foreign = await _foreign_org(db_session, org)
    svc = AudienceService(db_session)
    scope = ActorScope(subdivision_ids={org["sub"].id})

    assert await svc.scope_violations(
        [
            {"type": "department", "ids": [foreign["sub"].id]},
            {"type": "direction", "ids": [foreign["direction"].id]},
            {"type": "study_group", "ids": [foreign["group"].id]},
        ],
        scope,
    ) == [
        "Кафедра «Кафедра ИППО»",
        "Направление «Прикладная информатика»",
        "Учебная группа «ИППО-01-21»",
    ]
    # Свои — проходят.
    assert await svc.scope_violations(
        [
            {"type": "department", "ids": [org["sub"].id]},
            {"type": "direction", "ids": [org["direction"].id]},
            {"type": "study_group", "ids": [org["group"].id]},
            {"type": "course", "ids": [encode_course(2, "bachelor")]},
        ],
        scope,
    ) == []
    # Куратору курс не принадлежит целиком, а чужой человек ему недоступен.
    # Недоступного человека отказ называет номером, а не ФИО: иначе перебором
    # идентификаторов можно было бы читать имена за пределами своей зоны.
    assert await svc.scope_violations(
        [
            {"type": "course", "ids": [encode_course(2, "bachelor")]},
            {"type": "person", "ids": [org["employee"].id]},
        ],
        ActorScope(group_ids={org["group"].id}),
    ) == ["Курс «Бакалавриат: 2 курс»", f"Получатель №{org['employee'].id}"]


@pytest.mark.asyncio
async def test_scope_violations_ignore_unknown_and_bulk_targets(db_session):
    """Несуществующий объект — это никто, а не нарушение области.

    Иначе правка старой рассылки падала бы из-за удалённой группы, а роль и
    «все студенты» и вовсе не адресуют объект: людей по ним режет область.
    """
    org = await _make_org(db_session)
    svc = AudienceService(db_session)
    scope = ActorScope(group_ids={org["group"].id})

    assert await svc.scope_violations(
        [
            {"type": "study_group", "ids": [999999]},
            {"type": "role", "ids": [org["student_role"].id]},
            {"type": "all_students"},
            {"type": "unknown", "ids": [1]},
        ],
        scope,
    ) == []


@pytest.mark.asyncio
async def test_allowed_study_groups_add_up_across_department_and_curation(db_session):
    """Кафедра и кураторство складываются, а не исключают друг друга."""
    org = await _make_org(db_session)
    foreign = await _foreign_org(db_session, org)
    svc = AudienceService(db_session)
    scope = ActorScope(
        subdivision_ids={org["sub"].id}, group_ids={foreign["group"].id}
    )

    assert sorted(
        await svc.allowed_ids(
            "study_group", [org["group"].id, foreign["group"].id], scope
        )
    ) == sorted([org["group"].id, foreign["group"].id])


@pytest.mark.asyncio
async def test_options_offer_only_the_audience_within_reach(db_session):
    """Конструктор аудитории видит свою зону доступа, а не весь институт."""
    org = await _make_org(db_session)
    foreign = await _foreign_org(db_session, org)
    svc = AudienceService(db_session)

    curated = await svc.options(ActorScope(group_ids={org["group"].id}))
    assert [g["title"] for g in curated["study_groups"]] == ["ИКБО-01-21"]
    # Кафедра, направление и курс целиком куратору не принадлежат.
    assert curated["departments"] == []
    assert curated["directions"] == []
    assert curated["courses"] == []

    unit = await svc.options(ActorScope(subdivision_ids={org["sub"].id}))
    assert [g["title"] for g in unit["study_groups"]] == ["ИКБО-01-21"]
    assert [d["name"] for d in unit["departments"]] == ["Кафедра ИКБО"]
    assert [d["name"] for d in unit["directions"]] == ["Программная инженерия"]
    assert unit["courses"] == [encode_course(2, "bachelor")]

    wide = await svc.options(ActorScope(institute_wide=True))
    assert [g["title"] for g in wide["study_groups"]] == ["ИКБО-01-21", "ИППО-01-21"]
    assert foreign["sub"].name in [d["name"] for d in wide["departments"]]

    assert await svc.options(ActorScope()) == {
        "study_groups": [],
        "directions": [],
        "departments": [],
        "courses": [],
    }


@pytest.mark.asyncio
async def test_study_group_lookup_gives_students_to_authors_who_see_groups(db_session):
    """`{group_students}` в рассылке по чатам — по праву видеть учебные группы.

    Контекст группы для чата берётся не из аудитории, а этим запросом, поэтому
    и порог доводится до него тот же, что и в личной рассылке: куратор-преподаватель
    состав получает, автор без просмотра групп — нет.
    """
    from src.api.routers.internal import StudyGroupLookupIn, study_groups_lookup

    org = await _make_org(db_session)
    profiles = ProfileRepository(db_session)
    roles = RoleRepository(db_session)
    curator = await profiles.create(full_name="Куратор Куратович", max_user_id=1005)
    await profiles.set_roles(curator, [(await roles.get_by_code(CURATOR_ROLE)).id])
    deputy = await profiles.create(full_name="Зам Заведующего", max_user_id=1006)
    await profiles.set_roles(
        deputy, [(await roles.get_by_code(DEPUTY_DEPARTMENT_HEAD_ROLE)).id]
    )
    await db_session.commit()

    async def students(actor_id):
        payload = await study_groups_lookup(
            StudyGroupLookupIn(ids=[org["group"].id], actor_id=actor_id), db_session
        )
        return payload["items"][0]["curator_context"]["students"]

    assert [person["profile_id"] for person in await students(deputy.id)] == [
        org["student"].id
    ]
    assert [person["profile_id"] for person in await students(curator.id)] == [
        org["student"].id
    ]
    # Сотрудник без просмотра учебных групп состава не получает.
    assert await students(org["employee"].id) == []
    # Без автора состав тоже не отдаётся: он нужен только рассылке, а название
    # группы этим же запросом спрашивают и чаты, и бот регистрации.
    assert await students(None) == []

    async def context(actor_id):
        payload = await study_groups_lookup(
            StudyGroupLookupIn(ids=[org["group"].id], actor_id=actor_id), db_session
        )
        return payload["items"][0]["curator_context"]

    # Отказ помечен: пустой список без пометки sender-service принял бы за
    # настоящую пустую группу и написал бы об этом в беседу.
    assert (await context(org["employee"].id))["students_restricted"] is True
    assert "students_restricted" not in await context(curator.id)
    assert "students_restricted" not in await context(deputy.id)


@pytest.mark.asyncio
async def test_validate_audience_endpoint_answers_by_the_author_scope(db_session):
    """Внутренняя проверка выбора: sender-service отказывает по её ответу."""
    from src.api.routers.internal import (
        AudienceItemIn,
        AudienceResolveIn,
        validate_audience,
    )

    org = await _make_org(db_session)
    foreign = await _foreign_org(db_session, org)
    profiles = ProfileRepository(db_session)
    roles = RoleRepository(db_session)
    curator = await profiles.create(full_name="Куратор Куратович", max_user_id=1005)
    await profiles.set_roles(curator, [(await roles.get_by_code(CURATOR_ROLE)).id])
    db_session.add(
        CuratorGroup(profile_id=curator.id, study_group_id=org["group"].id)
    )
    await db_session.commit()

    async def check(ids, actor_id=curator.id, system_context=False):
        return await validate_audience(
            AudienceResolveIn(
                items=[AudienceItemIn(type="study_group", ids=ids)],
                actor_id=actor_id,
                system_context=system_context,
            ),
            db_session,
        )

    assert await check([org["group"].id]) == {"allowed": True, "rejected": []}
    assert await check([foreign["group"].id]) == {
        "allowed": False,
        "rejected": ["Учебная группа «ИППО-01-21»"],
    }
    # Неизвестный автор не адресует никого — значит, и выбор его недопустим.
    assert (await check([org["group"].id], actor_id=None))["allowed"] is False
    # Планировщик рассылает от имени системы: его области доступа нет.
    assert await check(
        [foreign["group"].id], actor_id=None, system_context=True
    ) == {"allowed": True, "rejected": []}
