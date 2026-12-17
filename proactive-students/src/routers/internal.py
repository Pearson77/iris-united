"""Служебные маршруты для соседей.

* events-service присылает состав проведённого мероприятия;
* sender-service сообщает об ответе студента на опрос за баллы из рассылки;
* requests-service ведёт по заявке на приз резерв баллов.

Наружу шлюз `/internal` не публикует; доступ — по `X-Internal-Token`.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Path
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.dependencies import get_db_session, get_readonly_session, get_users_client, require_internal_token
from src.services.awards import (
    SURVEY_MAX_POINTS,
    Person,
    award_survey_answer,
    sync_event,
)
from src.services.reservations import (
    MAX_QUANTITY,
    ReservationError,
    apply_reservation,
)
from src.services.users_client import UsersServiceError

router = APIRouter(
    prefix="/internal",
    tags=["internal"],
    dependencies=[Depends(require_internal_token)],
)


class InitiativeSummaryIn(BaseModel):
    profile_ids: list[Annotated[int, Field(strict=True, gt=0, le=2**31 - 1)]] = Field(max_length=500)


@router.post("/students/initiative-summary")
async def personal_initiative_summary(
    body: InitiativeSummaryIn,
    session: AsyncSession = Depends(get_readonly_session),
):
    from src.services.personal_history import initiative_summary
    if any(isinstance(pid, bool) or pid <= 0 for pid in body.profile_ids):
        raise HTTPException(status_code=422, detail="Некорректные идентификаторы")
    return await initiative_summary(session, body.profile_ids)


@router.get("/profiles/{profile_id}/initiative-history")
async def personal_initiative_history(
    profile_id: int,
    before_id: int | None = Query(default=None, gt=0, le=2**63 - 1),
    limit: int = Query(default=3, ge=1, le=20),
    session: AsyncSession = Depends(get_readonly_session),
):
    from src.services.personal_history import initiative_history
    if profile_id <= 0:
        raise HTTPException(status_code=422, detail="Некорректный идентификатор")
    return await initiative_history(session, profile_id, before_id=before_id, limit=limit)


class ImportTariffIn(BaseModel):
    canonical_event_id: Annotated[int, Field(strict=True, gt=0, le=2**31 - 1)]
    points: Annotated[int, Field(strict=True, ge=0, le=0)]
    source_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)


@router.put("/events/{event_id}/import-tariff")
async def import_event_tariff(
    body: ImportTariffIn,
    event_id: Annotated[int, Path(gt=0, le=2**31 - 1)],
    session: AsyncSession = Depends(get_db_session),
):
    from src.services.event_import_tariff import prepare_import_tariff, ImportTariffConflict
    if body.canonical_event_id != event_id:
        raise HTTPException(status_code=422, detail="Канонический ID не совпадает с мероприятием")
    try:
        result = await prepare_import_tariff(session, event_id=event_id, canonical_event_id=body.canonical_event_id,
            points=body.points, source_fingerprint=body.source_fingerprint)
    except ImportTariffConflict as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": "Существующий тариф, состав или история мероприятия не допускает подготовку нулевого импорта"})
    await session.commit()
    return result


class ParticipantIn(BaseModel):
    profile_id: int = Field(gt=0)
    full_name: str = Field(default="", max_length=255)
    study_group_id: int | None = None
    study_group_title: str = Field(default="", max_length=255)


class EventParticipantsIn(BaseModel):
    title: str = Field(default="", max_length=500)
    held_on: date | None = None
    # Пусто — мероприятие не проведено (или вернулось в план): баллы снимаются.
    participants: list[ParticipantIn] = Field(default_factory=list, max_length=5000)


class SurveyAnswerIn(BaseModel):
    profile_id: int = Field(gt=0)
    # Число баллов задано в самой рассылке; sender-service присылает его с каждым
    # ответом, своего каталога опросов здесь нет.
    points: int = Field(ge=1, le=SURVEY_MAX_POINTS)
    title: str = Field(default="", max_length=255)


class ReservationIn(BaseModel):
    profile_id: int = Field(gt=0)
    prize_id: int = Field(gt=0)
    quantity: int = Field(default=1, ge=1, le=MAX_QUANTITY)
    state: str


@router.put("/events/{event_id}/participants")
async def event_participants(
    event_id: int,
    body: EventParticipantsIn,
    session: AsyncSession = Depends(get_db_session),
):
    result = await sync_event(
        session,
        event_id=event_id,
        title=body.title,
        held_on=body.held_on,
        participants=[
            Person(
                profile_id=item.profile_id,
                full_name=item.full_name,
                study_group_id=item.study_group_id,
                study_group_title=item.study_group_title,
            )
            for item in body.participants
        ],
    )
    await session.commit()
    return result.as_dict()


@router.post("/surveys/{broadcast_id}/answers")
async def survey_answer(
    broadcast_id: int,
    body: SurveyAnswerIn,
    session: AsyncSession = Depends(get_db_session),
    users_client=Depends(get_users_client),
):
    """Студент ответил на опрос за баллы. Повтор ничего не удваивает."""
    from src.services.canonical_identities import canonical_id
    profile_id = await canonical_id(session, body.profile_id)
    if users_client is None:
        info: dict = {}
    else:
        try:
            info = await users_client.scope_info([profile_id], strict=True)
        except UsersServiceError as exc:
            # Отказ, а не «не студент»: вызывающий может повторить позже.
            raise HTTPException(status_code=503, detail=str(exc))
        if profile_id not in info:
            return {"status": "not_found", "points": 0}
        if info[profile_id].get("kind", "student") != "student":
            # Кнопку рассылки нажимают и сотрудники; рейтинг — только студентов.
            return {"status": "not_student", "points": 0}
    person = Person.from_scope_info(profile_id, info.get(profile_id))
    status, row = await award_survey_answer(
        session,
        broadcast_id=broadcast_id,
        title=body.title,
        points=body.points,
        person=person,
    )
    await session.commit()
    return {"status": status, "points": row.points if row else 0}


@router.put("/reservations/{request_id}")
async def reservation(
    request_id: int,
    body: ReservationIn,
    session: AsyncSession = Depends(get_db_session),
):
    try:
        result = await apply_reservation(
            session,
            request_id=request_id,
            profile_id=body.profile_id,
            prize_id=body.prize_id,
            quantity=body.quantity,
            state=body.state,
        )
    except ReservationError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc))
    await session.commit()
    return result.as_dict()


# Trusted event-review tariff proxy. No gateway/public route or general grant.
from pydantic import StrictInt, ConfigDict


class ReviewedEventPointsIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    points: StrictInt | None = Field(default=None, ge=0, le=1000)
    expected_version: str = Field(pattern=r'^[a-f0-9]{64}$')
    title: str = Field(max_length=512)
    held_on: date | None = None
    actor_id: StrictInt = Field(gt=0)
    actor_name: str = Field(default='', max_length=255)


@router.get('/events/{event_id}/review-points')
async def reviewed_event_points(event_id: Annotated[int, Path(gt=0, le=2**31-1)],
    session: AsyncSession = Depends(get_readonly_session)):
    from src.services.event_points import points_payload
    return await points_payload(session, event_id)


@router.put('/events/{event_id}/review-points')
async def update_reviewed_event_points(event_id: Annotated[int, Path(gt=0, le=2**31-1)], body: ReviewedEventPointsIn,
    session: AsyncSession = Depends(get_db_session)):
    from src.services.event_points import set_points
    from src.routers.common import journal
    from types import SimpleNamespace
    payload, changed = await set_points(session, event_id, points=body.points,
        expected_version=body.expected_version, title=body.title, held_on=body.held_on)
    await session.commit()
    if changed:
        journal(SimpleNamespace(actor_id=body.actor_id, actor_name=body.actor_name),
            action='proactive.event.points', entity_type='event', entity_id=event_id,
            summary='Тариф мероприятия изменён дирекцией из карточки мероприятия',
            details={'points': body.points, 'effective_points': payload['effective_points']})
    return payload
