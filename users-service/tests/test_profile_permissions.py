from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from src.api.routers.profiles import (
    ProfilePermissionsUpdate, get_profile_permissions, set_profile_permissions,
)
from src.config import get_settings
from src.db.models import Profile, ROLE_DISPLAY_ORDER
from src.permissions.catalog import (
    PERM_ACCOUNTS_MANAGE_GLOBAL, PERM_ADMISSION_VIEW,
    PERM_PROFILES_UPDATE_GLOBAL, PERM_PROFILES_VIEW_GLOBAL,
    PERM_SYSTEM_ADMIN, PERMISSION_DEFINITIONS, closure, resolve_permissions,
    PERM_BROADCASTS_VIEW_OWN,
    PERM_ACCOUNT_MANAGE_SELF,
)
from src.repositories.account_repository import AccountRepository
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.session_repository import SessionRepository
from src.services.auth_service import AuthService, VerifiedIdentity
from src.services.policy import build_context, load_context


def identity():
    return VerifiedIdentity(user_id=999, username="admin", roles=["admin"],
                            highest_role="admin", permissions=[PERM_SYSTEM_ADMIN])


async def student(session):
    roles = RoleRepository(session)
    await roles.ensure_seed()
    profiles = ProfileRepository(session)
    profile = await profiles.create(full_name="Студент")
    await profiles.set_roles(profile, [(await roles.get_by_code("student")).id])
    await session.commit()
    return profile


@pytest.mark.asyncio
async def test_direct_grants_persist_expand_and_do_not_change_roles(db_session):
    profile = await student(db_session)
    result = await set_profile_permissions(
        profile.id, ProfilePermissionsUpdate(permissions=[PERM_PROFILES_UPDATE_GLOBAL] * 2),
        session=db_session, identity=identity(),
        context=build_context([PERM_SYSTEM_ADMIN], None, profile_id=999),
    )
    assert result["direct_permissions"] == [PERM_PROFILES_UPDATE_GLOBAL]
    # Прямая выдача хранится, но действует в границах роли: студенту
    # глобальные права на профили не открываются (access_boundaries).
    assert PERM_PROFILES_UPDATE_GLOBAL not in result["effective_permissions"]
    assert PERM_PROFILES_VIEW_GLOBAL not in result["effective_permissions"]
    assert PERM_PROFILES_VIEW_GLOBAL not in result["inherited_permissions"]
    db_session.expunge_all()
    stored = (await db_session.execute(select(Profile).where(Profile.id == profile.id))).scalar_one()
    assert stored.role_codes == ["student"]
    assert (await load_context(db_session, profile.id)).permissions == frozenset(stored.permission_codes)


@pytest.mark.asyncio
async def test_removing_direct_grants_keeps_inherited_access(db_session):
    profile = await student(db_session)
    context = build_context([PERM_SYSTEM_ADMIN], None, profile_id=999)
    # Профиль после commit протух: права берём через API, а не ленивой загрузкой.
    inherited = set((await get_profile_permissions(
        profile.id, session=db_session, identity=identity(), context=context))["effective_permissions"])
    await set_profile_permissions(profile.id, ProfilePermissionsUpdate(permissions=[PERM_BROADCASTS_VIEW_OWN]),
                                  session=db_session, identity=identity(), context=context)
    result = await set_profile_permissions(profile.id, ProfilePermissionsUpdate(permissions=[]),
                                          session=db_session, identity=identity(), context=context)
    assert set(result["effective_permissions"]) == inherited
    assert result["direct_permissions"] == []
    assert (await get_profile_permissions(profile.id, session=db_session, identity=identity(), context=context)) == result


@pytest.mark.asyncio
@pytest.mark.parametrize("codes", [["missing.permission"], [PERM_SYSTEM_ADMIN], [PERM_ADMISSION_VIEW, "missing.permission"]])
async def test_invalid_or_internal_grants_are_atomic(db_session, codes):
    profile = await student(db_session)
    profile.direct_permissions = [PERM_ADMISSION_VIEW]
    await db_session.commit()
    with pytest.raises(HTTPException) as exc:
        await set_profile_permissions(profile.id, ProfilePermissionsUpdate(permissions=codes),
                                      session=db_session, identity=identity(),
                                      context=build_context([PERM_SYSTEM_ADMIN], None, profile_id=999))
    assert exc.value.status_code == 400
    assert profile.direct_permissions == [PERM_ADMISSION_VIEW]


@pytest.mark.asyncio
async def test_account_manager_cannot_assign_personal_permissions(db_session):
    profile = await student(db_session)
    with pytest.raises(HTTPException) as exc:
        await set_profile_permissions(profile.id, ProfilePermissionsUpdate(permissions=[PERM_ADMISSION_VIEW]),
                                      session=db_session, identity=identity(),
                                      context=build_context([PERM_ACCOUNTS_MANAGE_GLOBAL], None, profile_id=999))
    assert exc.value.status_code == 403
    assert profile.direct_permissions == []


@pytest.mark.asyncio
async def test_existing_session_observes_grant_and_revocation(db_session):
    profile = await student(db_session)
    account = await AccountRepository(db_session).create(profile_id=profile.id, username="student", password_hash="unused")
    await SessionRepository(db_session).create_access("existing-token", account.id, "student",
                                                     datetime.now(timezone.utc) + timedelta(hours=1))
    await db_session.commit()
    service = AuthService(db_session, get_settings())
    context = build_context([PERM_SYSTEM_ADMIN], None, profile_id=999)
    for codes, denied in (([PERM_BROADCASTS_VIEW_OWN], []), ([], ['profiles.avatar.update.self']), ([], [])):
        await set_profile_permissions(profile.id, ProfilePermissionsUpdate(permissions=codes, denied_permissions=denied),
                                      session=db_session, identity=identity(), context=context)
        verified = await service.verify("existing-token")
        assert verified is not None
        assert (PERM_BROADCASTS_VIEW_OWN in verified.permissions) == bool(codes)
        assert ('profiles.avatar.update.self' in verified.permissions) == (not denied)


@pytest.mark.asyncio
async def test_all_requested_roles_exist_and_seed_is_idempotent(db_session):
    roles = RoleRepository(db_session)
    await roles.ensure_seed()
    expected = {
        "director": "Директор института", "deputy_director": "Заместитель директора",
        "department_head": "Заведующий кафедрой", "deputy_department_head": "Зам. заведующего кафедрой",
        "curator": "Куратор-преподаватель", "teacher": "Преподаватель",
        "laboratory_head": "Заведующий лабораторией", "deputy_laboratory_head": "Зам. заведующего лабораторией",
        "engineer": "Инженер", "laboratory_assistant": "Лаборант",
        "student_curator": "Куратор-студент", "student": "Студент",
    }
    await db_session.commit()
    before = {role.code: role.id for role in await roles.list()}
    await roles.ensure_seed()
    for code, name in expected.items():
        role = await roles.get_by_code(code)
        assert role.id == before[code]
        assert role.name == name
        assert role.level == ROLE_DISPLAY_ORDER[code]
        assert PERM_SYSTEM_ADMIN not in closure(set(role.permission_codes))


@pytest.mark.asyncio
async def test_deny_overrides_role_and_implications_without_resurrection(db_session):
    profile = await student(db_session)
    result = await set_profile_permissions(
        profile.id, ProfilePermissionsUpdate(permissions=[], denied_permissions=['profiles.avatar.update.self']),
        session=db_session, identity=identity(), context=build_context([PERM_SYSTEM_ADMIN], None, profile_id=999),
    )
    assert 'profiles.avatar.update.self' in result['inherited_permissions']
    assert 'profiles.avatar.update.self' not in result['effective_permissions']
    assert PERM_ACCOUNT_MANAGE_SELF not in result['effective_permissions']
    assert 'profiles.contacts.update.self' in result['effective_permissions']
    assert closure(set(result['effective_permissions'])) == set(result['effective_permissions'])
    db_session.expunge_all()
    context = await load_context(db_session, profile.id)
    assert 'profiles.avatar.update.self' not in context.permissions
    assert PERM_ACCOUNT_MANAGE_SELF not in context.permissions
    restored = await set_profile_permissions(
        profile.id, ProfilePermissionsUpdate(permissions=[], denied_permissions=[]),
        session=db_session, identity=identity(), context=build_context([PERM_SYSTEM_ADMIN], None, profile_id=999),
    )
    assert PERM_ACCOUNT_MANAGE_SELF in restored['effective_permissions']


@pytest.mark.asyncio
async def test_deny_beats_explicit_grant_of_including_permission(db_session):
    profile = await student(db_session)
    result = await set_profile_permissions(
        profile.id, ProfilePermissionsUpdate(permissions=[PERM_PROFILES_UPDATE_GLOBAL], denied_permissions=[PERM_PROFILES_VIEW_GLOBAL]),
        session=db_session, identity=identity(), context=build_context([PERM_SYSTEM_ADMIN], None, profile_id=999),
    )
    assert PERM_PROFILES_UPDATE_GLOBAL not in result['effective_permissions']
    assert PERM_PROFILES_VIEW_GLOBAL not in result['effective_permissions']
    assert PERM_ACCOUNT_MANAGE_SELF in result['effective_permissions']


@pytest.mark.asyncio
@pytest.mark.parametrize('denied', [[PERM_SYSTEM_ADMIN], ['missing'], [PERM_ADMISSION_VIEW]])
async def test_invalid_denies_and_conflicting_states_are_rejected(db_session, denied):
    profile = await student(db_session)
    with pytest.raises(HTTPException) as exc:
        await set_profile_permissions(
            profile.id, ProfilePermissionsUpdate(permissions=[PERM_ADMISSION_VIEW], denied_permissions=denied),
            session=db_session, identity=identity(), context=build_context([PERM_SYSTEM_ADMIN], None, profile_id=999),
        )
    assert exc.value.status_code == 400
    assert profile.direct_permissions == []
    assert profile.denied_permissions == []


@pytest.mark.asyncio
async def test_deny_cannot_remove_last_active_system_administrator(db_session):
    profile = await student(db_session)
    roles = RoleRepository(db_session)
    await ProfileRepository(db_session).set_roles(profile, [(await roles.get_by_code('admin')).id])
    await AccountRepository(db_session).create(profile_id=profile.id, username='only-admin', password_hash='unused')
    await db_session.commit()
    context = build_context([PERM_SYSTEM_ADMIN], None, profile_id=profile.id)
    with pytest.raises(HTTPException) as exc:
        await set_profile_permissions(profile.id, ProfilePermissionsUpdate(permissions=[], denied_permissions=[PERM_ADMISSION_VIEW]),
                                      session=db_session, identity=identity(), context=context)
    assert exc.value.status_code == 400
    assert profile.denied_permissions == []


@pytest.mark.asyncio
async def test_missing_denies_field_keeps_existing_denials(db_session):
    profile = await student(db_session)
    profile.denied_permissions = ['profiles.avatar.update.self']
    await db_session.commit()
    result = await set_profile_permissions(profile.id, ProfilePermissionsUpdate(permissions=[PERM_ADMISSION_VIEW]),
                                          session=db_session, identity=identity(),
                                          context=build_context([PERM_SYSTEM_ADMIN], None, profile_id=999))
    assert result['denied_permissions'] == ['profiles.avatar.update.self']


@pytest.mark.parametrize('denied', [p.code for p in PERMISSION_DEFINITIONS if not p.internal])
def test_denied_permissions_cannot_reappear_through_any_implication(denied):
    effective = resolve_permissions({PERM_SYSTEM_ADMIN}, {denied})
    assert denied not in effective
    assert PERM_SYSTEM_ADMIN not in effective
    assert closure(effective) == effective


@pytest.mark.asyncio
async def test_admin_with_denial_no_longer_counts_as_full_administrator(db_session):
    profile = await student(db_session)
    roles = RoleRepository(db_session)
    admin = await roles.get_by_code('admin')
    profiles = ProfileRepository(db_session)
    await profiles.set_roles(profile, [admin.id])
    await AccountRepository(db_session).create(profile_id=profile.id, username='limited-admin', password_hash='unused')
    other = await profiles.create(full_name='Полный администратор')
    await profiles.set_roles(other, [admin.id])
    await AccountRepository(db_session).create(profile_id=other.id, username='full-admin', password_hash='unused')
    await db_session.commit()
    result = await set_profile_permissions(profile.id, ProfilePermissionsUpdate(permissions=[], denied_permissions=[PERM_ADMISSION_VIEW]),
                                          session=db_session, identity=identity(),
                                          context=build_context([PERM_SYSTEM_ADMIN], None, profile_id=999))
    assert PERM_SYSTEM_ADMIN not in result['effective_permissions']
    assert PERM_ADMISSION_VIEW not in result['effective_permissions']
    assert await roles.active_admin_profile_ids() == {other.id}
