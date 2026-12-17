"""Проверяет область доступа куратора-преподавателя после ввода в эксплуатацию.

Куратор перестал быть «человеком с одной кнопкой»: он видит свою кафедру целиком
(на просмотр), открывает свои курируемые группы даже на чужой кафедре и больше не
попадает в раздел переписки с ботом. Здесь же пришпилено главное ограничение,
которое расширение прав НЕ должно было тронуть: полная блокировка персональных
данных (`USERS_HIDE_PERSONAL_FIELDS`) сильнее любой области доступа.
"""

import pytest
from fastapi import HTTPException

from src.api.routers.profiles import ProfileExportRequest, export_profiles, get_profile
from src.api.routers.study_groups import list_group_students
from src.db.models import (
    ADMIN_ROLE,
    CURATOR_ROLE,
    DEPARTMENT_HEAD_ROLE,
    ROLE_PERMISSIONS,
    STUDENT_ROLE,
    SUBDIVISION_TYPE_DEPARTMENT,
)
from src.permissions.catalog import (
    PERM_CHATS_VIEW_CURATED,
    PERM_DIALOGS_VIEW_CURATED,
    PERM_DIALOGS_WRITE_CURATED,
    PERM_GROUPS_VIEW_CURATED,
    PERM_GROUPS_VIEW_UNIT,
    PERM_PROFILES_UPDATE_UNIT,
    PERM_PROFILES_VIEW_UNIT,
    PERM_SYSTEM_ADMIN,
    closure,
)
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.structure_repository import (
    DirectionRepository,
    StudyGroupRepository,
    SubdivisionRepository,
)
from src.services.auth_service import VerifiedIdentity
from src.services.policy import ACT_VIEW, RES_GROUPS, build_context, load_context


CURATOR_GRANTS = set(ROLE_PERMISSIONS[CURATOR_ROLE])


def _identity(profile, role_code: str) -> VerifiedIdentity:
    return VerifiedIdentity(
        user_id=profile.id,
        username=f"user{profile.id}",
        roles=[role_code],
        highest_role=role_code,
        permissions=list(ROLE_PERMISSIONS[role_code]),
    )


async def _two_departments(session):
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


async def _group(session, subdivision_id: int, title: str, slug: str):
    direction = await DirectionRepository(session).create(
        name=f"Направление {title}",
        slug=f"dir-{slug}",
        subdivision_id=subdivision_id,
        code="09.03.01",
        group_prefix=title.split("-")[0],
    )
    await session.commit()
    group = await StudyGroupRepository(session).create(
        title=title, slug=slug, direction_id=direction.id
    )
    await session.commit()
    return await StudyGroupRepository(session).get_by_id(group.id)


async def _person(
    session,
    full_name: str,
    role_code: str,
    *,
    subdivision_id: int | None = None,
    study_group_id: int | None = None,
    curates=None,
):
    """Заводит человека целиком до первого чтения профиля.

    Кураторство назначается здесь же, а не отдельным шагом: связь, созданная
    после того, как профиль уже попал в сессию, не видна его `curator_links`
    без сброса кэша, и контекст авторизации получается пустым.
    """
    profiles = ProfileRepository(session)
    role = await RoleRepository(session).get_by_code(role_code)
    profile = await profiles.create(
        full_name=full_name,
        surname=full_name.split()[0],
        personal_number="20-1234",
    )
    await profiles.set_roles(profile, [role.id])
    if subdivision_id is not None:
        await profiles.set_subdivisions(profile, [subdivision_id])
    if study_group_id is not None:
        await profiles.set_study_group(profile, study_group_id)
    if curates is not None:
        await StudyGroupRepository(session).set_curators(curates, [profile.id])
    await session.commit()
    return await profiles.get_by_id(profile.id)


# --- каталог прав ------------------------------------------------------------------


def test_curator_sees_his_department():
    effective = closure(CURATOR_GRANTS)
    assert PERM_PROFILES_VIEW_UNIT in effective
    assert PERM_GROUPS_VIEW_UNIT in effective
    # Кураторство остаётся доступным и через unit-право: его раскрывает implies.
    assert PERM_GROUPS_VIEW_CURATED in effective


def test_curator_has_no_dialogs():
    """Раздел «Диалоги» открывают только коды dialogs.* — их у куратора нет."""
    effective = closure(CURATOR_GRANTS)
    assert PERM_DIALOGS_WRITE_CURATED not in effective
    assert PERM_DIALOGS_VIEW_CURATED not in effective


def test_curator_sees_chats_of_his_groups_only():
    effective = closure(CURATOR_GRANTS)
    assert PERM_CHATS_VIEW_CURATED in effective
    assert "chats.view.unit" not in effective
    assert "chats.manage.unit" not in effective


def test_curator_cannot_edit_anyone():
    """Расширение — только на просмотр: запись осталась у руководства кафедры."""
    effective = closure(CURATOR_GRANTS)
    assert PERM_PROFILES_UPDATE_UNIT not in effective
    assert "structure.groups.manage.unit" not in effective


# --- курируемая группа вне своей кафедры --------------------------------------------


@pytest.mark.asyncio
async def test_curated_group_of_a_foreign_department_is_reachable(db_session):
    """Та самая «Учебная группа вне вашей зоны доступа» у своей же группы."""
    left, right = await _two_departments(db_session)
    foreign_group = await _group(db_session, right.id, "ЭФБО-01-24", "efbo-01-24")
    curator = await _person(
        db_session,
        "Куратор Чужой",
        CURATOR_ROLE,
        subdivision_id=left.id,
        curates=foreign_group,
    )

    context = await load_context(db_session, curator.id)
    assert context.allows_group(right.id, foreign_group.id, RES_GROUPS, ACT_VIEW)

    payload = await list_group_students(
        foreign_group.id, session=db_session, context=context
    )
    assert payload["items"] == []


@pytest.mark.asyncio
async def test_group_of_a_foreign_department_stays_closed(db_session):
    """Расширение до кафедры не открывает соседнюю кафедру."""
    left, right = await _two_departments(db_session)
    foreign_group = await _group(db_session, right.id, "ИКБО-02-24", "ikbo-02-24")
    curator = await _person(
        db_session, "Куратор Свой", CURATOR_ROLE, subdivision_id=left.id
    )

    context = await load_context(db_session, curator.id)
    with pytest.raises(HTTPException) as exc:
        await list_group_students(
            foreign_group.id, session=db_session, context=context
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_curated_group_does_not_grant_management(db_session):
    """У ресурса `structure.groups` области `curated` для manage нет вовсе."""
    left, right = await _two_departments(db_session)
    foreign_group = await _group(db_session, right.id, "ЭФБО-03-24", "efbo-03-24")
    head = await _person(
        db_session,
        "Заведующий А",
        DEPARTMENT_HEAD_ROLE,
        subdivision_id=left.id,
        curates=foreign_group,
    )

    context = await load_context(db_session, head.id)
    assert context.allows_group(right.id, foreign_group.id, RES_GROUPS, ACT_VIEW)
    assert not context.allows_group(
        right.id, foreign_group.id, RES_GROUPS, "manage"
    )


# --- ссылка на профиль в MAX --------------------------------------------------------


@pytest.mark.asyncio
async def test_curator_links_max_profile_of_his_students_only(db_session):
    """Куратору кнопка «Профиль в MAX» положена, но только по своим студентам.

    Раздела «Диалоги» у куратора нет, поэтому область у ссылки своя --
    `broadcasts.create`: курируемая группа проходит, остальная кафедра нет.
    """
    left, _right = await _two_departments(db_session)
    curated = await _group(db_session, left.id, "ИКБО-06-24", "ikbo-06-24")
    other = await _group(db_session, left.id, "ИКБО-07-24", "ikbo-07-24")
    mine = await _person(
        db_session, "Студент Свой", STUDENT_ROLE, study_group_id=curated.id
    )
    stranger = await _person(
        db_session, "Студент Чужой", STUDENT_ROLE, study_group_id=other.id
    )
    colleague = await _person(
        db_session, "Коллега Кафедральный", CURATOR_ROLE, subdivision_id=left.id
    )
    curator = await _person(
        db_session,
        "Куратор Групповой",
        CURATOR_ROLE,
        subdivision_id=left.id,
        curates=curated,
    )

    context = await load_context(db_session, curator.id)
    assert context.can_link_max_profile(mine)
    # Куратору без роли кафедры открыты только курируемые группы.
    assert context.can_view_profile(mine)
    assert not context.can_view_profile(stranger)
    assert not context.can_link_max_profile(stranger)
    assert not context.can_link_max_profile(colleague)


@pytest.mark.asyncio
async def test_department_head_links_max_profile_across_his_unit(db_session):
    """Заведующему кафедрой ссылка открыта по всем её людям, но не по соседней."""
    left, right = await _two_departments(db_session)
    group = await _group(db_session, right.id, "ЭФБО-08-24", "efbo-08-24")
    stranger = await _person(
        db_session, "Студент Соседний", STUDENT_ROLE, study_group_id=group.id
    )
    colleague = await _person(
        db_session, "Коллега Кафедральный", CURATOR_ROLE, subdivision_id=left.id
    )
    head = await _person(
        db_session, "Заведующий А", DEPARTMENT_HEAD_ROLE, subdivision_id=left.id
    )

    context = await load_context(db_session, head.id)
    assert context.can_link_max_profile(colleague)
    assert not context.can_link_max_profile(stranger)


@pytest.mark.asyncio
async def test_student_never_links_max_profile(db_session):
    """Права обращаться к людям нет — нет и ссылки."""
    left, _right = await _two_departments(db_session)
    group = await _group(db_session, left.id, "ИКБО-09-24", "ikbo-09-24")
    peer = await _person(
        db_session, "Студент Сосед", STUDENT_ROLE, study_group_id=group.id
    )
    student = await _person(
        db_session, "Студент Обычный", STUDENT_ROLE, study_group_id=group.id
    )

    context = await load_context(db_session, student.id)
    assert not context.can_link_max_profile(peer)


# --- полная блокировка персональных данных ------------------------------------------


@pytest.mark.asyncio
async def test_widened_curator_still_sees_no_personal_data(db_session):
    """Сокрытие персональных данных сильнее любой области доступа.

    Куратору открыта карточка студента курируемой группы. Контакты, дата
    рождения и личный номер при этом остаются пустыми: их убирает не маска
    прав, а флаг `USERS_HIDE_PERSONAL_FIELDS`.
    """
    left, _right = await _two_departments(db_session)
    group = await _group(db_session, left.id, "ИКБО-04-24", "ikbo-04-24")
    student = await _person(
        db_session, "Студент Кафедральный", STUDENT_ROLE, study_group_id=group.id
    )
    curator = await _person(
        db_session, "Куратор Свой", CURATOR_ROLE, subdivision_id=left.id, curates=group
    )

    context = await load_context(db_session, curator.id)
    card = await get_profile(student.id, session=db_session, context=context)

    assert card["contacts"] == []
    assert card["personal_number"] == ""
    assert card["birth_date"] is None


@pytest.mark.asyncio
async def test_group_roster_hides_personal_number_from_curator(db_session):
    """Состав группы закрыт правами на группу, но не обходит сокрытие."""
    left, _right = await _two_departments(db_session)
    group = await _group(db_session, left.id, "ИКБО-05-24", "ikbo-05-24")
    student = await _person(
        db_session, "Студент Курируемый", STUDENT_ROLE, study_group_id=group.id
    )
    curator = await _person(
        db_session,
        "Куратор Групповой",
        CURATOR_ROLE,
        subdivision_id=left.id,
        curates=group,
    )

    context = await load_context(db_session, curator.id)
    payload = await list_group_students(group.id, session=db_session, context=context)

    assert [item["id"] for item in payload["items"]] == [student.id]
    assert payload["items"][0]["personal_number"] == ""


# --- технические идентификаторы -----------------------------------------------------


@pytest.mark.asyncio
async def test_only_admin_exports_messenger_ids(db_session):
    left, _right = await _two_departments(db_session)
    head = await _person(
        db_session, "Заведующий А", DEPARTMENT_HEAD_ROLE, subdivision_id=left.id
    )
    context = await load_context(db_session, head.id)

    with pytest.raises(HTTPException) as exc:
        await export_profiles(
            ProfileExportRequest(
                kind="employees", fields=["full_name", "max_id"], profile_ids=[head.id]
            ),
            session=db_session,
            identity=_identity(head, DEPARTMENT_HEAD_ROLE),
            context=context,
        )
    assert exc.value.status_code == 403

    admin_context = build_context([PERM_SYSTEM_ADMIN], head, profile_id=head.id)
    payload = await export_profiles(
        ProfileExportRequest(
            kind="employees", fields=["full_name", "max_id"], profile_ids=[head.id]
        ),
        session=db_session,
        identity=VerifiedIdentity(
            user_id=head.id,
            username="admin",
            roles=[ADMIN_ROLE],
            highest_role=ADMIN_ROLE,
            permissions=[PERM_SYSTEM_ADMIN],
        ),
        context=admin_context,
    )
    assert payload["format"] == "xlsx"


# --- ранговый предел у руководства кафедры -------------------------------------------


@pytest.mark.asyncio
async def test_head_edits_his_people_but_not_his_superiors(db_session):
    """Заведующий правит кафедру, но не вышестоящего, который на ней числится."""
    from src.api.routers.profiles import ProfileUpdate, update_profile
    from src.db.models import DEPUTY_DIRECTOR_ROLE, EMPLOYEE_ROLE

    left, _right = await _two_departments(db_session)
    head = await _person(
        db_session, "Заведующий А", DEPARTMENT_HEAD_ROLE, subdivision_id=left.id
    )
    subordinate = await _person(
        db_session, "Сотрудник А", EMPLOYEE_ROLE, subdivision_id=left.id
    )
    superior = await _person(
        db_session, "Зам Директора", DEPUTY_DIRECTOR_ROLE, subdivision_id=left.id
    )
    context = await load_context(db_session, head.id)

    updated = await update_profile(
        subordinate.id,
        ProfileUpdate(surname="Новая"),
        session=db_session,
        identity=_identity(head, DEPARTMENT_HEAD_ROLE),
        context=context,
    )
    assert updated["surname"] == "Новая"

    with pytest.raises(HTTPException) as exc:
        await update_profile(
            superior.id,
            ProfileUpdate(surname="Подмена"),
            session=db_session,
            identity=_identity(head, DEPARTMENT_HEAD_ROLE),
            context=context,
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_superior_card_reports_it_is_not_editable(db_session):
    """Фронтенд не гадает: признак правки считает бэкенд."""
    from src.db.models import DEPUTY_DIRECTOR_ROLE, EMPLOYEE_ROLE

    left, _right = await _two_departments(db_session)
    head = await _person(
        db_session, "Заведующий А", DEPARTMENT_HEAD_ROLE, subdivision_id=left.id
    )
    subordinate = await _person(
        db_session, "Сотрудник А", EMPLOYEE_ROLE, subdivision_id=left.id
    )
    superior = await _person(
        db_session, "Зам Директора", DEPUTY_DIRECTOR_ROLE, subdivision_id=left.id
    )
    context = await load_context(db_session, head.id)

    # Смотреть вышестоящего коллегу заведующему никто не запрещал.
    assert (
        await get_profile(superior.id, session=db_session, context=context)
    )["can_edit"] is False
    assert (
        await get_profile(subordinate.id, session=db_session, context=context)
    )["can_edit"] is True


@pytest.mark.asyncio
async def test_head_cannot_hand_out_a_role_above_his_own(db_session):
    from src.api.routers.profiles import ProfileRolesUpdate, set_profile_roles
    from src.db.models import CURATOR_ROLE as CUR, DEPUTY_DIRECTOR_ROLE, EMPLOYEE_ROLE

    left, _right = await _two_departments(db_session)
    head = await _person(
        db_session, "Заведующий А", DEPARTMENT_HEAD_ROLE, subdivision_id=left.id
    )
    target = await _person(
        db_session, "Сотрудник А", EMPLOYEE_ROLE, subdivision_id=left.id
    )
    context = await load_context(db_session, head.id)
    roles = RoleRepository(db_session)
    curator_role = await roles.get_by_code(CUR)
    deputy_director_role = await roles.get_by_code(DEPUTY_DIRECTOR_ROLE)
    own_role = await roles.get_by_code(DEPARTMENT_HEAD_ROLE)

    fresh = await set_profile_roles(
        target.id,
        ProfileRolesUpdate(role_ids=[curator_role.id]),
        session=db_session,
        identity=_identity(head, DEPARTMENT_HEAD_ROLE),
        context=context,
    )
    assert [role["code"] for role in fresh["roles"]] == [CUR]

    for role in (own_role, deputy_director_role):
        with pytest.raises(HTTPException) as exc:
            await set_profile_roles(
                target.id,
                ProfileRolesUpdate(role_ids=[role.id]),
                session=db_session,
                identity=_identity(head, DEPARTMENT_HEAD_ROLE),
                context=context,
            )
        assert exc.value.status_code == 403
