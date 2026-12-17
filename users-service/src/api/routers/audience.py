from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_current_identity, get_db_session
from src.repositories.profile_repository import ProfileRepository
from src.services.audience_service import ActorScope, AudienceService, build_actor_scope
from src.services.auth_service import VerifiedIdentity

router = APIRouter(prefix="/audience", tags=["audience"])


class AudienceLookupIn(BaseModel):
    queries: list[str] = Field(default_factory=list)
    profile_ids: list[int] = Field(default_factory=list)


async def _audience_context(
    session: AsyncSession, identity: VerifiedIdentity
) -> tuple[AudienceService, ActorScope]:
    profiles = ProfileRepository(session)
    actor = await profiles.get_by_id(identity.user_id)
    if actor is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Профиль отправителя не найден",
        )
    scope = build_actor_scope(actor, set(actor.permission_codes))
    if scope.is_empty:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Создание рассылок вам недоступно",
        )
    return AudienceService(session), scope


@router.post("/lookup")
async def lookup_audience(
    body: AudienceLookupIn,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
) -> dict:
    service, scope = await _audience_context(session, identity)
    return await service.lookup(
        body.queries,
        scope,
        profile_ids=body.profile_ids,
    )


@router.get("/options")
async def audience_options(
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
) -> dict:
    """Справочники для конструктора аудитории — только в зоне доступа автора.

    Отдельно от `/study-groups` и `/subdivisions`: те открыты правом видеть
    структуру, которое шире права рассылать по ней. Куратору с
    `structure.groups.view.global` там видны все группы института, и в
    конструкторе он выбирал любую — а рассылка потом уходила в никуда.
    """
    service, scope = await _audience_context(session, identity)
    return await service.options(scope)


@router.post("/import")
async def import_audience(
    file: UploadFile,
    session: AsyncSession = Depends(get_db_session),
    identity: VerifiedIdentity = Depends(get_current_identity),
) -> dict:
    service, scope = await _audience_context(session, identity)
    try:
        # Читаем только лимит плюс один байт, чтобы большой upload не занимал
        # память процесса целиком до проверки размера в сервисе.
        content = await file.read(10 * 1024 * 1024 + 1)
        return await service.import_spreadsheet(
            content, file.filename or "audience.xlsx", scope
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
