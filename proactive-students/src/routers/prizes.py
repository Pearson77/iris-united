"""Каталог призов: витрина для студентов и редактирование для администратора."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api_serialization import prize_payload, semester_payload
from src.authorization import ProactiveContext, require_manage
from src.config import Settings, get_settings
from src.db.models import Prize, PrizeReservation, now_utc
from src.dependencies import (
    get_db_session,
    get_files_client,
    get_readonly_session,
    require_section_access,
)
from src.routers.achievements import stream_file
from src.routers.common import journal
from src.services.files_client import FilesServiceError
from src.services.ledger import active_semester, balance

router = APIRouter(prefix="/prizes", tags=["prizes"])

IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})


class PrizeIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    price: int = Field(ge=1, le=100000)
    stock: int | None = Field(default=None, ge=0, le=100000)
    is_active: bool = True
    sort: int = 0


class PrizePatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    price: int | None = Field(default=None, ge=1, le=100000)
    # Явный null — «без ограничения»; поле не передано — не трогать.
    stock: int | None = Field(default=None, ge=0, le=100000)
    is_active: bool | None = None
    sort: int | None = None


async def _get_prize(session: AsyncSession, prize_id: int) -> Prize:
    prize = await session.get(Prize, prize_id)
    if prize is None:
        raise HTTPException(status_code=404, detail="Приз не найден")
    return prize


@router.get("")
async def list_prizes(
    include_inactive: bool = Query(default=False),
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
):
    """Каталог с ценами; студенту — заодно сколько баллов он может потратить."""
    query = select(Prize).order_by(Prize.sort, Prize.price, Prize.title)
    if not (include_inactive and context.can_manage):
        query = query.where(Prize.is_active.is_(True))
    prizes = (await session.scalars(query)).all()
    semester = await active_semester(session)
    available = None
    if context.can_participate and context.actor_id is not None and semester is not None:
        available = (await balance(session, semester.id, int(context.actor_id))).available
    return {
        "items": [prize_payload(item) for item in prizes],
        "semester": semester_payload(semester),
        "available": available,
        "exchange_open": semester is not None,
    }


@router.get("/{prize_id}/image")
async def prize_image(
    prize_id: int,
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
    files_client=Depends(get_files_client),
):
    prize = await _get_prize(session, prize_id)
    if prize.image_file_id is None:
        raise HTTPException(status_code=404, detail="У приза нет фото")
    return await stream_file(
        files_client,
        prize.image_file_id,
        prize.image_content_type,
        f"prize-{prize.id}",
        download=False,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_prize(
    body: PrizeIn,
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    require_manage(context)
    prize = Prize(
        title=body.title.strip(),
        description=body.description.strip(),
        price=body.price,
        stock=body.stock,
        is_active=body.is_active,
        sort=body.sort,
    )
    session.add(prize)
    await session.commit()
    journal(
        context,
        action="proactive.prize.create",
        entity_type="prize",
        entity_id=prize.id,
        summary=f"В каталог добавлен приз «{prize.title}» за {prize.price} б.",
    )
    return prize_payload(prize)


@router.patch("/{prize_id}")
async def update_prize(
    prize_id: int,
    body: PrizePatch,
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    require_manage(context)
    prize = await _get_prize(session, prize_id)
    changes = body.model_dump(exclude_unset=True)
    for key in ("title", "description", "price", "is_active", "sort"):
        if changes.get(key) is not None:
            value = changes[key]
            setattr(prize, key, value.strip() if isinstance(value, str) else value)
    if "stock" in changes:
        prize.stock = changes["stock"]
    prize.updated_at = now_utc()
    await session.commit()
    journal(
        context,
        action="proactive.prize.update",
        entity_type="prize",
        entity_id=prize.id,
        summary=f"Изменён приз «{prize.title}»",
        details=changes,
    )
    return prize_payload(prize)


@router.post("/{prize_id}/image")
async def upload_prize_image(
    prize_id: int,
    file: UploadFile,
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
    files_client=Depends(get_files_client),
    settings: Settings = Depends(get_settings),
):
    require_manage(context)
    prize = await _get_prize(session, prize_id)
    content_type = (file.content_type or "").split(";")[0].strip().lower()
    if content_type not in IMAGE_TYPES:
        raise HTTPException(status_code=422, detail="Фото — JPEG, PNG или WebP")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="Файл пустой")
    if len(data) > settings.max_attachment_bytes:
        raise HTTPException(status_code=413, detail="Фото слишком большое")
    if files_client is None:
        raise HTTPException(status_code=503, detail="Хранилище файлов недоступно")
    try:
        stored = await files_client.upload(
            folder="prizes",
            filename=file.filename or f"prize-{prize.id}",
            content=data,
            content_type=content_type,
            owner_profile_id=context.actor_id,
        )
    except FilesServiceError as exc:
        raise HTTPException(status_code=502, detail=f"Не удалось сохранить фото: {exc}")
    previous = prize.image_file_id
    prize.image_file_id = int(stored["id"])
    prize.image_content_type = content_type
    prize.updated_at = now_utc()
    await session.commit()
    if previous is not None:
        await files_client.delete(previous)
    return prize_payload(prize)


@router.delete("/{prize_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_prize(
    prize_id: int,
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
    files_client=Depends(get_files_client),
):
    """Удаляет приз, на который ещё никто не менял баллы. Иначе — только скрыть."""
    require_manage(context)
    prize = await _get_prize(session, prize_id)
    used = await session.scalar(
        select(func.count()).where(PrizeReservation.prize_id == prize.id)
    )
    if used:
        raise HTTPException(
            status_code=409,
            detail="На этот приз уже подавали заявки — скройте его из каталога вместо удаления",
        )
    image = prize.image_file_id
    title = prize.title
    await session.delete(prize)
    await session.commit()
    if image is not None and files_client is not None:
        await files_client.delete(image)
    journal(
        context,
        action="proactive.prize.delete",
        entity_type="prize",
        entity_id=prize_id,
        summary=f"Из каталога удалён приз «{title}»",
    )
