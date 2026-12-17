from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import (
    get_authorization_context,
    get_db_session,
    require_role_permissions_update,
    require_roles_view,
)
from src.app_logger import get_app_logger
from src.db.models import Role
from src.permissions.catalog import PERM_SYSTEM_ADMIN, closure, implied_by
from src.repositories.role_repository import RoleRepository
from src.services.auth_service import VerifiedIdentity
from src.services.policy import ACT_ASSIGN, RES_ROLES, AuthorizationContext

# Системные роли защищены, а пользовательские можно создавать и настраивать.
router = APIRouter(prefix="/roles", tags=["roles"])


class RolePermissionsUpdate(BaseModel):
    """Описывает права роли через стабильные коды каталога."""

    permissions: list[str] = Field(default_factory=list)


class RoleCreate(BaseModel):
    code: str = Field(min_length=3, max_length=64, pattern=r"^[a-z][a-z0-9_.-]*$")
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=255)
    permissions: list[str] = Field(default_factory=list)


def _serialize(role: Role) -> dict:
    """Сериализует роль вместе с прямыми и наследуемыми правами."""
    granted = set(role.permission_codes)
    effective = closure(granted)
    return {
        "id": role.id,
        "code": role.code,
        "name": role.name,
        "description": role.description,
        "display_order": role.level,
        "is_system": role.is_system,
        "is_protected": PERM_SYSTEM_ADMIN in granted,
        "permissions": sorted(granted),
        "effective_permissions": sorted(effective),
        "implied_permissions": implied_by(granted),
    }


@router.get("")
async def list_roles(
    session: AsyncSession = Depends(get_db_session),
    _: VerifiedIdentity = Depends(require_roles_view),
):
    """Возвращает полный каталог ролей и их права."""
    roles = await RoleRepository(session).list()
    return {"items": [_serialize(r) for r in roles]}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_role(
    body: RoleCreate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(require_role_permissions_update),
):
    """Создаёт пользовательскую роль с начальным набором прав."""
    repo = RoleRepository(session)
    code = body.code.strip()
    name = body.name.strip()
    if await repo.get_by_code(code) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Роль с таким кодом уже существует",
        )
    role = await repo.create(
        code=code,
        name=name,
        description=body.description.strip(),
        level=0,
        is_system=False,
    )
    try:
        permissions = await repo.set_role_permission_codes(role, body.permissions)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await session.commit()
    role = await repo.get_by_id(role.id)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="create",
        entity_type="role",
        entity_id=role.id,
        summary=f"Создана роль: {role.code}",
        details_json={"role": role.code, "permissions": permissions},
    )
    return _serialize(role)


@router.get("/assignable")
async def list_assignable_roles(
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    """Возвращает роли, доступные пользователю для назначения."""
    if context.scope_for(RES_ROLES, ACT_ASSIGN) is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Недостаточно прав"
        )
    roles = await RoleRepository(session).list()
    # Тот же предел, что и на записи (`_check_assignable_roles`): руководителю
    # кафедры доступны только роли ниже его собственной. Список и проверка должны
    # совпадать, иначе пикер предлагает роль, которую сохранение отклонит с 403.
    limited = not context.is_system_admin and not context.is_global(
        RES_ROLES, ACT_ASSIGN
    )
    assignable = [
        r
        for r in roles
        if (context.is_system_admin or not r.grants_system_admin)
        and (not limited or r.level < context.role_level)
    ]
    return {
        "items": [
            {
                "id": r.id,
                "code": r.code,
                "name": r.name,
                "description": r.description,
                "display_order": r.level,
                "grants_system_admin": r.grants_system_admin,
            }
            for r in assignable
        ]
    }


@router.put("/{role_id}/permissions")
async def set_role_permissions(
    role_id: int,
    body: RolePermissionsUpdate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(require_role_permissions_update),
):
    repo = RoleRepository(session)
    role = await repo.get_by_id(role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="Роль не найдена")
    if role.grants_system_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Системная роль администратора неизменяема",
        )
    before = sorted(role.permission_codes)
    try:
        after = await repo.set_role_permission_codes(role, body.permissions)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await session.commit()
    role = await repo.get_by_id(role_id)
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="update",
        entity_type="role",
        entity_id=role.id,
        summary=f"Изменены права роли: {role.code}",
        details_json={
            "role": role.code,
            "before": before,
            "after": after,
            "added": sorted(set(after) - set(before)),
            "removed": sorted(set(before) - set(after)),
        },
    )
    return _serialize(role)
