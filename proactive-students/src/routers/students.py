"""Баллы конкретного студента: карточка, поиск и ручные начисления."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from src.services.canonical_identities import canonical_id, canonical_ids

from src.api_serialization import (
    achievement_summary,
    reservation_payload,
    semester_payload,
    transaction_payload,
)
from src.authorization import ProactiveContext, require_reports
from src.config import Settings, get_settings
from src.db.models import (
    SEMESTER_ACTIVE,
    SOURCE_MANUAL,
    Achievement,
    PointTransaction,
    PrizeReservation,
    Semester,
)
from src.dependencies import (
    get_db_session,
    get_readonly_session,
    get_sender_client,
    get_users_client,
    require_section_access,
)
from src.routers.common import journal, notify, resolve_semester
from src.services.awards import Person, put_award
from src.services.ledger import active_semester, balance, activity_category_for
from src.services.notifications import manual_award_text
from src.services.users_client import UsersServiceError
from src.services.report_access import visible_profiles, require_visible_profile

router = APIRouter(tags=["students"])

MAX_MANUAL_POINTS = 1000


class ManualAwardIn(BaseModel):
    profile_id: int = Field(gt=0)
    # Отрицательное — корректировка (например, ошибочно начисленное).
    points: int = Field(ge=-MAX_MANUAL_POINTS, le=MAX_MANUAL_POINTS)
    title: str = Field(min_length=1, max_length=300)
    comment: str = Field(default="", max_length=4000)


@router.get("/students/search")
async def search_students(
    full_name: str = Query(min_length=3, max_length=255),
    group_title: str = Query(default="", max_length=255),
    context: ProactiveContext = Depends(require_section_access),
    users_client=Depends(get_users_client),
):
    """Поиск студента по ФИО для ручного начисления."""
    if not context.can_review_global:
        raise HTTPException(status_code=403, detail="Ручные начисления доступны только глобальным проверяющим")
    if users_client is None:
        raise HTTPException(status_code=503, detail="Справочник людей недоступен")
    try:
        match = await users_client.find_people(full_name.strip(), group_title.strip())
    except UsersServiceError as exc:
        raise HTTPException(status_code=502, detail=f"Справочник людей не ответил: {exc}")
    if match.get("match_status") == "matched" and match.get("profile_id"):
        candidates = [
            {
                "profile_id": match["profile_id"],
                "full_name": match.get("full_name", ""),
                "study_group_id": match.get("study_group_id"),
                "study_group_title": match.get("study_group_title", ""),
            }
        ]
    else:
        candidates = list(match.get("candidates") or [])
    return {"items": candidates}


class StudentSummaryIn(BaseModel):
    profile_ids: list[int] = Field(default_factory=list, max_length=500)
    semester_id: int | None = None


@router.post("/students/summary")
async def student_summary(body: StudentSummaryIn,
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
    users_client=Depends(get_users_client)):
    require_reports(context)
    ids = sorted({pid for pid in body.profile_ids if pid > 0})
    identity_map = await canonical_ids(session, ids)
    allowed = await visible_profiles(context, identity_map.values(), users_client)
    ids = [pid for pid in ids if identity_map[pid] in allowed]
    semester = await resolve_semester(session, body.semester_id)
    totals = {}
    if semester is not None and ids:
        rows = await session.execute(select(PointTransaction.profile_id, func.sum(PointTransaction.points))
            .where(PointTransaction.semester_id == semester.id, PointTransaction.profile_id.in_({identity_map[pid] for pid in ids}))
            .group_by(PointTransaction.profile_id))
        totals = {pid: float(points or 0) for pid, points in rows}
    return {"semester": semester_payload(semester),
        "items": [{"profile_id": pid, "earned": totals.get(identity_map[pid], 0)} for pid in ids]}


@router.get("/students/{profile_id}")
async def student_card(
    profile_id: int,
    semester_id: int | None = Query(default=None),
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
    users_client=Depends(get_users_client),
):
    """Баллы студента за семестр — для проверяющих и преподавателей."""
    require_reports(context)
    profile_id = await canonical_id(session, profile_id)
    await require_visible_profile(context, profile_id, users_client)
    semester = await resolve_semester(session, semester_id)
    if semester is None:
        raise HTTPException(status_code=404, detail="Семестров ещё нет")
    current = await balance(session, semester.id, profile_id)
    level = await activity_category_for(session, semester, profile_id)
    transactions = (
        await session.scalars(
            select(PointTransaction)
            .where(
                PointTransaction.semester_id == semester.id,
                PointTransaction.profile_id == profile_id,
            )
            .order_by(PointTransaction.created_at.desc(), PointTransaction.id.desc())
        )
    ).all()
    reservations = (
        await session.scalars(
            select(PrizeReservation)
            .where(
                PrizeReservation.semester_id == semester.id,
                PrizeReservation.profile_id == profile_id,
            )
            .order_by(PrizeReservation.created_at.desc())
        )
    ).all()
    achievements = (
        await session.scalars(
            select(Achievement)
            .where(Achievement.semester_id == semester.id, Achievement.profile_id == profile_id)
            .order_by(Achievement.created_at.desc())
        )
    ).all()
    latest = next(
        (row for row in [*transactions, *achievements] if row.full_name), None
    )
    return {
        "profile_id": profile_id,
        "full_name": latest.full_name if latest else "",
        "study_group_title": latest.study_group_title if latest else "",
        "semester": semester_payload(semester),
        "balance": current.as_dict(),
        "all_time_earned": float(await session.scalar(select(func.coalesce(func.sum(PointTransaction.points), 0)).where(PointTransaction.profile_id == profile_id)) or 0),
        "level": level,
        "transactions": [transaction_payload(row) for row in transactions],
        "reservations": [reservation_payload(row) for row in reservations],
        "achievements": [achievement_summary(row) for row in achievements],
    }


@router.post("/transactions", status_code=status.HTTP_201_CREATED)
async def manual_award(
    body: ManualAwardIn,
    background: BackgroundTasks,
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
    users_client=Depends(get_users_client),
    sender_client=Depends(get_sender_client),
    settings: Settings = Depends(get_settings),
):
    """Ручное начисление произвольного числа баллов (или корректировка)."""
    if not context.can_review_global:
        raise HTTPException(status_code=403, detail="Ручные начисления доступны только глобальным проверяющим")
    if body.points == 0:
        raise HTTPException(status_code=422, detail="Укажите ненулевое число баллов")
    semester = await active_semester(session)
    if semester is None:
        raise HTTPException(status_code=409, detail="Сейчас нет идущего семестра")
    profile_id = await canonical_id(session, body.profile_id)
    try:
        info = (
            await users_client.scope_info([profile_id], strict=True) if users_client else {}
        )
    except UsersServiceError as exc:
        raise HTTPException(status_code=503, detail=f"Справочник людей недоступен: {exc}")
    if users_client is not None and profile_id not in info:
        raise HTTPException(status_code=404, detail="Студент не найден")
    person = Person.from_scope_info(profile_id, info.get(profile_id))
    row = await put_award(
        session,
        source=SOURCE_MANUAL,
        source_ref=uuid.uuid4().hex,
        person=person,
        semester_id=semester.id,
        points=body.points,
        title=body.title.strip(),
        comment=body.comment.strip(),
        actor_profile_id=context.actor_id,
        actor_name=context.display_name,
    )
    await session.commit()
    journal(
        context,
        action="proactive.points.manual",
        entity_type="point_transaction",
        entity_id=row.id,
        summary=f"{person.full_name or body.profile_id}: {body.points:+d} б. — {row.title}",
        details={"profile_id": body.profile_id, "points": body.points},
    )
    background.add_task(
        notify, sender_client, profile_id, manual_award_text(row, settings.public_base_url)
    )
    return transaction_payload(row)


@router.delete("/transactions/{transaction_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_manual_award(
    transaction_id: int,
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    """Отменяет ручное начисление. Автоматические правятся у своего источника."""
    if not context.can_review_global:
        raise HTTPException(status_code=403, detail="Ручные начисления доступны только глобальным проверяющим")
    row = await session.get(PointTransaction, transaction_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Начисление не найдено")
    if row.source != SOURCE_MANUAL:
        raise HTTPException(
            status_code=409,
            detail="Отменить можно только ручное начисление — остальные меняются у источника",
        )
    semester = await session.get(Semester, row.semester_id)
    if semester is None or semester.status != SEMESTER_ACTIVE:
        raise HTTPException(status_code=409, detail="Семестр закрыт — его итоги не меняются")
    summary = f"{row.full_name or row.profile_id}: отменено {row.points:+g} б. — {row.title}"
    await session.delete(row)
    await session.commit()
    journal(
        context,
        action="proactive.points.manual_delete",
        entity_type="point_transaction",
        entity_id=transaction_id,
        summary=summary,
    )
