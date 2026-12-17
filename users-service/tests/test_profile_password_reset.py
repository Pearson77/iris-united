"""Сброс паролей при выгрузке сотрудников.

Действие необратимое и доступно только администратору, поэтому здесь одинаково
важны оба конца: и что доступ выдаётся правильно, и что чужому его выдать
нельзя, а при отказе в базе не меняется ничего.
"""

from base64 import b64decode
from datetime import datetime, timedelta, timezone
from io import BytesIO

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook

from src.api.routers.profiles import ProfileExportRequest, export_profiles
from src.core.security import hash_password, verify_password
from src.db.models import EMPLOYEE_ROLE, STUDENT_ROLE
from src.permissions.catalog import (
    PERM_ACCOUNTS_MANAGE_GLOBAL,
    PERM_PROFILES_VIEW_GLOBAL,
    PERM_SYSTEM_ADMIN,
)
from src.repositories.account_repository import AccountRepository
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.session_repository import SessionRepository
from src.services.account_reset import MAX_PASSWORD_RESET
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


def _by_full_name(payload: dict[str, str]) -> dict[str, dict[str, str]]:
    """Строки файла как «ФИО -> {колонка: значение}»."""
    rows = _rows(payload)
    headers = rows[0]
    return {row[headers.index("ФИО")]: dict(zip(headers, row)) for row in rows[1:]}


async def _employee(session, roles, *, full_name: str, surname: str = ""):
    employee_role = await roles.get_by_code(EMPLOYEE_ROLE)
    profiles = ProfileRepository(session)
    profile = await profiles.create(full_name=full_name, surname=surname)
    await profiles.set_roles(profile, [employee_role.id])
    return profile


async def _admin(session, roles):
    return await _employee(session, roles, full_name="Админ", surname="Админов")


def _request(profile_ids: list[int], **overrides) -> ProfileExportRequest:
    payload = {
        "kind": "employees",
        "fields": ["full_name", "access_status"],
        "profile_ids": profile_ids,
        "reset_passwords": True,
    }
    payload.update(overrides)
    return ProfileExportRequest(**payload)


@pytest.mark.asyncio
async def test_reset_replaces_password_and_keeps_login(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    admin = await _admin(db_session, roles)
    employee = await _employee(
        db_session, roles, full_name="Иванов Иван Иванович", surname="Иванов"
    )
    await AccountRepository(db_session).create(
        profile_id=employee.id,
        username="ivanov",
        password_hash=hash_password("old-password"),
    )
    await db_session.commit()
    admin = await ProfileRepository(db_session).get_by_id(admin.id)

    payload = await export_profiles(
        _request([employee.id]),
        session=db_session,
        identity=_identity(admin.id),
        context=build_context([PERM_SYSTEM_ADMIN], admin),
    )

    row = _by_full_name(payload)["Иванов Иван Иванович"]
    assert row["Логин"] == "ivanov"
    account = await AccountRepository(db_session).get_by_profile_id(employee.id)
    assert not verify_password("old-password", account.password_hash)
    assert verify_password(row["Пароль"], account.password_hash)


@pytest.mark.asyncio
async def test_reset_creates_account_for_employee_without_access(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    admin = await _admin(db_session, roles)
    employee = await _employee(
        db_session, roles, full_name="Петров Пётр Петрович", surname="Петров"
    )
    await db_session.commit()
    admin = await ProfileRepository(db_session).get_by_id(admin.id)

    payload = await export_profiles(
        _request([employee.id]),
        session=db_session,
        identity=_identity(admin.id),
        context=build_context([PERM_SYSTEM_ADMIN], admin),
    )

    row = _by_full_name(payload)["Петров Пётр Петрович"]
    assert row["Логин"] == "petrov"
    account = await AccountRepository(db_session).get_by_profile_id(employee.id)
    assert account is not None
    assert account.is_active is True
    assert verify_password(row["Пароль"], account.password_hash)


@pytest.mark.asyncio
async def test_blocked_account_gets_password_but_stays_blocked(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    admin = await _admin(db_session, roles)
    employee = await _employee(
        db_session, roles, full_name="Сидоров Пётр", surname="Сидоров"
    )
    await AccountRepository(db_session).create(
        profile_id=employee.id,
        username="sidorov",
        password_hash=hash_password("old-password"),
        is_active=False,
    )
    await db_session.commit()
    admin = await ProfileRepository(db_session).get_by_id(admin.id)

    payload = await export_profiles(
        _request([employee.id]),
        session=db_session,
        identity=_identity(admin.id),
        context=build_context([PERM_SYSTEM_ADMIN], admin),
    )

    row = _by_full_name(payload)["Сидоров Пётр"]
    assert row["Статус доступа"] == "Доступ заблокирован"
    account = await AccountRepository(db_session).get_by_profile_id(employee.id)
    assert account.is_active is False
    assert verify_password(row["Пароль"], account.password_hash)


@pytest.mark.asyncio
async def test_namesakes_get_numbered_logins(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    admin = await _admin(db_session, roles)
    first = await _employee(db_session, roles, full_name="Иванов Иван", surname="Иванов")
    second = await _employee(
        db_session, roles, full_name="Иванов Сергей", surname="Иванов"
    )
    third = await _employee(db_session, roles, full_name="Иванов Пётр", surname="Иванов")
    # Логин `ivanov` уже занят третьим однофамильцем, поэтому нумерация должна
    # начаться со второго свободного, а не с первого.
    await AccountRepository(db_session).create(
        profile_id=third.id,
        username="ivanov",
        password_hash=hash_password("old-password"),
    )
    await db_session.commit()
    admin = await ProfileRepository(db_session).get_by_id(admin.id)

    payload = await export_profiles(
        _request([first.id, second.id]),
        session=db_session,
        identity=_identity(admin.id),
        context=build_context([PERM_SYSTEM_ADMIN], admin),
    )

    rows = _by_full_name(payload)
    assert rows["Иванов Иван"]["Логин"] == "ivanov2"
    assert rows["Иванов Сергей"]["Логин"] == "ivanov3"


@pytest.mark.asyncio
async def test_actor_own_password_is_not_reset(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    admin = await _admin(db_session, roles)
    await AccountRepository(db_session).create(
        profile_id=admin.id,
        username="admin",
        password_hash=hash_password("my-password"),
    )
    await db_session.commit()
    admin = await ProfileRepository(db_session).get_by_id(admin.id)

    payload = await export_profiles(
        _request([admin.id]),
        session=db_session,
        identity=_identity(admin.id),
        context=build_context([PERM_SYSTEM_ADMIN], admin),
    )

    row = _by_full_name(payload)["Админ"]
    assert row["Пароль"] == "Не сброшен"
    assert row["Логин"] == "admin"
    account = await AccountRepository(db_session).get_by_profile_id(admin.id)
    assert verify_password("my-password", account.password_hash)


@pytest.mark.asyncio
async def test_reset_kills_active_sessions(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    admin = await _admin(db_session, roles)
    employee = await _employee(
        db_session, roles, full_name="Иванов Иван", surname="Иванов"
    )
    account = await AccountRepository(db_session).create(
        profile_id=employee.id,
        username="ivanov",
        password_hash=hash_password("old-password"),
    )
    sessions = SessionRepository(db_session)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
    await sessions.create_access(
        token="access-token",
        account_id=account.id,
        username="ivanov",
        expires_at=expires_at,
    )
    await sessions.create_refresh(
        token="refresh-token",
        account_id=account.id,
        username="ivanov",
        expires_at=expires_at,
    )
    await db_session.commit()
    admin = await ProfileRepository(db_session).get_by_id(admin.id)

    await export_profiles(
        _request([employee.id]),
        session=db_session,
        identity=_identity(admin.id),
        context=build_context([PERM_SYSTEM_ADMIN], admin),
    )

    assert await sessions.list_access_for_account(account.id) == []
    assert await sessions.list_refresh_for_account(account.id) == []


@pytest.mark.asyncio
async def test_non_admin_cannot_reset_and_changes_nothing(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    manager = await _employee(
        db_session, roles, full_name="Менеджер", surname="Менеджеров"
    )
    employee = await _employee(
        db_session, roles, full_name="Иванов Иван", surname="Иванов"
    )
    await AccountRepository(db_session).create(
        profile_id=employee.id,
        username="ivanov",
        password_hash=hash_password("old-password"),
    )
    await db_session.commit()
    manager = await ProfileRepository(db_session).get_by_id(manager.id)

    # Прав на профили и на учётные записи здесь достаточно для любой поштучной
    # операции -- и всё равно мало для массового сброса.
    with pytest.raises(HTTPException) as failure:
        await export_profiles(
            _request([employee.id]),
            session=db_session,
            identity=_identity(manager.id),
            context=build_context(
                [PERM_PROFILES_VIEW_GLOBAL, PERM_ACCOUNTS_MANAGE_GLOBAL], manager
            ),
        )

    assert failure.value.status_code == 403
    account = await AccountRepository(db_session).get_by_profile_id(employee.id)
    assert verify_password("old-password", account.password_hash)


@pytest.mark.asyncio
async def test_students_export_rejects_reset(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    student_role = await roles.get_by_code(STUDENT_ROLE)
    admin = await _admin(db_session, roles)
    profiles = ProfileRepository(db_session)
    student = await profiles.create(full_name="Студент", surname="Студентов")
    await profiles.set_roles(student, [student_role.id])
    await db_session.commit()
    admin = await ProfileRepository(db_session).get_by_id(admin.id)

    with pytest.raises(HTTPException) as failure:
        await export_profiles(
            _request([student.id], kind="students"),
            session=db_session,
            identity=_identity(admin.id),
            context=build_context([PERM_SYSTEM_ADMIN], admin),
        )

    assert failure.value.status_code == 400
    assert await AccountRepository(db_session).get_by_profile_id(student.id) is None


@pytest.mark.asyncio
async def test_reset_above_limit_is_rejected(db_session, monkeypatch):
    monkeypatch.setattr("src.api.routers.profiles.MAX_PASSWORD_RESET", 1)
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    admin = await _admin(db_session, roles)
    first = await _employee(db_session, roles, full_name="Первый", surname="Первов")
    second = await _employee(db_session, roles, full_name="Второй", surname="Второв")
    await db_session.commit()
    admin = await ProfileRepository(db_session).get_by_id(admin.id)

    with pytest.raises(HTTPException) as failure:
        await export_profiles(
            _request([first.id, second.id]),
            session=db_session,
            identity=_identity(admin.id),
            context=build_context([PERM_SYSTEM_ADMIN], admin),
        )

    assert failure.value.status_code == 400
    accounts = AccountRepository(db_session)
    assert await accounts.get_by_profile_id(first.id) is None
    assert await accounts.get_by_profile_id(second.id) is None


@pytest.mark.asyncio
async def test_login_and_password_columns_are_added_even_if_not_selected(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    admin = await _admin(db_session, roles)
    employee = await _employee(
        db_session, roles, full_name="Иванов Иван", surname="Иванов"
    )
    await db_session.commit()
    admin = await ProfileRepository(db_session).get_by_id(admin.id)

    payload = await export_profiles(
        _request([employee.id], fields=["full_name"]),
        session=db_session,
        identity=_identity(admin.id),
        context=build_context([PERM_SYSTEM_ADMIN], admin),
    )

    assert _rows(payload)[0] == ("ФИО", "Логин", "Пароль")


@pytest.mark.asyncio
async def test_export_without_flag_leaves_accounts_untouched(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    admin = await _admin(db_session, roles)
    employee = await _employee(
        db_session, roles, full_name="Иванов Иван", surname="Иванов"
    )
    await AccountRepository(db_session).create(
        profile_id=employee.id,
        username="ivanov",
        password_hash=hash_password("old-password"),
    )
    await db_session.commit()
    admin = await ProfileRepository(db_session).get_by_id(admin.id)

    payload = await export_profiles(
        _request([employee.id], reset_passwords=False),
        session=db_session,
        identity=_identity(admin.id),
        context=build_context([PERM_SYSTEM_ADMIN], admin),
    )

    assert "Пароль" not in _rows(payload)[0]
    account = await AccountRepository(db_session).get_by_profile_id(employee.id)
    assert verify_password("old-password", account.password_hash)


def test_limit_is_conservative():
    """Потолок не должен незаметно уехать вверх: он и есть защита от «всем сразу»."""
    assert MAX_PASSWORD_RESET <= 200
