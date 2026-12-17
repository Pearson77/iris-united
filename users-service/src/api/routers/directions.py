from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import (
    get_authorization_context,
    get_current_identity,
    get_db_session,
    require_scope,
)
from src.app_logger import get_app_logger
from src.db.models import Direction, DirectionProfile, StudyGroup
from src.repositories.structure_repository import (
    DirectionRepository,
    SubdivisionRepository,
)
from src.services.auth_service import VerifiedIdentity
from src.services.policy import (
    ACT_MANAGE,
    ACT_VIEW,
    RES_DIRECTIONS,
    AuthorizationContext,
    list_filter,
)
from src.services.profile_export import build_directions_export, build_direction_summary_export

router = APIRouter(prefix="/directions", tags=["directions"])


class DirectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    code: str = Field(default="", max_length=16)
    group_prefix: str = Field(default="", max_length=4)
    subdivision_id: int
    slug: str | None = Field(default=None, max_length=255)
    profile_id: int | None = None


class DirectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    code: str | None = Field(default=None, max_length=16)
    group_prefix: str | None = Field(default=None, max_length=4)
    subdivision_id: int | None = None
    slug: str | None = Field(default=None, max_length=255)
    profile_id: int | None = None


class DirectionsExportRequest(BaseModel):
    # Id строк в порядке таблицы: фильтры и сортировка перечня — во фронтенде.
    ids: list[int] = Field(max_length=5000)
    kind: Literal["profiles", "directions"] = "profiles"


def _serialize(direction: Direction) -> dict:
    profile = direction.catalog_profile
    return {
        "id": direction.id,
        "name": profile.direction.name if profile else direction.name,
        "profile_name": direction.name,
        "profile_id": direction.catalog_profile_id,
        "code": direction.code,
        "group_prefix": direction.group_prefix,
        "slug": direction.slug,
        "subdivision_id": direction.subdivision_id,
        "subdivision_name": direction.subdivision.name
        if direction.subdivision
        else None,
    }


async def _official_profile(session: AsyncSession, profile_id: int | None) -> DirectionProfile | None:
    if profile_id is None:
        return None
    profile = (await session.execute(select(DirectionProfile).where(DirectionProfile.id == profile_id))).scalar_one_or_none()
    if profile is None:
        raise HTTPException(status_code=400, detail="Профиль не найден в официальном каталоге")
    return profile


async def _require_subdivision(session: AsyncSession, subdivision_id: int) -> None:
    if await SubdivisionRepository(session).get_by_id(subdivision_id) is None:
        raise HTTPException(
            status_code=400, detail="Указано несуществующее подразделение"
        )


@router.get("")
async def list_directions(
    subdivision_id: int | None = None,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    scope = list_filter(context, RES_DIRECTIONS, ACT_VIEW)
    if scope is None:
        return {"items": []}
    items = await DirectionRepository(session).list()
    memberships = {d.id: {d.subdivision_id} for d in items}
    for direction_id, department_id in await session.execute(select(StudyGroup.direction_id, StudyGroup.subdivision_id).where(StudyGroup.subdivision_id.is_not(None))):
        memberships.setdefault(direction_id, set()).add(department_id)
    if subdivision_id is not None:
        items = [d for d in items if subdivision_id in memberships[d.id]]
    if not scope.everything:
        items = [d for d in items if memberships[d.id] & scope.subdivision_ids]
    return {"items": [{**_serialize(d), "subdivision_ids": sorted(memberships[d.id])} for d in items]}


@router.post("/export")
async def export_directions(
    body: DirectionsExportRequest,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    """Перечень направлений одним XLSX в порядке переданных id.

    Права — те же, что у списка: направления вне области доступа и
    несуществующие id отбрасываются без ошибки.
    """
    scope = list_filter(context, RES_DIRECTIONS, ACT_VIEW)
    ids = list(dict.fromkeys(body.ids))
    repo = DirectionRepository(session)
    found: dict[int, Direction] = {}
    if scope is not None:
        found = {
            d.id: d
            for d in await repo.get_by_ids(ids)
            if scope.everything or d.subdivision_id in scope.subdivision_ids
        }
    directions = [found[direction_id] for direction_id in ids if direction_id in found]
    payload = (build_direction_summary_export(directions) if body.kind == "directions"
               else build_directions_export(directions, await repo.group_counts(list(found))))
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="report_export",
        entity_type="direction",
        entity_id=None,
        summary="Выгружен перечень направлений подготовки",
        details_json={"directions_count": len(directions), "kind": body.kind},
    )
    return payload


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_direction(
    body: DirectionCreate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_DIRECTIONS, ACT_MANAGE)),
):
    await _require_subdivision(session, body.subdivision_id)
    if not context.allows_subdivision(body.subdivision_id, RES_DIRECTIONS, ACT_MANAGE):
        raise HTTPException(
            status_code=403, detail="Подразделение вне вашей зоны доступа"
        )
    repo = DirectionRepository(session)
    profile = await _official_profile(session, body.profile_id)
    name = profile.name if profile else body.name
    code = profile.direction_code if profile else body.code.strip()
    slug = await repo.make_slug(body.slug or name)
    direction = await repo.create(
        name=name,
        code=code,
        catalog_profile_id=profile.id if profile else None,
        group_prefix=body.group_prefix.strip(),
        slug=slug,
        subdivision_id=body.subdivision_id,
    )
    await session.refresh(direction, attribute_names=["subdivision", "catalog_profile"])
    await session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="create",
        entity_type="direction",
        entity_id=direction.id,
        summary=f"Создано направление: {direction.name}",
        details_json={
            "group_prefix": direction.group_prefix,
            "subdivision_id": direction.subdivision_id,
        },
    )
    return _serialize(direction)


@router.put("/{direction_id}")
async def update_direction(
    direction_id: int,
    body: DirectionUpdate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(require_scope(RES_DIRECTIONS, ACT_MANAGE)),
):
    repo = DirectionRepository(session)
    direction = await repo.get_by_id(direction_id)
    if direction is None:
        raise HTTPException(status_code=404, detail="Направление подготовки не найдено")
    if not context.allows_subdivision(
        direction.subdivision_id, RES_DIRECTIONS, ACT_MANAGE
    ):
        raise HTTPException(
            status_code=403, detail="Направление вне вашей зоны доступа"
        )
    if body.subdivision_id is not None:
        await _require_subdivision(session, body.subdivision_id)
        if not context.allows_subdivision(
            body.subdivision_id, RES_DIRECTIONS, ACT_MANAGE
        ):
            raise HTTPException(
                status_code=403, detail="Новое подразделение вне вашей зоны доступа"
            )
        direction.subdivision_id = body.subdivision_id
    if body.code is not None:
        direction.code = body.code.strip()
    if body.group_prefix is not None:
        direction.group_prefix = body.group_prefix.strip()
    if body.name is not None:
        direction.name = body.name
    if body.profile_id is not None:
        profile = await _official_profile(session, body.profile_id)
        if direction.catalog_profile_id != profile.id:
            group_count = (await session.execute(
                select(func.count()).select_from(StudyGroup).where(StudyGroup.direction_id == direction.id)
            )).scalar_one()
            if group_count:
                raise HTTPException(status_code=409, detail="Сначала перенесите учебные группы на другой профиль")
        direction.catalog_profile_id = profile.id
        direction.name = profile.name
        direction.code = profile.direction_code
    if body.slug is not None:
        direction.slug = await repo.make_slug(
            body.slug, current=direction.slug, exclude_id=direction.id
        )
    elif body.name is not None:
        direction.slug = await repo.make_slug(
            body.name, current=direction.slug, exclude_id=direction.id
        )
    await session.flush()
    await session.refresh(direction, attribute_names=["subdivision", "catalog_profile"])
    await session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="update",
        entity_type="direction",
        entity_id=direction.id,
        summary=f"Изменено направление: {direction.name}",
        details_json={"slug": direction.slug},
    )
    return _serialize(direction)


@router.delete("/{direction_id}")
async def delete_direction(
    direction_id: int,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    """Удаляет направление; каскад по учебным группам доверен только администратору."""
    if not context.is_system_admin:
        raise HTTPException(
            status_code=403,
            detail="Удаление направлений доступно только администратору",
        )
    repo = DirectionRepository(session)
    direction = await repo.get_by_id(direction_id)
    if direction is None:
        raise HTTPException(status_code=404, detail="Направление подготовки не найдено")
    name = direction.name
    await repo.delete(direction)
    await session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="delete",
        entity_type="direction",
        entity_id=direction_id,
        summary=f"Удалено направление: {name}",
        details_json={},
    )
    return {"status": "deleted"}
