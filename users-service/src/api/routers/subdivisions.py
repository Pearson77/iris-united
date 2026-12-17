from __future__ import annotations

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
from src.api.serialization import avatar_url
from src.app_logger import get_app_logger
from src.db.models import (
    STUDENT_ROLE,
    SUBDIVISION_TYPES,
    SUBDIVISION_TYPE_DEPARTMENT,
    Profile,
    ProfileSubdivision,
    Subdivision,
)
from src.repositories.profile_repository import ProfileRepository
from src.repositories.structure_repository import (
    DirectionRepository,
    StudyGroupRepository,
    SubdivisionRepository,
)
from src.services.auth_service import VerifiedIdentity
from src.services.policy import (
    ACT_MANAGE,
    ACT_VIEW,
    RES_SUBDIVISIONS,
    AuthorizationContext,
    list_filter,
)

router = APIRouter(prefix="/subdivisions", tags=["subdivisions"])


class SubdivisionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    short_name: str = Field(default="", max_length=32)
    type: str = Field(default=SUBDIVISION_TYPE_DEPARTMENT, max_length=32)
    slug: str | None = Field(default=None, max_length=255)
    # Руководитель — id профиля сотрудника; назначает только администратор сайта.
    head_profile_id: int | None = None
    # Вышестоящее подразделение; null — верх иерархии.
    parent_id: int | None = None


class SubdivisionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    short_name: str | None = Field(default=None, max_length=32)
    type: str | None = Field(default=None, max_length=32)
    slug: str | None = Field(default=None, max_length=255)
    # Руководитель: id профиля сотрудника, либо null — снять назначение.
    # Отсутствие поля в payload оставляет текущее значение (см. model_fields_set).
    head_profile_id: int | None = None
    # Вышестоящее подразделение; null — поднять на верх иерархии, отсутствие
    # поля — оставить как есть.
    parent_id: int | None = None


def _serialize(
    subdivision: Subdivision,
    head: Profile | None = None,
    staff_count: int = 0,
) -> dict:
    return {
        "id": subdivision.id,
        "name": subdivision.name,
        "short_name": subdivision.short_name,
        "mailing_email": subdivision.mailing_email,
        "slug": subdivision.slug,
        "type": subdivision.type,
        "parent_id": subdivision.parent_id,
        "head_profile_id": subdivision.head_profile_id,
        "head": {"id": head.id, "full_name": head.full_name, "avatar_url": avatar_url(head)} if head else None,
        "staff_count": staff_count,
    }


async def _heads_by_id(
    session: AsyncSession, subdivisions: list[Subdivision]
) -> dict[int, Profile]:
    ids = sorted({s.head_profile_id for s in subdivisions if s.head_profile_id})
    return {p.id: p for p in await ProfileRepository(session).get_by_ids(ids)}


async def _serialize_one(session: AsyncSession, subdivision: Subdivision) -> dict:
    heads = await _heads_by_id(session, [subdivision])
    counts = await ProfileRepository(session).staff_counts_by_subdivision()
    return _serialize(
        subdivision,
        heads.get(subdivision.head_profile_id),
        counts.get(subdivision.id, 0),
    )


async def _resolve_parent(
    session: AsyncSession,
    context: AuthorizationContext,
    subdivision_id: int | None,
    parent_id: int | None,
) -> int | None:
    """Проверяет подчинение и возвращает id вышестоящего подразделения.

    Иерархию строит глобальный распорядитель структуры: заведующий, которому
    доверена своя кафедра, не может переподчинить её чужой ветке. Цикл
    (подразделение над самим собой через цепочку) запрещён.
    """
    if not context.is_global(RES_SUBDIVISIONS, ACT_MANAGE):
        raise HTTPException(
            status_code=403,
            detail="Подчинённость подразделений меняет только глобальный менеджер структуры",
        )
    if parent_id is None:
        return None
    if parent_id == subdivision_id:
        raise HTTPException(
            status_code=400, detail="Подразделение не может подчиняться самому себе"
        )
    parents = {
        s.id: s.parent_id for s in await SubdivisionRepository(session).list()
    }
    if parent_id not in parents:
        raise HTTPException(
            status_code=400, detail="Вышестоящее подразделение не найдено"
        )
    seen: set[int] = set()
    current: int | None = parent_id
    while current is not None and current not in seen:
        if current == subdivision_id:
            raise HTTPException(
                status_code=400,
                detail="Нельзя подчинить подразделение его же подчинённому",
            )
        seen.add(current)
        current = parents.get(current)
    return parent_id


async def _resolve_head(
    session: AsyncSession,
    context: AuthorizationContext,
    profile_id: int | None,
    subdivision_id: int | None,
) -> int | None:
    """Проверяет назначение руководителя и возвращает id его профиля.

    Руководителя назначает администратор сайта: право управлять структурой
    (у директора, у заведующего в своей кафедре) на это не распространяется.
    Выбирают его из сотрудников самого подразделения — поэтому у нового
    подразделения, где ещё никого нет, руководителя быть не может.
    """
    if not context.is_system_admin:
        raise HTTPException(
            status_code=403,
            detail="Руководителя подразделения назначает администратор сайта",
        )
    if profile_id is None:
        return None
    found = await ProfileRepository(session).get_by_ids([profile_id])
    if not found:
        raise HTTPException(
            status_code=400, detail="Указан несуществующий профиль руководителя"
        )
    codes = found[0].role_codes
    is_staff = any(code != STUDENT_ROLE for code in codes)
    if not is_staff and (found[0].study_group_id is not None or STUDENT_ROLE in codes):
        raise HTTPException(
            status_code=400,
            detail="Руководителем подразделения можно назначить только сотрудника",
        )
    if subdivision_id is None or subdivision_id not in found[0].subdivision_ids:
        raise HTTPException(
            status_code=400,
            detail="Руководителем можно назначить только сотрудника этого подразделения",
        )
    return profile_id


def _validate_type(value: str) -> None:
    if value not in SUBDIVISION_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Тип подразделения должен быть одним из: {', '.join(SUBDIVISION_TYPES)}",
        )


@router.get("")
async def list_subdivisions(
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    scope = list_filter(context, RES_SUBDIVISIONS, ACT_VIEW)
    if scope is None:
        return {"items": []}
    items = await SubdivisionRepository(session).list()
    if not scope.everything:
        items = [s for s in items if s.id in scope.subdivision_ids]
    heads = await _heads_by_id(session, items)
    counts = await ProfileRepository(session).staff_counts_by_subdivision()
    return {
        "items": [
            _serialize(s, heads.get(s.head_profile_id), counts.get(s.id, 0))
            for s in items
        ]
    }


@router.get("/{subdivision_id}/deletion-preview")
async def preview_subdivision_deletion(
    subdivision_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    """Возвращает каскадные последствия удаления подразделения.

    Доступ тот же, что и у самого удаления: отчёт нужен только ради него.
    """
    if not context.is_system_admin:
        raise HTTPException(
            status_code=403,
            detail="Удаление подразделений доступно только администратору",
        )
    subdivision = await SubdivisionRepository(session).get_by_id(subdivision_id)
    if subdivision is None:
        raise HTTPException(status_code=404, detail="Подразделение не найдено")
    directions = await DirectionRepository(session).list(subdivision_id=subdivision_id)
    groups_repo = StudyGroupRepository(session)
    groups = []
    for direction in directions:
        groups.extend(await groups_repo.list(direction_id=direction.id))
    members = await session.execute(
        select(func.count())
        .select_from(ProfileSubdivision)
        .where(ProfileSubdivision.subdivision_id == subdivision_id)
    )
    children = await SubdivisionRepository(session).list_children(subdivision_id)
    return {
        "subdivision": _serialize(subdivision),
        "directions": [{"id": d.id, "name": d.name} for d in directions],
        "study_groups": [{"id": g.id, "title": g.title} for g in groups],
        "children": [{"id": c.id, "name": c.name} for c in children],
        "member_count": int(members.scalar_one()),
        "warning": (
            "Удаление подразделения удалит его направления, учебные группы и связи "
            "сотрудников; подчинённые подразделения поднимутся на верх иерархии"
        ),
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_subdivision(
    body: SubdivisionCreate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(
        require_scope(RES_SUBDIVISIONS, ACT_MANAGE)
    ),
):
    """Создаёт подразделение с глобальной проверкой доступа."""
    if not context.is_global(RES_SUBDIVISIONS, ACT_MANAGE):
        raise HTTPException(
            status_code=403,
            detail="Создание подразделений доступно только глобальному менеджеру",
        )
    _validate_type(body.type)
    if body.head_profile_id is not None:
        # Сначала права, потом состав: не-администратору отвечаем 403, а не 400.
        await _resolve_head(session, context, body.head_profile_id, None)
    parent_id = None
    if body.parent_id is not None:
        parent_id = await _resolve_parent(session, context, None, body.parent_id)
    repo = SubdivisionRepository(session)
    slug = await repo.make_slug(body.slug or body.name)
    subdivision = await repo.create(
        name=body.name, type=body.type, slug=slug, short_name=body.short_name
    )
    subdivision.parent_id = parent_id
    await session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="create",
        entity_type="subdivision",
        entity_id=subdivision.id,
        summary=f"Создано подразделение: {subdivision.name}",
        details_json={
            "type": subdivision.type,
            "slug": subdivision.slug,
            "head_profile_id": subdivision.head_profile_id,
            "parent_id": subdivision.parent_id,
        },
    )
    return await _serialize_one(session, subdivision)


@router.put("/{subdivision_id}")
async def update_subdivision(
    subdivision_id: int,
    body: SubdivisionUpdate,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(
        require_scope(RES_SUBDIVISIONS, ACT_MANAGE)
    ),
):
    repo = SubdivisionRepository(session)
    subdivision = await repo.get_by_id(subdivision_id)
    if subdivision is None:
        raise HTTPException(status_code=404, detail="Подразделение не найдено")
    if not context.allows_subdivision(subdivision_id, RES_SUBDIVISIONS, ACT_MANAGE):
        raise HTTPException(
            status_code=403, detail="Подразделение вне вашей зоны доступа"
        )
    head_changed = "head_profile_id" in body.model_fields_set
    if head_changed:
        subdivision.head_profile_id = await _resolve_head(
            session, context, body.head_profile_id, subdivision.id
        )
    # Повтор текущего значения — не смена: форма шлёт поле целиком, и
    # заведующему, который правит название, не нужно право на иерархию.
    parent_changed = (
        "parent_id" in body.model_fields_set
        and body.parent_id != subdivision.parent_id
    )
    if parent_changed:
        subdivision.parent_id = await _resolve_parent(
            session, context, subdivision.id, body.parent_id
        )
    if body.type is not None:
        _validate_type(body.type)
        subdivision.type = body.type
    if body.name is not None:
        subdivision.name = body.name
    if body.short_name is not None:
        subdivision.short_name = body.short_name
    if body.slug is not None:
        subdivision.slug = await repo.make_slug(
            body.slug, current=subdivision.slug, exclude_id=subdivision.id
        )
    elif body.name is not None:
        subdivision.slug = await repo.make_slug(
            body.name, current=subdivision.slug, exclude_id=subdivision.id
        )
    await session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="update",
        entity_type="subdivision",
        entity_id=subdivision.id,
        summary=f"Изменено подразделение: {subdivision.name}",
        details_json={"slug": subdivision.slug}
        | ({"head_profile_id": subdivision.head_profile_id} if head_changed else {})
        | ({"parent_id": subdivision.parent_id} if parent_changed else {}),
    )
    return await _serialize_one(session, subdivision)


@router.delete("/{subdivision_id}")
async def delete_subdivision(
    subdivision_id: int,
    confirm: bool = False,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    """Удаляет подразделение; каскад по структуре доверен только администратору."""
    if not context.is_system_admin:
        raise HTTPException(
            status_code=403,
            detail="Удаление подразделений доступно только администратору",
        )
    if not confirm:
        raise HTTPException(
            status_code=400,
            detail="Требуется подтверждение: сначала запросите отчёт о каскадных последствиях",
        )
    repo = SubdivisionRepository(session)
    subdivision = await repo.get_by_id(subdivision_id)
    if subdivision is None:
        raise HTTPException(status_code=404, detail="Подразделение не найдено")
    name = subdivision.name
    await repo.delete(subdivision)
    await session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=identity.user_id,
        actor_name=identity.username,
        action="delete",
        entity_type="subdivision",
        entity_id=subdivision_id,
        summary=f"Удалено подразделение: {name}",
        details_json={},
    )
    return {"status": "deleted"}
