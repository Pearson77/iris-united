
import pytest


from fastapi import HTTPException

from src.api.routers.roles import (
    RoleCreate,
    RolePermissionsUpdate,
    create_role,
    list_assignable_roles,
    list_roles,
    set_role_permissions,
)
from src.db.models import ACADEMIC_OFFICE_HEAD_ROLE, ACADEMIC_OFFICE_ROLE, ADMIN_ROLE, CURATOR_ROLE, DIRECTOR_ROLE, EMPLOYEE_ROLE
from src.permissions.catalog import (
    PERM_ADMISSION_VIEW,
    PERM_PROFILES_VIEW_UNIT,
    PERM_ROLE_PERMISSIONS_UPDATE_GLOBAL,
    PERM_ROLES_ASSIGN_GLOBAL,
    PERM_ROLES_VIEW_GLOBAL,
    PERM_SYSTEM_ADMIN,
)
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import LastAdminError, RoleRepository
from src.services.auth_service import VerifiedIdentity
from src.services.policy import build_context


def _identity(uid: int = 1) -> VerifiedIdentity:
    return VerifiedIdentity(
        user_id=uid,
        username="admin",
        roles=["admin"],
        highest_role="admin",
        permissions=[PERM_SYSTEM_ADMIN],
    )


async def _seed(session) -> RoleRepository:
    repo = RoleRepository(session)
    await repo.ensure_seed()
    await session.commit()
    return repo


@pytest.mark.asyncio
async def test_role_list_reports_effective_and_implied_permissions(db_session):
    await _seed(db_session)
    payload = await list_roles(session=db_session, _=_identity())
    by_code = {item["code"]: item for item in payload["items"]}
    employee = by_code[EMPLOYEE_ROLE]

    assert "accounts.manage.self" in employee["permissions"]
    assert "profiles.avatar.update.self" in employee["effective_permissions"]
    assert employee["implied_permissions"]["profiles.avatar.update.self"] == [
        "accounts.manage.self"
    ]


@pytest.mark.asyncio
async def test_academic_office_head_is_seeded_above_academic_office(db_session):
    repo = await _seed(db_session)
    head = await repo.get_by_code(ACADEMIC_OFFICE_HEAD_ROLE)
    employee = await repo.get_by_code(ACADEMIC_OFFICE_ROLE)
    assert head.name == "Начальник УО"
    assert head.level > employee.level
    assert set(head.permission_codes) == set(employee.permission_codes)
    await repo.ensure_seed()
    assert (await repo.get_by_code(ACADEMIC_OFFICE_HEAD_ROLE)).id == head.id


@pytest.mark.asyncio
async def test_setting_role_permissions_replaces_the_grant_set(db_session):
    repo = await _seed(db_session)
    role = await repo.get_by_code(EMPLOYEE_ROLE)
    result = await set_role_permissions(
        role.id,
        RolePermissionsUpdate(
            permissions=[PERM_PROFILES_VIEW_UNIT, PERM_ADMISSION_VIEW]
        ),
        session=db_session,
        identity=_identity(),
    )
    assert set(result["permissions"]) == {PERM_PROFILES_VIEW_UNIT, PERM_ADMISSION_VIEW}


@pytest.mark.asyncio
async def test_unknown_permission_code_is_rejected(db_session):
    repo = await _seed(db_session)
    role = await repo.get_by_code(EMPLOYEE_ROLE)
    with pytest.raises(HTTPException) as exc:
        await set_role_permissions(
            role.id,
            RolePermissionsUpdate(permissions=["nope.does.not.exist"]),
            session=db_session,
            identity=_identity(),
        )
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_admin_role_cannot_be_edited(db_session):
    repo = await _seed(db_session)
    admin = await repo.get_by_code(ADMIN_ROLE)
    with pytest.raises(HTTPException) as exc:
        await set_role_permissions(
            admin.id,
            RolePermissionsUpdate(permissions=[PERM_ADMISSION_VIEW]),
            session=db_session,
            identity=_identity(),
        )
    assert exc.value.status_code == 403

    assert PERM_SYSTEM_ADMIN in (await repo.get_by_code(ADMIN_ROLE)).permission_codes


@pytest.mark.asyncio
async def test_system_admin_cannot_be_granted_through_the_editor(db_session):
    repo = await _seed(db_session)
    role = await repo.get_by_code(DIRECTOR_ROLE)
    result = await set_role_permissions(
        role.id,
        RolePermissionsUpdate(permissions=[PERM_ADMISSION_VIEW, PERM_SYSTEM_ADMIN]),
        session=db_session,
        identity=_identity(),
    )
    assert PERM_SYSTEM_ADMIN not in result["permissions"]
    assert result["permissions"] == [PERM_ADMISSION_VIEW]


@pytest.mark.asyncio
async def test_custom_role_can_be_created(db_session):
    await _seed(db_session)
    result = await create_role(
        RoleCreate(
            code="content_editor",
            name="Редактор контента",
            description="Работает с контентом",
            permissions=[PERM_ADMISSION_VIEW],
        ),
        session=db_session,
        identity=_identity(),
    )
    assert result["code"] == "content_editor"
    assert result["name"] == "Редактор контента"
    assert result["is_system"] is False
    assert result["permissions"] == [PERM_ADMISSION_VIEW]
    assert result["display_order"] == 0


@pytest.mark.asyncio
async def test_duplicate_custom_role_code_is_rejected(db_session):
    await _seed(db_session)
    body = RoleCreate(code="content_editor", name="Редактор", permissions=[])
    await create_role(body, session=db_session, identity=_identity())
    with pytest.raises(HTTPException) as exc:
        await create_role(body, session=db_session, identity=_identity())
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_role_deletion_and_metadata_update_are_not_exposed(db_session):
    import src.api.routers.roles as roles_module

    paths = {
        (route.path, method)
        for route in roles_module.router.routes
        for method in route.methods
    }
    assert ("/roles", "POST") in paths
    assert not any(method == "DELETE" for _path, method in paths)
    assert ("/roles/{role_id}", "PUT") not in paths


@pytest.mark.asyncio
async def test_assignable_roles_hide_the_administrator_role(db_session):
    await _seed(db_session)
    context = build_context([PERM_ROLES_ASSIGN_GLOBAL], None, profile_id=1)
    payload = await list_assignable_roles(session=db_session, context=context)
    codes = {item["code"] for item in payload["items"]}
    assert ADMIN_ROLE not in codes
    assert DIRECTOR_ROLE in codes
    head = next(item for item in payload["items"] if item["code"] == ACADEMIC_OFFICE_HEAD_ROLE)
    assert head["display_order"] == 51

    admin_context = build_context([PERM_SYSTEM_ADMIN], None, profile_id=1)
    admin_payload = await list_assignable_roles(
        session=db_session, context=admin_context
    )
    assert ADMIN_ROLE in {item["code"] for item in admin_payload["items"]}


@pytest.mark.asyncio
async def test_assignable_roles_require_an_assign_grant(db_session):
    await _seed(db_session)
    context = build_context([PERM_ROLES_VIEW_GLOBAL], None, profile_id=1)
    with pytest.raises(HTTPException) as exc:
        await list_assignable_roles(session=db_session, context=context)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_last_active_administrator_is_protected(db_session):
    from src.repositories.account_repository import AccountRepository

    repo = await _seed(db_session)
    profiles = ProfileRepository(db_session)
    accounts = AccountRepository(db_session)
    admin_role = await repo.get_by_code(ADMIN_ROLE)

    admin = await profiles.create(full_name="Единственный админ")
    await profiles.set_roles(admin, [admin_role.id])
    await accounts.create(profile_id=admin.id, username="root", password_hash="x")
    await db_session.commit()

    assert await repo.active_admin_profile_ids() == {admin.id}

    with pytest.raises(LastAdminError):
        await repo.ensure_admin_remains(excluding_profile_id=admin.id)

    await repo.ensure_admin_remains(excluding_profile_id=9999)

    spare = await profiles.create(full_name="Запасной админ")
    await profiles.set_roles(spare, [admin_role.id])
    await accounts.create(profile_id=spare.id, username="root2", password_hash="x")
    await db_session.commit()
    await repo.ensure_admin_remains(excluding_profile_id=admin.id)


@pytest.mark.asyncio
async def test_an_administrator_without_a_login_does_not_count(db_session):
    repo = await _seed(db_session)
    profiles = ProfileRepository(db_session)
    admin_role = await repo.get_by_code(ADMIN_ROLE)
    bot_admin = await profiles.create(full_name="Профиль без логина")
    await profiles.set_roles(bot_admin, [admin_role.id])
    await db_session.commit()
    assert await repo.active_admin_profile_ids() == set()


# --- seeding --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_seed_does_not_re_add_a_removed_grant(db_session):
    repo = await _seed(db_session)
    role = await repo.get_by_code(EMPLOYEE_ROLE)
    await repo.set_role_permission_codes(role, [PERM_ADMISSION_VIEW])
    await db_session.commit()

    await repo.ensure_seed()
    await db_session.commit()
    assert (await repo.get_by_code(EMPLOYEE_ROLE)).permission_codes == [
        PERM_ADMISSION_VIEW
    ]


@pytest.mark.asyncio
async def test_seed_always_restores_the_administrator_wildcard(db_session):
    repo = await _seed(db_session)
    admin = await repo.get_by_code(ADMIN_ROLE)
    await repo.set_role_permissions(admin, [])
    await db_session.commit()

    await repo.ensure_seed()
    await db_session.commit()
    assert PERM_SYSTEM_ADMIN in (await repo.get_by_code(ADMIN_ROLE)).permission_codes


@pytest.mark.asyncio
async def test_role_permission_update_requires_its_own_grant():
    context = build_context(
        [PERM_ROLES_ASSIGN_GLOBAL, PERM_ROLES_VIEW_GLOBAL], None, profile_id=1
    )
    assert not context.has(PERM_ROLE_PERMISSIONS_UPDATE_GLOBAL)


@pytest.mark.asyncio
async def test_seed_renames_the_curator_role_in_an_existing_database(db_session):
    """Переименование роли доезжает до уже развёрнутой базы: миграции для этого нет,
    название встроенной роли принадлежит seed и переписывается при каждом старте."""
    repo = await _seed(db_session)
    role = await repo.get_by_code(CURATOR_ROLE)
    role.name = "Куратор"
    await db_session.commit()

    await repo.ensure_seed()
    await db_session.commit()
    assert (await repo.get_by_code(CURATOR_ROLE)).name == "Куратор-преподаватель"


@pytest.mark.asyncio
async def test_educational_work_role_is_seeded_with_department_review(db_session):
    from src.repositories.role_repository import RoleRepository
    repository = RoleRepository(db_session)
    await repository.ensure_seed()
    role = await repository.get_by_code("educational_work_responsible")
    assert role is not None
    assert "proactive.achievements.review.unit" in role.permission_codes
    assert "proactive.achievements.review.global" not in role.permission_codes
