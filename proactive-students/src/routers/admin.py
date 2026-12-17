"""Настройки раздела: виды достижений, категории активности, начисления,
семестры и тарифы мероприятий."""

from __future__ import annotations

from datetime import date
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.api_serialization import (
    category_payload,
    semester_payload,
    tracked_event_payload,
)
from src.authorization import ProactiveContext, require_manage
from src.db.models import (
    SEMESTER_ACTIVE,
    SEMESTER_CLOSED,
    SETTING_EVENT_DEFAULT_POINTS,
    SETTINGS_DEFAULTS,
    AchievementCategory,
    Semester,
    SemesterResult,
    SettingValue,
    TrackedEvent,
    now_utc,
)
from src.dependencies import get_db_session, get_readonly_session, require_section_access
from src.routers.common import journal
from src.services.awards import apply_event
from src.services.ledger import get_settings_values, live_standings

router = APIRouter(tags=["admin"])


async def manager(
    context: ProactiveContext = Depends(require_section_access),
) -> ProactiveContext:
    require_manage(context)
    return context


# --------------------------------------------------------------------------
# Виды достижений
# --------------------------------------------------------------------------


class CategoryIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    default_points: int = Field(ge=0, le=1000)
    is_active: bool = True
    sort: int = 0


class CategoryPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    default_points: int | None = Field(default=None, ge=0, le=1000)
    is_active: bool | None = None
    sort: int | None = None


@router.get("/categories")
async def list_categories(
    context: ProactiveContext = Depends(manager),
    session: AsyncSession = Depends(get_readonly_session),
):
    rows = (
        await session.scalars(
            select(AchievementCategory).order_by(
                AchievementCategory.sort, AchievementCategory.title
            )
        )
    ).all()
    return {"items": [category_payload(row) for row in rows]}


@router.post("/categories", status_code=status.HTTP_201_CREATED)
async def create_category(
    body: CategoryIn,
    context: ProactiveContext = Depends(manager),
    session: AsyncSession = Depends(get_db_session),
):
    row = AchievementCategory(
        code=f"custom_{uuid.uuid4().hex}",
        title=body.title.strip(),
        description=body.description.strip(),
        default_points=body.default_points,
        is_active=body.is_active,
        sort=body.sort,
    )
    session.add(row)
    await session.commit()
    journal(
        context,
        action="proactive.category.create",
        entity_type="achievement_category",
        entity_id=row.id,
        summary=f"Добавлен вид достижения «{row.title}» ({row.default_points} б.)",
    )
    return category_payload(row)


@router.patch("/categories/{category_id}")
async def update_category(
    category_id: int,
    body: CategoryPatch,
    context: ProactiveContext = Depends(manager),
    session: AsyncSession = Depends(get_db_session),
):
    row = await session.get(AchievementCategory, category_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Вид достижения не найден")
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    for key, value in changes.items():
        setattr(row, key, value.strip() if isinstance(value, str) else value)
    await session.commit()
    journal(
        context,
        action="proactive.category.update",
        entity_type="achievement_category",
        entity_id=row.id,
        summary=f"Изменён вид достижения «{row.title}»",
        details=changes,
    )
    return category_payload(row)


@router.delete("/categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_category(
    category_id: int,
    context: ProactiveContext = Depends(manager),
    session: AsyncSession = Depends(get_db_session),
):
    """Удаление не трогает поданные достижения: у них остаётся название вида."""
    row = await session.get(AchievementCategory, category_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Вид достижения не найден")
    title = row.title
    await session.delete(row)
    await session.commit()
    journal(
        context,
        action="proactive.category.delete",
        entity_type="achievement_category",
        entity_id=category_id,
        summary=f"Удалён вид достижения «{title}»",
    )


# --------------------------------------------------------------------------
# Категории активности
# --------------------------------------------------------------------------


@router.post("/levels")
async def retired_create_level(context: ProactiveContext = Depends(manager)):
    raise HTTPException(status_code=409, detail="Пороговые категории активности больше не используются")


@router.patch("/levels/{level_id}")
@router.delete("/levels/{level_id}")
async def retired_change_level(level_id: int, context: ProactiveContext = Depends(manager)):
    raise HTTPException(status_code=409, detail="Пороговые категории активности больше не используются")


class SettingsIn(BaseModel):
    values: dict[str, int]


@router.get("/settings")
async def read_settings(
    context: ProactiveContext = Depends(manager),
    session: AsyncSession = Depends(get_readonly_session),
):
    values = await get_settings_values(session)
    return {
        "items": [
            {"key": key, "title": title, "value": values[key], "default": default}
            for key, (default, title) in SETTINGS_DEFAULTS.items()
        ]
    }


@router.put("/settings")
async def write_settings(
    body: SettingsIn,
    context: ProactiveContext = Depends(manager),
    session: AsyncSession = Depends(get_db_session),
):
    unknown = set(body.values) - set(SETTINGS_DEFAULTS)
    if unknown:
        raise HTTPException(status_code=422, detail=f"Неизвестные настройки: {sorted(unknown)}")
    if any(value < 0 or value > 1000 for value in body.values.values()):
        raise HTTPException(status_code=422, detail="Баллы — от 0 до 1000")
    for key, value in body.values.items():
        row = await session.get(SettingValue, key)
        if row is None:
            session.add(SettingValue(key=key, value=value))
        else:
            row.value = value
    await session.flush()
    # Тариф по умолчанию касается всех мероприятий без своего — пересчитываем их.
    if SETTING_EVENT_DEFAULT_POINTS in body.values:
        events = (
            await session.scalars(select(TrackedEvent).where(TrackedEvent.points.is_(None)))
        ).all()
        for tracked in events:
            await apply_event(session, tracked)
    await session.commit()
    journal(
        context,
        action="proactive.settings.update",
        entity_type="settings",
        entity_id=None,
        summary="Изменены настройки начислений",
        details=body.values,
    )
    return await read_settings(context, session)


# --------------------------------------------------------------------------
# Семестры
# --------------------------------------------------------------------------


class SemesterIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    starts_on: date
    ends_on: date

    @model_validator(mode="after")
    def check_dates(self) -> "SemesterIn":
        if self.ends_on < self.starts_on:
            raise ValueError("Семестр не может закончиться раньше, чем начался")
        return self


class SemesterPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    starts_on: date | None = None
    ends_on: date | None = None


@router.post("/semesters", status_code=status.HTTP_201_CREATED)
async def open_semester(
    body: SemesterIn,
    context: ProactiveContext = Depends(manager),
    session: AsyncSession = Depends(get_db_session),
):
    """Открывает новый семестр: баллы у всех начинаются с нуля."""
    current = await session.scalar(select(Semester).where(Semester.status == SEMESTER_ACTIVE))
    if current is not None:
        raise HTTPException(
            status_code=409,
            detail=f"Сначала закройте семестр «{current.title}»",
        )
    row = Semester(
        title=body.title.strip(),
        starts_on=body.starts_on,
        ends_on=body.ends_on,
        status=SEMESTER_ACTIVE,
    )
    session.add(row)
    try:
        await session.commit()
    except IntegrityError:
        raise HTTPException(status_code=409, detail="Идущий семестр уже открыт")
    journal(
        context,
        action="proactive.semester.open",
        entity_type="semester",
        entity_id=row.id,
        summary=f"Открыт семестр «{row.title}»",
    )
    return semester_payload(row)


@router.patch("/semesters/{semester_id}")
async def update_semester(
    semester_id: int,
    body: SemesterPatch,
    context: ProactiveContext = Depends(manager),
    session: AsyncSession = Depends(get_db_session),
):
    row = await session.get(Semester, semester_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Семестр не найден")
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    for key, value in changes.items():
        setattr(row, key, value.strip() if isinstance(value, str) else value)
    if row.ends_on < row.starts_on:
        raise HTTPException(
            status_code=422, detail="Семестр не может закончиться раньше, чем начался"
        )
    await session.commit()
    return semester_payload(row)


@router.post("/semesters/{semester_id}/close")
async def close_semester(
    semester_id: int,
    context: ProactiveContext = Depends(manager),
    session: AsyncSession = Depends(get_db_session),
):
    """Фиксирует итоги и категории; после этого баллы семестра не меняются.

    Заявки на призы, отложенные в этом семестре, доводятся до конца — баллы под
    них уже зарезервированы.
    """
    row = await session.get(Semester, semester_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Семестр не найден")
    if row.status != SEMESTER_ACTIVE:
        raise HTTPException(status_code=409, detail="Семестр уже закрыт")
    results = await live_standings(session, row)
    for standing in results:
        session.add(
            SemesterResult(
                semester_id=row.id,
                profile_id=standing.profile_id,
                full_name=standing.full_name,
                study_group_id=standing.study_group_id,
                study_group_title=standing.study_group_title,
                earned=standing.earned,
                spent=standing.spent,
                level_title=standing.level_title,
            )
        )
    row.status = SEMESTER_CLOSED
    row.closed_at = now_utc()
    await session.commit()
    journal(
        context,
        action="proactive.semester.close",
        entity_type="semester",
        entity_id=row.id,
        summary=f"Закрыт семестр «{row.title}»: итоги {len(results)} студентов",
    )
    return {**semester_payload(row), "students": len(results)}


# --------------------------------------------------------------------------
# Тарифы мероприятий
# --------------------------------------------------------------------------


class EventPointsIn(BaseModel):
    # null — по умолчанию из настроек, 0 — мероприятие баллов не даёт.
    points: int | None = Field(default=None, ge=0, le=1000)


@router.get("/events")
async def list_events(
    semester_id: int | None = None,
    context: ProactiveContext = Depends(manager),
    session: AsyncSession = Depends(get_readonly_session),
):
    query = select(TrackedEvent).order_by(
        TrackedEvent.held_on.desc(), TrackedEvent.event_id.desc()
    )
    if semester_id is not None:
        query = query.where(TrackedEvent.semester_id == semester_id)
    rows = (await session.scalars(query)).all()
    default_points = (await get_settings_values(session))[SETTING_EVENT_DEFAULT_POINTS]
    return {
        "items": [tracked_event_payload(row, default_points) for row in rows],
        "default_points": default_points,
    }


@router.put("/events/{event_id}/points")
async def set_event_points(
    event_id: int,
    body: EventPointsIn,
    context: ProactiveContext = Depends(manager),
    session: AsyncSession = Depends(get_db_session),
):
    from src.services.event_import_tariff import lock_event
    from src.db.models import EventImportTariff
    tracked = await lock_event(session, event_id)
    if body.points != 0 and await session.get(EventImportTariff, event_id) is not None:
        raise HTTPException(status_code=409, detail='Тариф подтверждённого нулевого импорта нельзя заменить')
    if tracked is None:
        raise HTTPException(
            status_code=404,
            detail="За это мероприятие баллы ещё не начислялись — оно не проведено",
        )
    tracked.points = body.points
    tracked.updated_at = now_utc()
    await session.flush()
    result = await apply_event(session, tracked)
    if result.status == "semester_closed":
        raise HTTPException(status_code=409, detail="Семестр мероприятия закрыт")
    await session.commit()
    journal(
        context,
        action="proactive.event.points",
        entity_type="event",
        entity_id=event_id,
        summary=f"Тариф мероприятия «{tracked.title}»: "
        + ("по умолчанию" if body.points is None else f"{body.points} б."),
    )
    default_points = (await get_settings_values(session))[SETTING_EVENT_DEFAULT_POINTS]
    return tracked_event_payload(tracked, default_points)
