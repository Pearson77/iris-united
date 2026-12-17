
from datetime import date

import pytest
from fastapi import BackgroundTasks, HTTPException
from pydantic import ValidationError

from src.api.routers import profiles as profiles_router
from src.api.routers.profiles import (
    MessengerBindingUpdate,
    ProfileRolesUpdate,
    ProfileUpdate,
    delete_profile,
    delete_profile_account,
    link_subdivision,
    set_messenger_bindings,
    set_profile_roles,
    unlink_subdivision,
    update_profile,
    update_profile_account,
)
from src.api.serialization import profile_mask, serialize_profile
from src.core.security import hash_password
from src.db.models import (
    ADMIN_ROLE,
    CURATOR_ROLE,
    DIRECTOR_ROLE,
    FUNDING_TYPE_BUDGET,
    STUDENT_ROLE,
    SUBDIVISION_TYPE_DEPARTMENT,
)
from src.permissions.catalog import (
    PERM_ACCOUNTS_MANAGE_UNIT,
    PERM_PROFILE_MEMBERSHIPS_MANAGE_GLOBAL,
    PERM_PROFILE_MEMBERSHIPS_MANAGE_UNIT,
    PERM_PROFILES_UPDATE_UNIT,
    PERM_PROFILES_VIEW_UNIT,
    PERM_ROLES_ASSIGN_GLOBAL,
    PERM_ROLES_ASSIGN_UNIT,
    PERM_SYSTEM_ADMIN,
)
from src.repositories.account_repository import AccountRepository
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.session_repository import SessionRepository
from src.repositories.structure_repository import SubdivisionRepository
from src.services.auth_service import VerifiedIdentity
from src.services.policy import build_context, load_context


def _identity(uid: int = 1) -> VerifiedIdentity:
    return VerifiedIdentity(
        user_id=uid,
        username="actor",
        roles=[ADMIN_ROLE],
        highest_role=ADMIN_ROLE,
        permissions=[PERM_SYSTEM_ADMIN],
    )


def _admin_context(uid: int = 1):
    return build_context([PERM_SYSTEM_ADMIN], None, profile_id=uid)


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


async def _member(
    session, name: str, subdivision_ids: list[int], *, role_code: str = CURATOR_ROLE
):
    profiles = ProfileRepository(session)
    role = await RoleRepository(session).get_by_code(role_code)
    profile = await profiles.create(full_name=name)
    await profiles.set_roles(profile, [role.id])
    if subdivision_ids:
        await profiles.set_subdivisions(profile, subdivision_ids)
    await session.commit()
    return await profiles.get_by_id(profile.id)


@pytest.mark.asyncio
async def test_scoped_manager_cannot_drop_a_membership_they_cannot_see(db_session):
    left, right = await _two_departments(db_session)
    target = await _member(db_session, "Двухкафедренный", [left.id, right.id])
    manager = await _member(db_session, "Заведующий А", [left.id])
    context = build_context(
        [PERM_PROFILE_MEMBERSHIPS_MANAGE_UNIT], manager, profile_id=manager.id
    )

    # They may unlink their own кафедра...
    result = await unlink_subdivision(
        target.id,
        left.id,
        session=db_session,
        identity=_identity(manager.id),
        context=context,
    )
    assert left.id not in result["subdivision_ids"]
    assert right.id in result["subdivision_ids"]

    # ...but not the кафедра they have no claim on.
    with pytest.raises(HTTPException) as exc:
        await unlink_subdivision(
            target.id,
            right.id,
            session=db_session,
            identity=_identity(manager.id),
            context=context,
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_link_subdivision_refuses_a_foreign_subdivision(db_session):
    left, right = await _two_departments(db_session)
    target = await _member(db_session, "Сотрудник", [left.id])
    manager = await _member(db_session, "Заведующий А", [left.id])
    context = build_context(
        [PERM_PROFILE_MEMBERSHIPS_MANAGE_UNIT], manager, profile_id=manager.id
    )

    with pytest.raises(HTTPException) as exc:
        await link_subdivision(
            target.id,
            right.id,
            session=db_session,
            identity=_identity(manager.id),
            context=context,
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_global_membership_manager_links_anything(db_session):
    left, right = await _two_departments(db_session)
    target = await _member(db_session, "Сотрудник", [left.id])
    context = build_context(
        [PERM_PROFILE_MEMBERSHIPS_MANAGE_GLOBAL], None, profile_id=99
    )
    result = await link_subdivision(
        target.id, right.id, session=db_session, identity=_identity(99), context=context
    )
    assert set(result["subdivision_ids"]) == {left.id, right.id}


# --- roles -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_role_assignment_cannot_grant_administrator(db_session):
    left, _right = await _two_departments(db_session)
    target = await _member(db_session, "Сотрудник", [left.id])
    admin_role = await RoleRepository(db_session).get_by_code(ADMIN_ROLE)
    context = build_context([PERM_ROLES_ASSIGN_GLOBAL], None, profile_id=99)

    with pytest.raises(HTTPException) as exc:
        await set_profile_roles(
            target.id,
            ProfileRolesUpdate(role_ids=[admin_role.id]),
            session=db_session,
            identity=_identity(99),
            context=context,
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_nobody_edits_their_own_roles(db_session):
    left, _right = await _two_departments(db_session)
    manager = await _member(db_session, "Заведующий А", [left.id])
    director_role = await RoleRepository(db_session).get_by_code(DIRECTOR_ROLE)
    context = build_context([PERM_ROLES_ASSIGN_GLOBAL], manager, profile_id=manager.id)

    with pytest.raises(HTTPException) as exc:
        await set_profile_roles(
            manager.id,
            ProfileRolesUpdate(role_ids=[director_role.id]),
            session=db_session,
            identity=_identity(manager.id),
            context=context,
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_unit_role_assignment_stops_at_the_subdivision_border(db_session):
    left, right = await _two_departments(db_session)
    outsider = await _member(db_session, "Чужой", [right.id])
    manager = await _member(db_session, "Заведующий А", [left.id])
    curator_role = await RoleRepository(db_session).get_by_code(CURATOR_ROLE)
    context = build_context([PERM_ROLES_ASSIGN_UNIT], manager, profile_id=manager.id)

    with pytest.raises(HTTPException) as exc:
        await set_profile_roles(
            outsider.id,
            ProfileRolesUpdate(role_ids=[curator_role.id]),
            session=db_session,
            identity=_identity(manager.id),
            context=context,
        )
    assert exc.value.status_code == 403


# --- accounts --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_profile_editor_cannot_touch_the_account(db_session):
    left, _right = await _two_departments(db_session)
    target = await _member(db_session, "Сотрудник", [left.id])
    await AccountRepository(db_session).create(
        profile_id=target.id, username="user1", password_hash=hash_password("secret123")
    )
    await db_session.commit()
    manager = await _member(db_session, "Заведующий А", [left.id])
    context = build_context([PERM_PROFILES_UPDATE_UNIT], manager, profile_id=manager.id)

    with pytest.raises(HTTPException) as exc:
        await update_profile_account(
            target.id,
            __import__(
                "src.api.routers.profiles", fromlist=["ProfileAccountUpdate"]
            ).ProfileAccountUpdate(is_active=False),
            session=db_session,
            identity=_identity(manager.id),
            context=context,
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_disabling_an_account_ends_its_sessions(db_session):
    from datetime import datetime, timedelta, timezone

    from src.api.routers.profiles import ProfileAccountUpdate

    left, _right = await _two_departments(db_session)
    target = await _member(db_session, "Сотрудник", [left.id])
    accounts = AccountRepository(db_session)
    account = await accounts.create(
        profile_id=target.id, username="user1", password_hash=hash_password("secret123")
    )
    sessions = SessionRepository(db_session)
    await sessions.create_access(
        "tok", account.id, "user1", datetime.now(timezone.utc) + timedelta(hours=1)
    )
    await sessions.create_refresh(
        "ref", account.id, "user1", datetime.now(timezone.utc) + timedelta(days=1)
    )
    await db_session.commit()

    manager = await _member(db_session, "Заведующий А", [left.id])
    context = build_context([PERM_ACCOUNTS_MANAGE_UNIT], manager, profile_id=manager.id)
    await update_profile_account(
        target.id,
        ProfileAccountUpdate(is_active=False),
        session=db_session,
        identity=_identity(manager.id),
        context=context,
    )
    assert await sessions.get_access("tok") is None
    assert await sessions.get_refresh("ref") is None


@pytest.mark.asyncio
async def test_removing_a_login_keeps_the_person(db_session):
    """Проверяет сохранение профиля после отзыва доступа."""
    left, _right = await _two_departments(db_session)
    target = await _member(db_session, "Сотрудник", [left.id])
    await AccountRepository(db_session).create(
        profile_id=target.id, username="user1", password_hash=hash_password("secret123")
    )
    await db_session.commit()

    result = await delete_profile_account(
        target.id, session=db_session, identity=_identity(), context=_admin_context()
    )
    assert result["has_account"] is False
    assert await ProfileRepository(db_session).get_by_id(target.id) is not None


@pytest.mark.asyncio
async def test_messenger_bindings_are_administrator_only(db_session):
    left, _right = await _two_departments(db_session)
    target = await _member(db_session, "Сотрудник", [left.id])
    manager = await _member(db_session, "Заведующий А", [left.id])
    context = build_context([PERM_ACCOUNTS_MANAGE_UNIT], manager, profile_id=manager.id)

    with pytest.raises(HTTPException) as exc:
        await set_messenger_bindings(
            target.id,
            MessengerBindingUpdate(max_user_id=555),
            session=db_session,
            identity=_identity(manager.id),
            context=context,
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_administrator_binds_and_clears_messenger_ids(db_session):
    left, _right = await _two_departments(db_session)
    target = await _member(db_session, "Сотрудник", [left.id])
    target_id = target.id

    bound = await set_messenger_bindings(
        target_id,
        MessengerBindingUpdate(max_user_id=555, telegram_user_id=777),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )
    assert bound["max_user_id"] == "555"
    assert bound["telegram_user_id"] == "777"

    cleared = await set_messenger_bindings(
        target_id,
        MessengerBindingUpdate(max_user_id=None, telegram_user_id=None),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )
    assert cleared["max_user_id"] is None
    assert cleared["telegram_user_id"] is None
    db_session.expire_all()
    persisted = await ProfileRepository(db_session).get_by_id(target_id)
    assert persisted.max_user_id is None
    assert persisted.telegram_user_id is None


@pytest.mark.asyncio
async def test_manual_binding_schedules_dialog_metadata_update(
    db_session, monkeypatch
):
    left, _right = await _two_departments(db_session)
    target = await _member(db_session, "Сотрудник", [left.id])
    delivered: list[dict] = []

    async def fake_notify(_settings, **payload):
        delivered.append(payload)
        return True

    monkeypatch.setattr(
        profiles_router, "notify_dialog_binding_changes", fake_notify
    )
    background_tasks = BackgroundTasks()
    await set_messenger_bindings(
        target.id,
        MessengerBindingUpdate(max_user_id=555),
        background_tasks=background_tasks,
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )

    await background_tasks()
    assert delivered == [
        {
            "profile_id": target.id,
            "full_name": "Сотрудник",
            "changes": [
                {
                    "channel": "max",
                    "old_user_id": None,
                    "new_user_id": 555,
                }
            ],
        }
    ]


@pytest.mark.asyncio
async def test_max_int64_messenger_id_is_preserved_from_decimal_string(db_session):
    left, _right = await _two_departments(db_session)
    target = await _member(db_session, "Сотрудник", [left.id])
    target_id = target.id
    max_int64 = 2**63 - 1

    bound = await set_messenger_bindings(
        target_id,
        MessengerBindingUpdate(max_user_id=str(max_int64)),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )

    assert bound["max_user_id"] == str(max_int64)
    db_session.expire_all()
    persisted = await ProfileRepository(db_session).get_by_id(target_id)
    assert persisted.max_user_id == max_int64


@pytest.mark.asyncio
async def test_messenger_id_already_bound_elsewhere_is_rejected(db_session):
    left, _right = await _two_departments(db_session)
    first = await _member(db_session, "Первый", [left.id])
    second = await _member(db_session, "Второй", [left.id])
    await set_messenger_bindings(
        first.id,
        MessengerBindingUpdate(max_user_id=1000),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )
    with pytest.raises(HTTPException) as exc:
        await set_messenger_bindings(
            second.id,
            MessengerBindingUpdate(max_user_id=1000),
            session=db_session,
            identity=_identity(),
            context=_admin_context(),
        )
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_the_same_number_may_be_a_max_id_and_a_telegram_id(db_session):
    left, _right = await _two_departments(db_session)
    max_user = await _member(db_session, "MAX-пользователь", [left.id])
    telegram_user = await _member(db_session, "Telegram-пользователь", [left.id])

    await set_messenger_bindings(
        max_user.id,
        MessengerBindingUpdate(max_user_id=4242),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )
    bound = await set_messenger_bindings(
        telegram_user.id,
        MessengerBindingUpdate(telegram_user_id=4242),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )
    assert bound["telegram_user_id"] == "4242"


@pytest.mark.asyncio
async def test_omitting_a_messenger_id_leaves_it_unchanged(db_session):
    left, _right = await _two_departments(db_session)
    target = await _member(db_session, "Сотрудник", [left.id])
    await set_messenger_bindings(
        target.id,
        MessengerBindingUpdate(max_user_id=999),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )

    updated = await set_messenger_bindings(
        target.id,
        MessengerBindingUpdate(telegram_user_id=111),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )
    assert updated["max_user_id"] == "999"
    assert updated["telegram_user_id"] == "111"


@pytest.mark.asyncio
async def test_profile_deletion_is_administrator_only(db_session):
    left, _right = await _two_departments(db_session)
    target = await _member(db_session, "Сотрудник", [left.id])
    manager = await _member(db_session, "Заведующий А", [left.id])
    context = build_context([PERM_ACCOUNTS_MANAGE_UNIT], manager, profile_id=manager.id)

    with pytest.raises(HTTPException) as exc:
        await delete_profile(
            target.id,
            session=db_session,
            identity=_identity(manager.id),
            context=context,
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_profile_update_dto_carries_no_roles_or_memberships(db_session):
    fields = set(ProfileUpdate.model_fields)
    assert not fields & {
        "role_ids",
        "subdivision_ids",
        "max_user_id",
        "telegram_user_id",
    }


@pytest.mark.asyncio
async def test_updating_a_profile_of_another_subdivision_is_refused(db_session):
    left, right = await _two_departments(db_session)
    outsider = await _member(db_session, "Чужой", [right.id])
    manager = await _member(db_session, "Заведующий А", [left.id])
    context = await load_context(db_session, manager.id)
    context = build_context([PERM_PROFILES_UPDATE_UNIT], manager, profile_id=manager.id)

    with pytest.raises(HTTPException) as exc:
        await update_profile(
            outsider.id,
            ProfileUpdate(full_name="Переименован"),
            session=db_session,
            identity=_identity(manager.id),
            context=context,
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_personal_folder_url_is_stored_and_cleared(db_session):
    left, _right = await _two_departments(db_session)
    curator = await _member(db_session, "Куратор", [left.id])
    folder = "https://cloud.mirea.ru/index.php/s/abc123"

    saved = await update_profile(
        curator.id,
        ProfileUpdate(personal_folder_url=folder),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )
    assert saved["personal_folder_url"] == folder

    cleared = await update_profile(
        curator.id,
        ProfileUpdate(personal_folder_url=""),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )
    assert cleared["personal_folder_url"] == ""


@pytest.mark.asyncio
async def test_personal_folder_url_must_be_an_absolute_http_link(db_session):
    with pytest.raises(ValidationError):
        ProfileUpdate(personal_folder_url="cloud.mirea.ru/s/abc123")


@pytest.mark.asyncio
async def test_student_fields_are_stored_and_cleared(
    db_session, personal_fields_visible
):
    left, _right = await _two_departments(db_session)
    student = await _member(db_session, "Студент", [left.id], role_code=STUDENT_ROLE)

    saved = await update_profile(
        student.id,
        ProfileUpdate(
            birth_date=date(2001, 1, 1),
            personal_number="0000123",
            funding_type=FUNDING_TYPE_BUDGET,
        ),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )
    assert saved["birth_date"] == "2001-01-01"
    assert saved["personal_number"] == "0000123"
    assert saved["funding_type"] == FUNDING_TYPE_BUDGET

    # Явный `null` стирает дату, пустая строка — номер и вид затрат.
    cleared = await update_profile(
        student.id,
        ProfileUpdate(birth_date=None, personal_number="", funding_type=""),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )
    assert cleared["birth_date"] is None
    assert cleared["personal_number"] == ""
    assert cleared["funding_type"] == ""


@pytest.mark.asyncio
async def test_omitting_the_birth_date_leaves_it_unchanged(
    db_session, personal_fields_visible
):
    left, _right = await _two_departments(db_session)
    student = await _member(db_session, "Студент", [left.id], role_code=STUDENT_ROLE)
    await update_profile(
        student.id,
        ProfileUpdate(birth_date=date(2001, 1, 1)),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )

    # Форма, которая правит только номер, не должна стирать дату рождения.
    kept = await update_profile(
        student.id,
        ProfileUpdate(personal_number="777"),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )
    assert kept["birth_date"] == "2001-01-01"


def test_funding_type_rejects_an_unknown_code():
    with pytest.raises(ValidationError):
        ProfileUpdate(funding_type="целевое")


@pytest.mark.asyncio
async def test_student_fields_are_hidden_from_those_who_cannot_view_the_person(
    db_session, personal_fields_visible
):
    left, right = await _two_departments(db_session)
    student = await _member(db_session, "Студент", [left.id], role_code=STUDENT_ROLE)
    await update_profile(
        student.id,
        ProfileUpdate(
            birth_date=date(2001, 1, 1),
            personal_number="0000123",
            funding_type=FUNDING_TYPE_BUDGET,
        ),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )
    fresh = await ProfileRepository(db_session).get_by_id(student.id)

    # Чужая кафедра карточку не открывает — значит, не видит и личных данных.
    stranger = await _member(db_session, "Сосед", [right.id])
    outsider = build_context([PERM_PROFILES_VIEW_UNIT], stranger, profile_id=stranger.id)
    hidden = serialize_profile(fresh, profile_mask(outsider, fresh))
    assert hidden["birth_date"] is None
    assert hidden["personal_number"] == ""
    assert hidden["funding_type"] == ""

    # Куратор своей кафедры — видит: ему с этими данными и работать.
    curator = await _member(db_session, "Куратор", [left.id])
    viewer = build_context([PERM_PROFILES_VIEW_UNIT], curator, profile_id=curator.id)
    visible = serialize_profile(fresh, profile_mask(viewer, fresh))
    assert visible["birth_date"] == "2001-01-01"
    assert visible["personal_number"] == "0000123"
    assert visible["funding_type"] == FUNDING_TYPE_BUDGET


@pytest.mark.asyncio
async def test_personal_folder_url_is_hidden_from_those_who_cannot_manage_the_account(
    db_session,
):
    left, _right = await _two_departments(db_session)
    curator = await _member(db_session, "Куратор", [left.id])
    await update_profile(
        curator.id,
        ProfileUpdate(personal_folder_url="https://cloud.mirea.ru/index.php/s/abc123"),
        session=db_session,
        identity=_identity(),
        context=_admin_context(),
    )
    fresh = await ProfileRepository(db_session).get_by_id(curator.id)

    # Просмотр людей своего подразделения не даёт управлять их учётками, поэтому
    # ссылка на личную папку такому наблюдателю не возвращается.
    observer = await _member(db_session, "Коллега", [left.id])
    viewer = build_context([PERM_PROFILES_VIEW_UNIT], observer, profile_id=observer.id)
    hidden = serialize_profile(fresh, profile_mask(viewer, fresh))
    assert hidden["personal_folder_url"] == ""

    visible = serialize_profile(fresh, profile_mask(_admin_context(), fresh))
    assert visible["personal_folder_url"] == "https://cloud.mirea.ru/index.php/s/abc123"
