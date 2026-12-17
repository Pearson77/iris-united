import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from src.api.routers.directions import delete_direction
from src.api.routers.study_groups import (
    StudyGroupUpdate,
    delete_study_group,
    list_group_students,
    update_study_group,
)
from src.api.routers.subdivisions import (
    SubdivisionCreate,
    SubdivisionUpdate,
    create_subdivision,
    delete_subdivision,
    list_subdivisions,
    preview_subdivision_deletion,
    update_subdivision,
)
from src.core.slugify import slugify, transliterate, unique_slug
from src.db.models import (
    ADMIN_ROLE,
    CURATOR_ROLE,
    DEPARTMENT_HEAD_ROLE,
    DEPUTY_DEPARTMENT_HEAD_ROLE,
    DEPUTY_DIRECTOR_ROLE,
    DIRECTOR_ROLE,
    ROLES,
    STUDENT_ROLE,
    SUBDIVISION_TYPE_ADMINISTRATION,
    SUBDIVISION_TYPE_UNIT,
)
from src.permissions.catalog import (
    PERM_DIRECTIONS_MANAGE_GLOBAL,
    PERM_GROUPS_MANAGE_GLOBAL,
    PERM_GROUPS_MANAGE_UNIT,
    PERM_GROUPS_VIEW_UNIT,
    PERM_PROFILES_UPDATE_GLOBAL,
    PERM_PROFILES_UPDATE_UNIT,
    PERM_SUBDIVISIONS_MANAGE_GLOBAL,
    PERM_SUBDIVISIONS_MANAGE_UNIT,
    PERM_SYSTEM_ADMIN,
)
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.structure_repository import (
    DirectionRepository,
    StudyGroupRepository,
    SubdivisionRepository,
)
from src.services.auth_service import VerifiedIdentity
from src.services.policy import build_context
from src.services.scope import resolve_scope


def _identity(roles, permissions, uid=1) -> VerifiedIdentity:
    return VerifiedIdentity(
        user_id=uid,
        username="x",
        roles=roles,
        highest_role=None,
        permissions=permissions,
    )


def _context(permissions, profile=None, uid=1):
    return build_context(permissions, profile, profile_id=uid)


def test_role_catalog_splits_head_and_director():
    codes = {code for code, *_ in ROLES}
    assert {DEPUTY_DEPARTMENT_HEAD_ROLE, DEPUTY_DIRECTOR_ROLE} <= codes


@pytest.mark.asyncio
async def test_global_structure_management_is_seeded_for_directors_only(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    await db_session.commit()
    director = await roles.get_by_code(DIRECTOR_ROLE)
    deputy_director = await roles.get_by_code(DEPUTY_DIRECTOR_ROLE)
    dept_head = await roles.get_by_code(DEPARTMENT_HEAD_ROLE)
    deputy_head = await roles.get_by_code(DEPUTY_DEPARTMENT_HEAD_ROLE)
    assert PERM_SUBDIVISIONS_MANAGE_GLOBAL in director.permission_codes
    assert PERM_SUBDIVISIONS_MANAGE_GLOBAL in deputy_director.permission_codes
    assert PERM_SUBDIVISIONS_MANAGE_GLOBAL not in dept_head.permission_codes
    assert PERM_GROUPS_MANAGE_UNIT in dept_head.permission_codes

    assert set(deputy_head.permission_codes) == set(dept_head.permission_codes)


# --- slugify ------------------------------------------------------------------------


def test_slugify_transliterates_cyrillic():
    assert slugify("Кафедра ИКБО") == "kafedra-ikbo"
    assert slugify("  Программная инженерия  ") == "programmnaya-inzheneriya"
    assert slugify("!!!") == "item"
    # Uppercase letters keep their case in transliteration (Щ -> "SCH"); slugs lowercase later.
    assert transliterate("щорс") == "schors"
    assert slugify("Щорс") == "schors"


@pytest.mark.asyncio
async def test_unique_slug_appends_suffix():
    seen = {"kafedra"}

    async def exists(candidate: str) -> bool:
        return candidate in seen

    assert await unique_slug("Кафедра", exists) == "kafedra-2"

    assert await unique_slug("Кафедра", exists, current="kafedra") == "kafedra"


@pytest.mark.asyncio
async def test_subdivision_seed_is_idempotent(db_session):
    subs = SubdivisionRepository(db_session)
    await subs.ensure_seed()
    await subs.ensure_seed()
    await db_session.commit()
    administration = await subs.get_by_slug("administratsiya")
    assert administration is not None
    assert administration.type == SUBDIVISION_TYPE_ADMINISTRATION
    all_subs = await subs.list()
    assert sum(1 for s in all_subs if s.slug == "administratsiya") == 1
    assert sorted(s.name for s in all_subs) == [
        "Администрация сайта",
        "Директорат",
        "Учебный отдел",
    ]


@pytest.mark.asyncio
async def test_subdivision_seed_does_not_resurrect_removed_administration(db_session):
    subs = SubdivisionRepository(db_session)
    await subs.ensure_seed()
    await subs.delete(await subs.get_by_slug("direktorat"))
    await db_session.commit()
    await subs.ensure_seed()
    assert await subs.get_by_slug("direktorat") is None


# --- типы и руководитель подразделения --------------------------------------------


async def _head_candidates(db_session, subdivision_ids=()):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    profiles = ProfileRepository(db_session)
    employee = await profiles.create(full_name="Руководов Руслан")
    await profiles.set_roles(employee, [(await roles.get_by_code(CURATOR_ROLE)).id])
    await profiles.set_subdivisions(employee, list(subdivision_ids))
    student = await profiles.create(full_name="Студентов Семён")
    await profiles.set_roles(student, [(await roles.get_by_code(STUDENT_ROLE)).id])
    await profiles.set_subdivisions(student, list(subdivision_ids))
    await db_session.commit()
    return employee, student


@pytest.mark.asyncio
async def test_subdivision_accepts_known_types(db_session):
    identity = _identity([ADMIN_ROLE], [PERM_SYSTEM_ADMIN])
    context = _context([PERM_SYSTEM_ADMIN])
    lab = await create_subdivision(
        SubdivisionCreate(name="Мегалаборатория", type=SUBDIVISION_TYPE_UNIT),
        db_session,
        identity,
        context,
    )
    assert lab["type"] == SUBDIVISION_TYPE_UNIT
    assert lab["head"] is None

    for kind in ("base_department", "laboratory"):
        created = await create_subdivision(
            SubdivisionCreate(name=f"Новое подразделение {kind}", type=kind),
            db_session, identity, context,
        )
        assert created["type"] == kind

    with pytest.raises(HTTPException) as exc_info:
        await create_subdivision(
            SubdivisionCreate(name="Неверный тип", type="institute"),
            db_session,
            identity,
            context,
        )
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_admin_assigns_and_clears_subdivision_head(db_session):
    identity = _identity([ADMIN_ROLE], [PERM_SYSTEM_ADMIN])
    context = _context([PERM_SYSTEM_ADMIN])
    subs = SubdivisionRepository(db_session)
    sub = await subs.create(
        name="Научный центр", type=SUBDIVISION_TYPE_UNIT, slug="nauchnyy-tsentr"
    )
    other = await subs.create(
        name="Лаборатория", type=SUBDIVISION_TYPE_UNIT, slug="laboratoriya"
    )
    employee, student = await _head_candidates(db_session, [sub.id])
    sub_id = sub.id

    assigned = await update_subdivision(
        sub_id,
        SubdivisionUpdate(head_profile_id=employee.id),
        db_session,
        identity,
        context,
    )
    assert assigned["head"] == {"id": employee.id, "full_name": "Руководов Руслан", "avatar_url": None}

    listed = await list_subdivisions(db_session, context)
    by_id = {item["id"]: item for item in listed["items"]}
    assert by_id[sub_id]["head_profile_id"] == employee.id

    # Правка без поля не трогает руководителя.
    kept = await update_subdivision(
        sub_id, SubdivisionUpdate(name="Научный центр ИИ"), db_session, identity, context
    )
    assert kept["head"]["id"] == employee.id

    # Студент, несуществующий профиль и сотрудник чужого подразделения — отказ.
    for sub_target, profile_id in (
        (sub_id, student.id),
        (sub_id, 999_999),
        (other.id, employee.id),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await update_subdivision(
                sub_target,
                SubdivisionUpdate(head_profile_id=profile_id),
                db_session,
                identity,
                context,
            )
        assert exc_info.value.status_code == 400

    # У нового подразделения ещё нет сотрудников — и руководителя тоже.
    with pytest.raises(HTTPException) as exc_info:
        await create_subdivision(
            SubdivisionCreate(name="Центр", head_profile_id=employee.id),
            db_session,
            identity,
            context,
        )
    assert exc_info.value.status_code == 400

    cleared = await update_subdivision(
        sub_id,
        SubdivisionUpdate(head_profile_id=None),
        db_session,
        identity,
        context,
    )
    assert cleared["head"] is None
    assert cleared["head_profile_id"] is None


@pytest.mark.asyncio
async def test_administration_keeps_short_name(db_session):
    identity = _identity([ADMIN_ROLE], [PERM_SYSTEM_ADMIN])
    context = _context([PERM_SYSTEM_ADMIN])
    created = await create_subdivision(
        SubdivisionCreate(
            name="Учебный отдел",
            short_name="УО",
            type=SUBDIVISION_TYPE_ADMINISTRATION,
        ),
        db_session,
        identity,
        context,
    )
    assert created["short_name"] == "УО"
    updated = await update_subdivision(
        created["id"], SubdivisionUpdate(short_name="УчО"), db_session, identity, context
    )
    assert updated["short_name"] == "УчО"


@pytest.mark.asyncio
async def test_only_site_admin_assigns_subdivision_head(db_session):
    subs = SubdivisionRepository(db_session)
    sub = await subs.create(
        name="Директорат", type=SUBDIVISION_TYPE_ADMINISTRATION, slug="direktorat"
    )
    employee, _student = await _head_candidates(db_session, [sub.id])
    permissions = [PERM_SUBDIVISIONS_MANAGE_GLOBAL]
    identity = _identity([DIRECTOR_ROLE], permissions, uid=2)
    context = _context(permissions, uid=2)

    for call in (
        update_subdivision(
            sub.id,
            SubdivisionUpdate(head_profile_id=employee.id),
            db_session,
            identity,
            context,
        ),
        create_subdivision(
            SubdivisionCreate(name="Лаборатория", head_profile_id=employee.id),
            db_session,
            identity,
            context,
        ),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await call
        assert exc_info.value.status_code == 403
        assert "администратор сайта" in exc_info.value.detail

    # Остальные поля глобальный распорядитель структуры по-прежнему правит.
    renamed = await update_subdivision(
        sub.id, SubdivisionUpdate(name="Дирекция"), db_session, identity, context
    )
    assert renamed["name"] == "Дирекция"
    assert renamed["head"] is None


@pytest.mark.asyncio
async def test_direction_and_group_with_curators(db_session):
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
    profiles = ProfileRepository(db_session)
    curator = await profiles.create(full_name="Иван Куратор")
    groups = StudyGroupRepository(db_session)
    group = await groups.create(
        title="ИКБО-01-24",
        slug=await groups.make_slug("ИКБО-01-24"),
        direction_id=direction.id,
        course=3,
        education_level="bachelor",
    )
    await groups.set_curators(group, [curator.id])
    await db_session.commit()

    fresh = await groups.get_by_id(group.id)
    assert fresh.curator_ids == [curator.id]
    assert fresh.direction.subdivision.id == sub.id
    assert fresh.course == 3
    assert fresh.education_level == "bachelor"

    assert [g.id for g in await groups.list(course=3)] == [group.id]
    assert await groups.list(course=1) == []


@pytest.mark.asyncio
async def test_study_group_list_pagination_and_scope(db_session):
    """limit/offset листают в БД, а count считает по той же области доступа."""
    subs = SubdivisionRepository(db_session)
    own = await subs.create(
        name="Кафедра ИКБО", type="department", slug=await subs.make_slug("ИКБО")
    )
    foreign = await subs.create(
        name="Кафедра ТДБО", type="department", slug=await subs.make_slug("ТДБО")
    )
    dirs = DirectionRepository(db_session)
    own_dir = await dirs.create(
        name="Программная инженерия",
        code="09.03.04",
        group_prefix="ИКБО",
        slug=await dirs.make_slug("Программная инженерия"),
        subdivision_id=own.id,
    )
    foreign_dir = await dirs.create(
        name="Графический дизайн",
        code="54.03.01",
        group_prefix="ТДБО",
        slug=await dirs.make_slug("Графический дизайн"),
        subdivision_id=foreign.id,
    )
    groups = StudyGroupRepository(db_session)
    for i in range(1, 6):
        title = f"ИКБО-0{i}-24"
        await groups.create(
            title=title, slug=await groups.make_slug(title), direction_id=own_dir.id
        )
    curated = await groups.create(
        title="ТДБО-01-24",
        slug=await groups.make_slug("ТДБО-01-24"),
        direction_id=foreign_dir.id,
    )
    await groups.create(
        title="ТДБО-02-24",
        slug=await groups.make_slug("ТДБО-02-24"),
        direction_id=foreign_dir.id,
    )
    await db_session.commit()

    # Без ограничений: страницы бьются по порядку сортировки (title, id).
    assert await groups.count() == 7
    first = await groups.list(limit=3)
    second = await groups.list(limit=3, offset=3)
    assert [g.title for g in first] == ["ИКБО-01-24", "ИКБО-02-24", "ИКБО-03-24"]
    assert [g.title for g in second] == ["ИКБО-04-24", "ИКБО-05-24", "ТДБО-01-24"]

    # Область «своя кафедра + кураторская группа с чужой»: и list, и count
    # применяют её до limit, поэтому страница полная, а total не завышен.
    scope = {"subdivision_ids": {own.id}, "group_ids": {curated.id}}
    assert await groups.count(**scope) == 6
    page = await groups.list(limit=10, **scope)
    assert [g.title for g in page] == [
        "ИКБО-01-24",
        "ИКБО-02-24",
        "ИКБО-03-24",
        "ИКБО-04-24",
        "ИКБО-05-24",
        "ТДБО-01-24",
    ]

    # Доступа по кафедрам нет вовсе — остаются только кураторские группы.
    only_curated = {"subdivision_ids": None, "group_ids": {curated.id}}
    assert await groups.count(**only_curated) == 1
    assert [g.id for g in await groups.list(**only_curated)] == [curated.id]


async def _group_with_students(db_session):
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
        title="ИКБО-01-24",
        slug=await groups.make_slug("ИКБО-01-24"),
        direction_id=direction.id,
    )
    other = await groups.create(
        title="ИКБО-02-24",
        slug=await groups.make_slug("ИКБО-02-24"),
        direction_id=direction.id,
    )
    profiles = ProfileRepository(db_session)
    petrov = await profiles.create(
        full_name="Петров Пётр",
        study_group_id=group.id,
        max_user_id=101,
        personal_number="0000123",
    )
    ivanov = await profiles.create(full_name="Иванов Иван", study_group_id=group.id)
    outsider = await profiles.create(full_name="Сидоров Сидор", study_group_id=other.id)
    await db_session.commit()
    return group, petrov, ivanov, outsider, sub


@pytest.mark.asyncio
async def test_headman_must_be_a_student_of_the_group(db_session):
    group, petrov, _ivanov, outsider, _sub = await _group_with_students(db_session)
    identity = _identity([ADMIN_ROLE], [PERM_SYSTEM_ADMIN])
    context = _context([PERM_SYSTEM_ADMIN])

    updated = await update_study_group(
        group.id,
        StudyGroupUpdate(headman_profile_id=petrov.id),
        db_session,
        identity,
        context,
    )
    assert updated["headman"] == {"id": petrov.id, "full_name": "Петров Пётр"}

    with pytest.raises(HTTPException) as exc_info:
        await update_study_group(
            group.id,
            StudyGroupUpdate(headman_profile_id=outsider.id),
            db_session,
            identity,
            context,
        )
    assert exc_info.value.status_code == 400

    kept = await update_study_group(
        group.id, StudyGroupUpdate(title="ИКБО-01-24"), db_session, identity, context
    )
    assert kept["headman"]["id"] == petrov.id
    cleared = await update_study_group(
        group.id,
        StudyGroupUpdate(headman_profile_id=None),
        db_session,
        identity,
        context,
    )
    assert cleared["headman"] is None


@pytest.mark.asyncio
async def test_group_chat_link_is_stored_and_validated(db_session):
    """Ссылка на чат правится как обычное поле группы, но только http(s)."""
    group, _petrov, _ivanov, _outsider, _sub = await _group_with_students(db_session)
    identity = _identity([ADMIN_ROLE], [PERM_SYSTEM_ADMIN])
    context = _context([PERM_SYSTEM_ADMIN])
    link = "https://max.ru/join/token"

    saved = await update_study_group(
        group.id, StudyGroupUpdate(max_chat_link=link), db_session, identity, context
    )
    assert saved["max_chat_link"] == link

    # Правка соседнего поля ссылку не трогает: её нет в payload.
    kept = await update_study_group(
        group.id, StudyGroupUpdate(course=2), db_session, identity, context
    )
    assert kept["max_chat_link"] == link

    cleared = await update_study_group(
        group.id, StudyGroupUpdate(max_chat_link=""), db_session, identity, context
    )
    assert cleared["max_chat_link"] == ""

    with pytest.raises(ValidationError):
        StudyGroupUpdate(max_chat_link="max.ru/join/token")


@pytest.mark.asyncio
async def test_group_students_roster_flags_the_headman(
    db_session, personal_fields_visible
):
    group, petrov, ivanov, outsider, _sub = await _group_with_students(db_session)
    identity = _identity([ADMIN_ROLE], [PERM_SYSTEM_ADMIN])
    context = _context([PERM_SYSTEM_ADMIN])
    await update_study_group(
        group.id,
        StudyGroupUpdate(headman_profile_id=petrov.id),
        db_session,
        identity,
        context,
    )

    items = (await list_group_students(group.id, db_session, context))["items"]
    assert [i["id"] for i in items] == [
        petrov.id,
        ivanov.id,
    ]  # headman first, then by ФИО
    assert [i["is_headman"] for i in items] == [True, False]
    assert [i["has_bot"] for i in items] == [True, False]
    assert [i["personal_number"] for i in items] == ["0000123", ""]
    assert outsider.id not in {i["id"] for i in items}

    assert not {"username", "permissions", "has_account"} & set(items[0])

    with pytest.raises(HTTPException) as exc_info:
        await list_group_students(9999, db_session, context)
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_group_roster_is_refused_outside_the_reader_scope(db_session):
    """A unit reader of another кафедра gets 403, not a filtered-but-present roster."""
    group, _petrov, _ivanov, _outsider, sub = await _group_with_students(db_session)
    stranger = _context([PERM_GROUPS_VIEW_UNIT])
    with pytest.raises(HTTPException) as exc_info:
        await list_group_students(group.id, db_session, stranger)
    assert exc_info.value.status_code == 403

    profiles = ProfileRepository(db_session)
    member = await profiles.create(full_name="Член кафедры")
    await profiles.set_subdivisions(member, [sub.id])
    await db_session.commit()
    insider = _context([PERM_GROUPS_VIEW_UNIT], await profiles.get_by_id(member.id))
    assert (await list_group_students(group.id, db_session, insider))["items"]


@pytest.mark.asyncio
async def test_unit_manager_cannot_move_a_group_out_of_their_scope(db_session):
    group, _petrov, _ivanov, _outsider, sub = await _group_with_students(db_session)
    subs = SubdivisionRepository(db_session)
    other_sub = await subs.create(
        name="Каф Б", type="department", slug=await subs.make_slug("Каф Б")
    )
    dirs = DirectionRepository(db_session)
    foreign_direction = await dirs.create(
        name="Чужое",
        code="",
        group_prefix="",
        slug=await dirs.make_slug("Чужое"),
        subdivision_id=other_sub.id,
    )
    profiles = ProfileRepository(db_session)
    head = await profiles.create(full_name="Заведующий")
    await profiles.set_subdivisions(head, [sub.id])
    await db_session.commit()

    identity = _identity([DEPARTMENT_HEAD_ROLE], [PERM_GROUPS_MANAGE_UNIT], uid=head.id)
    context = _context(
        [PERM_GROUPS_MANAGE_UNIT], await profiles.get_by_id(head.id), uid=head.id
    )
    with pytest.raises(HTTPException) as exc_info:
        await update_study_group(
            group.id,
            StudyGroupUpdate(direction_id=foreign_direction.id),
            db_session,
            identity,
            context,
        )
    assert exc_info.value.status_code == 403

    admin_context = _context([PERM_GROUPS_MANAGE_GLOBAL])
    moved = await update_study_group(
        group.id,
        StudyGroupUpdate(direction_id=foreign_direction.id),
        db_session,
        identity,
        admin_context,
    )
    assert moved["direction_id"] == foreign_direction.id


def test_scope_admin_can_manage_everything():
    scope = resolve_scope(_identity([ADMIN_ROLE], [PERM_SYSTEM_ADMIN]), None)
    assert scope.all_subdivisions and scope.can_manage_admin


def test_scope_global_manager_is_not_an_administrator():
    scope = resolve_scope(
        _identity([DIRECTOR_ROLE], [PERM_PROFILES_UPDATE_GLOBAL]), None
    )
    assert scope.all_subdivisions and not scope.can_manage_admin


@pytest.mark.asyncio
async def test_scope_department_head_is_limited_to_own_subdivision(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    subs = SubdivisionRepository(db_session)
    own = await subs.create(
        name="Каф А", type="department", slug=await subs.make_slug("Каф А")
    )
    profiles = ProfileRepository(db_session)

    head = await profiles.create(full_name="Head")
    await profiles.set_roles(head, [(await roles.get_by_code(DEPARTMENT_HEAD_ROLE)).id])
    await profiles.set_subdivisions(head, [own.id])

    member = await profiles.create(full_name="Member")
    await profiles.set_roles(member, [(await roles.get_by_code(CURATOR_ROLE)).id])
    await profiles.set_subdivisions(member, [own.id])

    outsider = await profiles.create(full_name="Outsider")
    await profiles.set_roles(outsider, [(await roles.get_by_code(CURATOR_ROLE)).id])
    await db_session.commit()

    head = await profiles.get_by_id(head.id)
    member = await profiles.get_by_id(member.id)
    outsider = await profiles.get_by_id(outsider.id)

    scope = resolve_scope(
        _identity([DEPARTMENT_HEAD_ROLE], [PERM_PROFILES_UPDATE_UNIT], uid=head.id),
        head,
    )
    assert not scope.all_subdivisions
    assert scope.subdivision_ids == {own.id}

    assert scope.can_manage_target(member)
    assert not scope.can_manage_target(outsider)


def test_unit_grant_without_membership_reaches_nobody():
    scope = resolve_scope(
        _identity([DEPARTMENT_HEAD_ROLE], [PERM_SUBDIVISIONS_MANAGE_UNIT]), None
    )
    assert not scope.all_subdivisions
    assert scope.subdivision_ids == set()
    assert not scope.covers_subdivisions([1, 2, 3])


@pytest.mark.asyncio
async def test_bot_user_upsert_is_idempotent(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    await db_session.commit()
    from src.api.routers.internal import BotUserUpsert, upsert_bot_user

    first = await upsert_bot_user(
        BotUserUpsert(max_user_id=555, first_name="Иван", surname="Петров"), db_session
    )
    assert first["created"] is True
    second = await upsert_bot_user(
        BotUserUpsert(max_user_id=555, first_name="Иван", surname="Петров"), db_session
    )
    assert second["created"] is False
    assert first["profile_id"] == second["profile_id"]

    profiles = ProfileRepository(db_session)
    profile = await profiles.get_by_max_user_id(555)
    assert profile is not None
    assert STUDENT_ROLE in profile.role_codes

    assert profile.full_name == "Петров Иван"


@pytest.mark.asyncio
async def test_study_group_lookup_returns_titles_and_skips_unknown_ids(db_session):
    """sender-service привязывает чат к группе и хранит её название снимком."""
    from src.api.routers.internal import StudyGroupLookupIn, study_groups_lookup

    group, *_rest = await _group_with_students(db_session)

    body = await study_groups_lookup(
        StudyGroupLookupIn(ids=[group.id, 999_999]), db_session
    )

    assert [item["id"] for item in body["items"]] == [group.id]
    assert body["items"][0]["title"] == group.title
    assert body["items"][0]["subdivision_id"] is not None


@pytest.mark.asyncio
async def test_study_group_lookup_returns_stored_chat_link_without_roster_access(db_session):
    from src.api.routers.internal import StudyGroupLookupIn, study_groups_lookup

    group, *_rest = await _group_with_students(db_session)
    group.max_chat_link = "https://max.ru/join/group-invitation"
    await db_session.flush()
    result = await study_groups_lookup(StudyGroupLookupIn(ids=[group.id]), db_session)
    assert result["items"][0]["max_chat_link"] == group.max_chat_link
    assert result["items"][0]["curator_context"]["students"] == []

    group.max_chat_link = ""
    await db_session.flush()
    result = await study_groups_lookup(StudyGroupLookupIn(ids=[group.id]), db_session)
    assert result["items"][0]["max_chat_link"] == ""


# --- Удаление оргструктуры доступно только администратору --------------------


async def _structure_deletion_actors(db_session):
    """Возвращает подразделение, направление, группу и двух действующих лиц."""
    group, *_rest, sub = await _group_with_students(db_session)
    direction = await DirectionRepository(db_session).get_by_id(group.direction_id)
    admin = (
        _identity([ADMIN_ROLE], [PERM_SYSTEM_ADMIN]),
        _context([PERM_SYSTEM_ADMIN]),
    )
    # Глобальный распорядитель структуры: правит её целиком, но не удаляет.
    manager_permissions = [
        PERM_SUBDIVISIONS_MANAGE_GLOBAL,
        PERM_DIRECTIONS_MANAGE_GLOBAL,
        PERM_GROUPS_MANAGE_GLOBAL,
    ]
    manager = (
        _identity([DIRECTOR_ROLE], manager_permissions, uid=2),
        _context(manager_permissions, uid=2),
    )
    return sub, direction, group, admin, manager


@pytest.mark.asyncio
async def test_structure_manager_cannot_delete_structure(db_session):
    sub, direction, group, _admin, (identity, context) = (
        await _structure_deletion_actors(db_session)
    )

    for call in (
        delete_subdivision(sub.id, True, db_session, identity, context),
        preview_subdivision_deletion(sub.id, db_session, context),
        delete_direction(direction.id, db_session, identity, context),
        delete_study_group(group.id, db_session, identity, context),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await call
        assert exc_info.value.status_code == 403
        assert "администратору" in exc_info.value.detail


@pytest.mark.asyncio
async def test_admin_deletes_structure_bottom_up(db_session):
    sub, direction, group, (identity, context), _manager = (
        await _structure_deletion_actors(db_session)
    )

    assert (await delete_study_group(group.id, db_session, identity, context))[
        "status"
    ] == "deleted"
    assert (await delete_direction(direction.id, db_session, identity, context))[
        "status"
    ] == "deleted"

    preview = await preview_subdivision_deletion(sub.id, db_session, context)
    assert preview["subdivision"]["id"] == sub.id

    # Без confirm=true удаление подразделения не проходит и у администратора.
    with pytest.raises(HTTPException) as exc_info:
        await delete_subdivision(sub.id, False, db_session, identity, context)
    assert exc_info.value.status_code == 400

    assert (await delete_subdivision(sub.id, True, db_session, identity, context))[
        "status"
    ] == "deleted"
    assert await SubdivisionRepository(db_session).get_by_id(sub.id) is None


# --- порядок типов и подчинённость ------------------------------------------------


async def _typed_subdivisions(db_session):
    subs = SubdivisionRepository(db_session)
    lab = await subs.create(name="Альфа-лаборатория", type=SUBDIVISION_TYPE_UNIT, slug="lab")
    dept = await subs.create(name="Бета-кафедра", type="department", slug="dept")
    office = await subs.create(
        name="Учебный отдел", type=SUBDIVISION_TYPE_ADMINISTRATION, slug="uo"
    )
    directorate = await subs.create(
        name="Директорат", type=SUBDIVISION_TYPE_ADMINISTRATION, slug="dir"
    )
    await db_session.commit()
    return directorate, office, dept, lab


@pytest.mark.asyncio
async def test_subdivisions_are_listed_administration_first(db_session):
    directorate, office, dept, lab = await _typed_subdivisions(db_session)
    names = [s.name for s in await SubdivisionRepository(db_session).list()]
    assert names == ["Директорат", "Учебный отдел", "Бета-кафедра", "Альфа-лаборатория"]

    profiles = ProfileRepository(db_session)
    person = await profiles.create(full_name="Совместитель")
    await profiles.set_subdivisions(person, [lab.id, dept.id, office.id])
    await db_session.commit()
    person = await profiles.get_by_id(person.id)
    from src.api.serialization import subdivision_refs

    assert [ref["name"] for ref in subdivision_refs(person)] == [
        "Учебный отдел",
        "Бета-кафедра",
        "Альфа-лаборатория",
    ]


@pytest.mark.asyncio
async def test_subdivision_parent_is_validated(db_session):
    directorate, office, dept, lab = await _typed_subdivisions(db_session)
    identity = _identity([ADMIN_ROLE], [PERM_SYSTEM_ADMIN])
    context = _context([PERM_SYSTEM_ADMIN])

    async def set_parent(sub_id, parent_id):
        return await update_subdivision(
            sub_id, SubdivisionUpdate(parent_id=parent_id), db_session, identity, context
        )

    assert (await set_parent(dept.id, directorate.id))["parent_id"] == directorate.id
    assert (await set_parent(lab.id, dept.id))["parent_id"] == dept.id

    for sub_id, parent_id in (
        (dept.id, dept.id),  # сам себе
        (directorate.id, lab.id),  # цикл через цепочку
        (dept.id, 999_999),  # несуществующий
    ):
        with pytest.raises(HTTPException) as exc_info:
            await set_parent(sub_id, parent_id)
        assert exc_info.value.status_code == 400

    created = await create_subdivision(
        SubdivisionCreate(name="Мегалаборатория", type=SUBDIVISION_TYPE_UNIT, parent_id=dept.id),
        db_session,
        identity,
        context,
    )
    assert created["parent_id"] == dept.id

    # Без поля подчинённость не меняется, null поднимает на верх иерархии.
    kept = await update_subdivision(
        lab.id, SubdivisionUpdate(name="Лаборатория"), db_session, identity, context
    )
    assert kept["parent_id"] == dept.id
    assert (await set_parent(lab.id, None))["parent_id"] is None


@pytest.mark.asyncio
async def test_unit_manager_cannot_reparent_but_may_resend_parent(db_session):
    directorate, office, dept, lab = await _typed_subdivisions(db_session)
    dept.parent_id = directorate.id
    await db_session.commit()
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    profiles = ProfileRepository(db_session)
    head = await profiles.create(full_name="Заведующий")
    await profiles.set_roles(head, [(await roles.get_by_code(DEPARTMENT_HEAD_ROLE)).id])
    await profiles.set_subdivisions(head, [dept.id])
    await db_session.commit()
    head = await profiles.get_by_id(head.id)
    permissions = [PERM_SUBDIVISIONS_MANAGE_UNIT]
    identity = _identity([DEPARTMENT_HEAD_ROLE], permissions, uid=head.id)
    context = _context(permissions, head, uid=head.id)

    # Форма присылает текущего родителя вместе с названием — это не смена.
    renamed = await update_subdivision(
        dept.id,
        SubdivisionUpdate(name="Гамма-кафедра", parent_id=directorate.id),
        db_session,
        identity,
        context,
    )
    assert renamed["name"] == "Гамма-кафедра"

    with pytest.raises(HTTPException) as exc_info:
        await update_subdivision(
            dept.id, SubdivisionUpdate(parent_id=None), db_session, identity, context
        )
    assert exc_info.value.status_code == 403


@pytest.mark.asyncio
async def test_deleting_parent_lifts_children_and_counts_staff(db_session):
    directorate, office, dept, lab = await _typed_subdivisions(db_session)
    lab.parent_id = dept.id
    await db_session.commit()
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    profiles = ProfileRepository(db_session)
    employee = await profiles.create(full_name="Сотрудник")
    await profiles.set_roles(employee, [(await roles.get_by_code(CURATOR_ROLE)).id])
    await profiles.set_subdivisions(employee, [dept.id, lab.id])
    student = await profiles.create(full_name="Студент")
    await profiles.set_roles(student, [(await roles.get_by_code(STUDENT_ROLE)).id])
    await profiles.set_subdivisions(student, [dept.id])
    await db_session.commit()

    context = _context([PERM_SYSTEM_ADMIN])
    listed = {item["id"]: item for item in (await list_subdivisions(db_session, context))["items"]}
    assert listed[dept.id]["staff_count"] == 1
    assert listed[lab.id]["staff_count"] == 1
    assert listed[office.id]["staff_count"] == 0

    preview = await preview_subdivision_deletion(dept.id, db_session, context)
    assert preview["children"] == [{"id": lab.id, "name": lab.name}]

    identity = _identity([ADMIN_ROLE], [PERM_SYSTEM_ADMIN])
    await delete_subdivision(dept.id, True, db_session, identity, context)
    lifted = await SubdivisionRepository(db_session).get_by_id(lab.id)
    await db_session.refresh(lifted)
    assert lifted.parent_id is None


@pytest.mark.asyncio
async def test_group_mailing_address_roundtrip_preserves_other_fields(db_session):
    group, *_ = await _group_with_students(db_session)
    identity = _identity([ADMIN_ROLE], [PERM_SYSTEM_ADMIN])
    context = _context([PERM_SYSTEM_ADMIN])
    saved = await update_study_group(group.id, StudyGroupUpdate(mailing_email=" RIBO0126-solovev_aa@MIREA.RU ", reference_notes="Source 2025"), db_session, identity, context)
    assert saved["mailing_email"] == "ribo0126-solovev_aa@mirea.ru"
    kept = await update_study_group(group.id, StudyGroupUpdate(course=2), db_session, identity, context)
    assert kept["mailing_email"] == saved["mailing_email"]
    assert kept["reference_notes"] == "Source 2025"
    cleared = await update_study_group(group.id, StudyGroupUpdate(mailing_email=""), db_session, identity, context)
    assert cleared["mailing_email"] == ""
    assert cleared["reference_notes"] == "Source 2025"

@pytest.mark.parametrize("value", ["no-at-sign", "a@b.ru; c@d.ru", "a@b.ru\nBcc:x@y.ru", "a@b.ru?x=y"])
def test_group_mailing_address_rejects_invalid_or_multiple_addresses(value):
    with pytest.raises(ValidationError):
        StudyGroupUpdate(mailing_email=value)
