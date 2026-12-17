"""Мои баллы, рейтинг и справочники раздела."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api_serialization import (
    category_payload,
    reservation_payload,
    semester_payload,
    transaction_payload,
)
from src.authorization import ProactiveContext, require_participant
from src.db.models import (
    AchievementCategory,
    PointTransaction,
    PrizeReservation,
    Semester,
)
from src.dependencies import get_readonly_session, require_section_access
from src.routers.common import resolve_semester
from src.services.canonical_identities import canonical_id
from src.services.achievement_scoring import LEVELS, INVOLVEMENTS, options
from src.services.ledger import (
    active_semester,
    balance,
    activity_category_for,
    ACTIVITY_CATEGORIES,
    standings,
)

router = APIRouter(tags=["overview"])


@router.get("/meta")
async def meta(
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
):
    """Что человеку можно, семестры, категории активности и виды достижений."""
    semesters = (
        await session.scalars(select(Semester).order_by(Semester.starts_on.desc()))
    ).all()
    categories = (
        await session.scalars(
            select(AchievementCategory)
            .where(AchievementCategory.is_active.is_(True))
            .where(AchievementCategory.code.is_not(None))
            .order_by(AchievementCategory.sort, AchievementCategory.title)
        )
    ).all()
    return {
        **context.capabilities(),
        "active_semester": semester_payload(await active_semester(session)),
        "semesters": [semester_payload(item) for item in semesters],
        "levels": [],
        "activity_categories": list(ACTIVITY_CATEGORIES),
        "activity_classification": "not_implemented",
        "categories": [category_payload(item, show_scoring=context.can_review) for item in categories],
        "achievement_levels": options(LEVELS, show_scoring=context.can_review),
        "involvements": options(INVOLVEMENTS, show_scoring=context.can_review),
    }


@router.get("/me")
async def my_points(
    semester_id: int | None = Query(default=None),
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
):
    """Баллы студента за семестр: остаток, категория, место и история."""
    require_participant(context)
    semester = await resolve_semester(session, semester_id)
    if semester is None:
        return {"semester": None, "balance": None, "transactions": [], "reservations": []}
    profile_id = await canonical_id(session, int(context.actor_id))
    current = await balance(session, semester.id, profile_id)
    level = await activity_category_for(session, semester, profile_id)
    place = next(
        (row.place for row in await standings(session, semester) if row.profile_id == profile_id),
        None,
    )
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
    return {
        "semester": semester_payload(semester),
        "balance": current.as_dict(),
        "level": level,
        "next_level": None,
        "points_to_next_level": None,
        "place": place,
        "transactions": [transaction_payload(row) for row in transactions],
        "reservations": [reservation_payload(row) for row in reservations],
    }


@router.get("/rating")
async def rating(
    semester_id: int | None = Query(default=None),
    study_group_id: int | None = Query(default=None),
    search: str = Query(default="", max_length=200),
    limit: int = Query(default=100, ge=1, le=1000),
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
):
    """Таблица лидеров. Только ФИО, группа и баллы — больше о студенте ничего."""
    semester = await resolve_semester(session, semester_id)
    if semester is None:
        return {"semester": None, "items": [], "total": 0, "me": None, "groups": []}
    rows = await standings(session, semester)
    groups = sorted(
        {(row.study_group_id, row.study_group_title) for row in rows if row.study_group_id},
        key=lambda item: item[1],
    )
    own_id = await canonical_id(session, context.actor_id) if context.actor_id is not None else None
    me = next((row for row in rows if row.profile_id == own_id), None)
    if study_group_id is not None:
        rows = [row for row in rows if row.study_group_id == study_group_id]
    needle = search.strip().lower()
    if needle:
        rows = [row for row in rows if needle in row.full_name.lower()]
    show_levels = context.can_view_reports
    items = []
    for row in rows[:limit]:
        item = row.as_dict()
        if not show_levels:
            # Категория — сведения для преподавателей. Студент видит свою на
            # странице «Мои баллы», а чужие ему ни к чему.
            item["level_title"] = ""
        items.append(item)
    return {
        "semester": semester_payload(semester),
        "items": items,
        "total": len(rows),
        "me": me.as_dict() if me else None,
        "groups": [{"id": group_id, "title": title} for group_id, title in groups],
    }
