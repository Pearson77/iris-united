"""Проверяет область справочника людей и маскирование карточек."""

import pytest
from fastapi import HTTPException

from src.api.routers.profiles import (
    get_profile,
    list_audit_actors,
    list_profile_filters,
    list_profiles,
)
from src.db.models import (
    ACADEMIC_OFFICE_ROLE,
    CURATOR_ROLE,
    DEPARTMENT_HEAD_ROLE,
    EMPLOYEE_ROLE,
    ROLE_PERMISSIONS,
    SUBDIVISION_TYPE_DEPARTMENT,
)
from src.permissions.catalog import PERM_PROFILES_VIEW_GLOBAL, PERM_PROFILES_VIEW_UNIT
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.structure_repository import (
    DirectionRepository,
    StudyGroupRepository,
    SubdivisionRepository,
)
from src.services.auth_service import VerifiedIdentity
from src.services.policy import build_context, load_context


async def _seed(session):
    """Two кафедры, and one person of each role in each of them."""
    await RoleRepository(session).ensure_seed()
    subs = SubdivisionRepository(session)
    left = await subs.create(
        name="Кафедра А", slug="kafedra-a", type=SUBDIVISION_TYPE_DEPARTMENT
    )
    right = await subs.create(
        name="Кафедра Б", slug="kafedra-b", type=SUBDIVISION_TYPE_DEPARTMENT
    )
    await session.commit()
    return left, right


async def _person(session, full_name: str, role_code: str, subdivision_id: int | None):
    profiles = ProfileRepository(session)
    role = await RoleRepository(session).get_by_code(role_code)
    profile = await profiles.create(full_name=full_name, surname=full_name.split()[0])
    await profiles.set_roles(profile, [role.id])
    if subdivision_id is not None:
        await profiles.set_subdivisions(profile, [subdivision_id])
    await session.commit()
    return profile


def _identity_for(profile, role_code: str) -> VerifiedIdentity:
    return VerifiedIdentity(
        user_id=profile.id,
        username=f"user{profile.id}",
        roles=[role_code],
        highest_role=role_code,
        permissions=list(ROLE_PERMISSIONS[role_code]),
    )


def _names(payload) -> set[str]:
    return {item["full_name"] for item in payload["items"]}


def test_global_profile_view_is_seeded_for_academic_office_and_above():
    assert PERM_PROFILES_VIEW_GLOBAL in ROLE_PERMISSIONS[ACADEMIC_OFFICE_ROLE]
    # A заведующий кафедрой stays scoped to their кафедра.
    assert PERM_PROFILES_VIEW_GLOBAL not in ROLE_PERMISSIONS[DEPARTMENT_HEAD_ROLE]
    assert PERM_PROFILES_VIEW_UNIT in ROLE_PERMISSIONS[DEPARTMENT_HEAD_ROLE]


@pytest.mark.asyncio
async def test_audit_actor_directory_returns_only_identifiers_and_full_names(
    db_session,
):
    first = await ProfileRepository(db_session).create(
        full_name="Иванов Иван Иванович", max_user_id=101, telegram_user_id=201
    )
    second = await ProfileRepository(db_session).create(
        full_name="Петрова Анна Сергеевна"
    )
    await db_session.commit()

    payload = await list_audit_actors(session=db_session)

    assert payload == {
        "items": [
            {
                "id": first.id,
                "full_name": "Иванов Иван Иванович",
                "max_user_id": 101,
                "telegram_user_id": 201,
            },
            {
                "id": second.id,
                "full_name": "Петрова Анна Сергеевна",
                "max_user_id": None,
                "telegram_user_id": None,
            },
        ]
    }


# --- list reach ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_academic_office_sees_every_subdivision(db_session):
    left, right = await _seed(db_session)
    await _person(db_session, "Левин Лев", DEPARTMENT_HEAD_ROLE, left.id)
    await _person(db_session, "Правин Пров", DEPARTMENT_HEAD_ROLE, right.id)
    actor = await _person(db_session, "Уолев Ульян", ACADEMIC_OFFICE_ROLE, None)

    payload = await list_profiles(
        session=db_session,
        identity=_identity_for(actor, ACADEMIC_OFFICE_ROLE),
        context=await load_context(db_session, actor.id),
    )
    assert {"Левин Лев", "Правин Пров", "Уолев Ульян"} <= _names(payload)


@pytest.mark.asyncio
async def test_department_head_sees_only_own_subdivision(db_session):
    left, right = await _seed(db_session)
    await _person(db_session, "Правин Пров", DEPARTMENT_HEAD_ROLE, right.id)
    colleague = await _person(db_session, "Ленин Лука", DEPARTMENT_HEAD_ROLE, left.id)
    actor = await _person(db_session, "Левин Лев", DEPARTMENT_HEAD_ROLE, left.id)

    payload = await list_profiles(
        session=db_session,
        identity=_identity_for(actor, DEPARTMENT_HEAD_ROLE),
        context=await load_context(db_session, actor.id),
    )
    names = _names(payload)
    assert names == {"Левин Лев", "Ленин Лука"}
    assert colleague.full_name in names


@pytest.mark.asyncio
async def test_student_enters_the_unit_scope_through_their_group(db_session):
    """A student holds no membership row -- their кафедра comes via group -> direction."""
    left, _right = await _seed(db_session)
    dirs = DirectionRepository(db_session)
    direction = await dirs.create(
        name="Направление",
        code="",
        group_prefix="",
        slug="napravlenie",
        subdivision_id=left.id,
    )
    groups = StudyGroupRepository(db_session)
    group = await groups.create(
        title="ИКБО-01-24", slug="ikbo-01-24", direction_id=direction.id
    )
    profiles = ProfileRepository(db_session)
    student = await profiles.create(
        full_name="Студентов Студент", study_group_id=group.id
    )
    await db_session.commit()

    actor = await _person(db_session, "Левин Лев", DEPARTMENT_HEAD_ROLE, left.id)
    payload = await list_profiles(
        session=db_session,
        identity=_identity_for(actor, DEPARTMENT_HEAD_ROLE),
        context=await load_context(db_session, actor.id),
    )
    assert student.full_name in _names(payload)


@pytest.mark.asyncio
async def test_plain_employee_without_subdivision_still_sees_themselves(db_session):
    left, _right = await _seed(db_session)
    await _person(db_session, "Левин Лев", DEPARTMENT_HEAD_ROLE, left.id)
    actor = await _person(db_session, "Одинов Олег", EMPLOYEE_ROLE, None)

    payload = await list_profiles(
        session=db_session,
        identity=_identity_for(actor, EMPLOYEE_ROLE),
        context=await load_context(db_session, actor.id),
    )
    assert _names(payload) == {"Одинов Олег"}


@pytest.mark.asyncio
async def test_unit_reader_without_membership_sees_only_themselves(db_session):
    left, _right = await _seed(db_session)
    await _person(db_session, "Левин Лев", DEPARTMENT_HEAD_ROLE, left.id)
    actor = await _person(db_session, "Безкафедров Борис", DEPARTMENT_HEAD_ROLE, None)

    payload = await list_profiles(
        session=db_session,
        identity=_identity_for(actor, DEPARTMENT_HEAD_ROLE),
        context=await load_context(db_session, actor.id),
    )
    assert _names(payload) == {"Безкафедров Борис"}


@pytest.mark.asyncio
async def test_head_may_open_a_colleague_of_own_subdivision(db_session):
    left, _right = await _seed(db_session)
    colleague = await _person(db_session, "Ленин Лука", DEPARTMENT_HEAD_ROLE, left.id)
    actor = await _person(db_session, "Левин Лев", DEPARTMENT_HEAD_ROLE, left.id)

    card = await get_profile(
        colleague.id,
        session=db_session,
        context=await load_context(db_session, actor.id),
    )
    assert card["full_name"] == "Ленин Лука"


@pytest.mark.asyncio
async def test_head_cannot_open_a_profile_of_another_subdivision(db_session):
    left, right = await _seed(db_session)
    stranger = await _person(db_session, "Правин Пров", DEPARTMENT_HEAD_ROLE, right.id)
    actor = await _person(db_session, "Левин Лев", DEPARTMENT_HEAD_ROLE, left.id)

    with pytest.raises(HTTPException) as exc:
        await get_profile(
            stranger.id,
            session=db_session,
            context=await load_context(db_session, actor.id),
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_a_reader_who_manages_nobody_gets_no_account_internals(db_session):
    """«Сотрудник УО» sees everyone but manages nobody: no login or permissions.

    Роли в эти «внутренности учётной записи» не входят: должность человека -- то
    же самое сведение о нём, что подразделение, и читателю справочника она видна.
    Скрыты остаются логин, наличие учётки и её эффективные права.
    """
    left, _right = await _seed(db_session)
    target = await _person(db_session, "Левин Лев", DEPARTMENT_HEAD_ROLE, left.id)
    actor = await _person(db_session, "Уолев Ульян", ACADEMIC_OFFICE_ROLE, None)

    card = await get_profile(
        target.id, session=db_session, context=await load_context(db_session, actor.id)
    )
    assert card["full_name"] == "Левин Лев"
    assert card["account_visible"] is False
    assert card["username"] is None
    assert card["has_account"] is None
    assert card["permissions"] == []
    assert [role["code"] for role in card["roles"]] == [DEPARTMENT_HEAD_ROLE]
    assert card["roles_visible"] is True


@pytest.mark.asyncio
async def test_a_unit_viewer_sees_the_roles_of_a_colleague_in_the_subdivision(db_session):
    """Ответственный за воспитательную работу видит должности коллег по кафедре.

    У этой роли есть `profiles.view.unit`, но нет `accounts.manage.unit`.
    Пока роли шли под маской account, карточка коллеги приходила с пустым
    списком, и интерфейс писал «Роли не назначены» там, где роль есть.
    (Куратору без роли кафедры коллеги больше не открыты: только его группы.)
    """
    left, _right = await _seed(db_session)
    target = await _person(db_session, "Левин Лев", DEPARTMENT_HEAD_ROLE, left.id)
    actor = await _person(db_session, "Кураев Кузьма", "educational_work_responsible", left.id)

    card = await get_profile(
        target.id, session=db_session, context=await load_context(db_session, actor.id)
    )
    assert [role["code"] for role in card["roles"]] == [DEPARTMENT_HEAD_ROLE]
    assert card["roles_visible"] is True
    # Управление учётной записью ему по-прежнему закрыто.
    assert card["account_visible"] is False
    assert card["permissions"] == []


@pytest.mark.asyncio
async def test_roles_stay_hidden_from_someone_who_cannot_see_the_profile(db_session):
    """Роли закрыты тем же правом, что и сама карточка, — не шире."""
    left, right = await _seed(db_session)
    stranger = await _person(db_session, "Правин Пров", DEPARTMENT_HEAD_ROLE, right.id)
    actor = await _person(db_session, "Кураев Кузьма", CURATOR_ROLE, left.id)

    with pytest.raises(HTTPException) as exc:
        await get_profile(
            stranger.id,
            session=db_session,
            context=await load_context(db_session, actor.id),
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_messenger_identifiers_are_administrator_only(db_session):
    left, _right = await _seed(db_session)
    profiles = ProfileRepository(db_session)
    target = await profiles.create(
        full_name="Ботов Бот", max_user_id=777, telegram_user_id=888
    )
    await profiles.set_subdivisions(target, [left.id])
    await db_session.commit()
    manager = await _person(db_session, "Левин Лев", DEPARTMENT_HEAD_ROLE, left.id)

    card = await get_profile(
        target.id,
        session=db_session,
        context=await load_context(db_session, manager.id),
    )
    assert card["technical_visible"] is False
    assert card["max_user_id"] is None
    assert card["telegram_user_id"] is None

    assert card["has_max_binding"] is True
    assert card["has_telegram_binding"] is True

    admin_card = await get_profile(
        target.id,
        session=db_session,
        context=build_context(["system.admin"], None, profile_id=manager.id),
    )
    assert admin_card["max_user_id"] == "777"
    assert admin_card["telegram_user_id"] == "888"


@pytest.mark.asyncio
async def test_a_page_is_cut_by_the_database_and_total_counts_the_whole_selection(
    db_session,
):
    """`limit`/`offset` режут выборку в SQL, а `total` считает её целиком.

    Именно это отличает настоящую пагинацию от нарезки в браузере: страница
    приходит короткой, но размер выборки от этого не меняется.
    """
    left, _right = await _seed(db_session)
    for index in range(7):
        await _person(
            db_session, f"Иванов Иван {index}", DEPARTMENT_HEAD_ROLE, left.id
        )
    actor = await _person(db_session, "Уолев Ульян", ACADEMIC_OFFICE_ROLE, None)
    context = await load_context(db_session, actor.id)
    identity = _identity_for(actor, ACADEMIC_OFFICE_ROLE)

    first = await list_profiles(
        limit=3, session=db_session, identity=identity, context=context
    )
    second = await list_profiles(
        limit=3, offset=3, session=db_session, identity=identity, context=context
    )

    # Семь заведующих плюс сам актор.
    assert first["total"] == second["total"] == 8
    assert len(first["items"]) == 3
    assert len(second["items"]) == 3
    # Страницы не пересекаются и идут подряд: порядок полный (ФИО, затем id).
    assert not {p["id"] for p in first["items"]} & {p["id"] for p in second["items"]}
    everything = await list_profiles(
        session=db_session, identity=identity, context=context
    )
    names = [p["full_name"] for p in everything["items"]]
    assert [p["full_name"] for p in first["items"]] == names[:3]
    assert [p["full_name"] for p in second["items"]] == names[3:6]


@pytest.mark.asyncio
async def test_search_and_kind_narrow_the_selection_before_the_page_is_cut(db_session):
    """Отбор идёт до нарезки: иначе страница 1 фильтровалась бы уже после."""
    left, _right = await _seed(db_session)
    await _person(db_session, "Петров Пётр", DEPARTMENT_HEAD_ROLE, left.id)
    await _person(db_session, "Сидоров Сидор", DEPARTMENT_HEAD_ROLE, left.id)
    actor = await _person(db_session, "Уолев Ульян", ACADEMIC_OFFICE_ROLE, None)
    context = await load_context(db_session, actor.id)
    identity = _identity_for(actor, ACADEMIC_OFFICE_ROLE)

    # Подстрока в том же регистре: тесты идут на SQLite, а его LOWER() работает
    # только с латиницей, поэтому складывание регистра кириллицы здесь не
    # проверить. В бою база PostgreSQL, и ILIKE складывает регистр как надо.
    found = await list_profiles(
        search="етров",
        limit=10,
        session=db_session,
        identity=identity,
        context=context,
    )
    assert found["total"] == 1
    assert [p["full_name"] for p in found["items"]] == ["Петров Пётр"]

    # Ни у кого из них нет учебной группы и роли `student` — среди обучающихся
    # их быть не должно.
    students = await list_profiles(
        kind="student", session=db_session, identity=identity, context=context
    )
    assert students["total"] == 0


@pytest.mark.asyncio
async def test_a_page_never_leaks_past_the_readers_scope(db_session):
    """Пагинация не расширяет область: чужая кафедра не всплывает на второй странице."""
    left, right = await _seed(db_session)
    for index in range(4):
        await _person(db_session, f"Левин Лев {index}", DEPARTMENT_HEAD_ROLE, left.id)
    for index in range(4):
        await _person(db_session, f"Правин Пров {index}", DEPARTMENT_HEAD_ROLE, right.id)
    actor = await _person(db_session, "Левин Лидер", DEPARTMENT_HEAD_ROLE, left.id)
    context = await load_context(db_session, actor.id)
    identity = _identity_for(actor, DEPARTMENT_HEAD_ROLE)

    seen: set[str] = set()
    for offset in (0, 3, 6):
        page = await list_profiles(
            limit=3,
            offset=offset,
            session=db_session,
            identity=identity,
            context=context,
        )
        assert page["total"] == 5  # четверо своих плюс сам актор
        seen.update(p["full_name"] for p in page["items"])
    assert not any(name.startswith("Правин") for name in seen)
    assert len(seen) == 5


@pytest.mark.asyncio
async def test_filter_options_cover_the_whole_scope_not_just_one_page(db_session):
    """Варианты фильтров считаются по всей области, иначе фильтр сузил бы сам себя."""
    left, right = await _seed(db_session)
    await _person(db_session, "Левин Лев", DEPARTMENT_HEAD_ROLE, left.id)
    await _person(db_session, "Кураев Кузьма", CURATOR_ROLE, left.id)
    await _person(db_session, "Правин Пров", DEPARTMENT_HEAD_ROLE, right.id)
    actor = await _person(db_session, "Левин Лидер", DEPARTMENT_HEAD_ROLE, left.id)
    context = await load_context(db_session, actor.id)
    identity = _identity_for(actor, DEPARTMENT_HEAD_ROLE)

    facets = await list_profile_filters(
        kind="staff", session=db_session, identity=identity, context=context
    )
    codes = {role["code"] for role in facets["roles"]}
    assert DEPARTMENT_HEAD_ROLE in codes
    assert CURATOR_ROLE in codes
    # Своя кафедра — да, чужая — нет: фасеты подчиняются той же области.
    assert facets["subdivision_ids"] == [left.id]


@pytest.mark.asyncio
async def test_filters_accept_several_values(db_session):
    """Фильтр таблицы с флажками: подходит профиль с любым из отмеченных значений."""
    left, right = await _seed(db_session)
    await _person(db_session, "Левин Лев", DEPARTMENT_HEAD_ROLE, left.id)
    await _person(db_session, "Кураев Кузьма", CURATOR_ROLE, left.id)
    await _person(db_session, "Правин Пров", DEPARTMENT_HEAD_ROLE, right.id)
    actor = await _person(db_session, "Уолев Ульян", ACADEMIC_OFFICE_ROLE, None)
    context = await load_context(db_session, actor.id)
    identity = _identity_for(actor, ACADEMIC_OFFICE_ROLE)

    both = await list_profiles(
        subdivision_id=[left.id, right.id], session=db_session, identity=identity, context=context
    )
    assert _names(both) == {"Левин Лев", "Кураев Кузьма", "Правин Пров"}

    heads_left = await list_profiles(
        subdivision_id=[left.id], role=[DEPARTMENT_HEAD_ROLE],
        session=db_session, identity=identity, context=context,
    )
    assert _names(heads_left) == {"Левин Лев"}

    # Пустое значение старого клиента означает «все», а не «ничего».
    everyone = await list_profiles(
        role=[""], session=db_session, identity=identity, context=context
    )
    assert {"Левин Лев", "Кураев Кузьма", "Правин Пров"} <= _names(everyone)
