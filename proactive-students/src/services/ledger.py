"""Расчёты по баллам: семестры, остатки, рейтинг, категории активности.

Остатков в базе нет — всё считается суммами по начислениям и резервам. Так
исправление любой строки сразу верно отражается везде, а сверять нечего.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from datetime import date
from typing import Any

from sqlalchemy import and_, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from src.services.canonical_identities import canonical_id

from src.db.models import (
    RESERVATION_COMMITTED,
    RESERVATION_HELD,
    SEMESTER_ACTIVE,
    SETTINGS_DEFAULTS,
    PointTransaction,
    PrizeReservation,
    Semester,
    SemesterResult,
    SettingValue,
)

# --------------------------------------------------------------------------
# Семестры и настройки
# --------------------------------------------------------------------------


async def active_semester(session: AsyncSession) -> Semester | None:
    return await session.scalar(select(Semester).where(Semester.status == SEMESTER_ACTIVE))


async def semester_for_date(session: AsyncSession, day: date) -> Semester | None:
    """Семестр, в границы которого попадает дата (сначала идущий)."""
    rows = (
        await session.scalars(
            select(Semester)
            .where(and_(Semester.starts_on <= day, Semester.ends_on >= day))
            .order_by(Semester.starts_on.desc())
        )
    ).all()
    return next((row for row in rows if row.status == SEMESTER_ACTIVE), rows[0] if rows else None)


async def default_semester(session: AsyncSession) -> Semester | None:
    """Идущий семестр, а без него — последний закрытый: рейтинг не пустеет
    в паузе между семестрами."""
    semester = await active_semester(session)
    if semester is not None:
        return semester
    return await session.scalar(select(Semester).order_by(Semester.ends_on.desc()).limit(1))


async def get_settings_values(session: AsyncSession) -> dict[str, int]:
    values = {key: default for key, (default, _title) in SETTINGS_DEFAULTS.items()}
    for row in (await session.scalars(select(SettingValue))).all():
        if row.key in values:
            values[row.key] = row.value
    return values


async def get_setting(session: AsyncSession, key: str) -> int:
    return (await get_settings_values(session))[key]


# --------------------------------------------------------------------------
# Остатки
# --------------------------------------------------------------------------


async def lock_profile(session: AsyncSession, profile_id: int) -> None:
    """Сериализует траты одного студента до конца транзакции.

    Две заявки, поданные разом, иначе обе увидели бы один и тот же остаток и
    вместе потратили бы больше, чем есть. На SQLite (тесты) записи и так идут
    по одной.
    """
    profile_id = await canonical_id(session, profile_id)
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        await session.execute(
            text("SELECT pg_advisory_xact_lock(CAST(:ns AS integer), CAST(:pid AS integer))"),
            {"ns": 7310, "pid": int(profile_id)},
        )


async def earned_points(session: AsyncSession, semester_id: int, profile_id: int) -> Decimal:
    profile_id = await canonical_id(session, profile_id)
    value = await session.scalar(
        select(func.coalesce(func.sum(PointTransaction.points), 0)).where(
            PointTransaction.semester_id == semester_id,
            PointTransaction.profile_id == profile_id,
        )
    )
    return Decimal(value or 0)


async def reserved_points(
    session: AsyncSession,
    semester_id: int,
    profile_id: int,
    exclude_reservation_id: int | None = None,
) -> tuple[int, int]:
    """(отложено, списано) по резервам семестра."""
    profile_id = await canonical_id(session, profile_id)
    query = (
        select(PrizeReservation.state, func.coalesce(func.sum(PrizeReservation.points), 0))
        .where(
            PrizeReservation.semester_id == semester_id,
            PrizeReservation.profile_id == profile_id,
            PrizeReservation.state.in_((RESERVATION_HELD, RESERVATION_COMMITTED)),
        )
        .group_by(PrizeReservation.state)
    )
    if exclude_reservation_id is not None:
        query = query.where(PrizeReservation.id != exclude_reservation_id)
    sums = {state: int(total or 0) for state, total in (await session.execute(query)).all()}
    return sums.get(RESERVATION_HELD, 0), sums.get(RESERVATION_COMMITTED, 0)


@dataclass(slots=True)
class Balance:
    earned: Decimal = Decimal(0)
    held: int = 0
    spent: int = 0

    @property
    def available(self) -> Decimal:
        return self.earned - self.held - self.spent

    def as_dict(self) -> dict[str, int | float]:
        return {
            "earned": float(self.earned),
            "held": self.held,
            "spent": self.spent,
            "available": float(self.available),
        }


async def balance(
    session: AsyncSession,
    semester_id: int,
    profile_id: int,
    exclude_reservation_id: int | None = None,
) -> Balance:
    held, spent = await reserved_points(
        session, semester_id, profile_id, exclude_reservation_id=exclude_reservation_id
    )
    return Balance(
        earned=await earned_points(session, semester_id, profile_id), held=held, spent=spent
    )


# --------------------------------------------------------------------------
# Категории активности
# --------------------------------------------------------------------------


ACTIVITY_CATEGORIES = ("Умеренная", "Высокая", "Наивысшая")


async def activity_category_for(session: AsyncSession, semester: Semester, profile_id: int):
    """No thresholds or automatic classification. Preserve historical semester snapshots."""
    if semester.status == SEMESTER_ACTIVE:
        return None
    title = await session.scalar(select(SemesterResult.level_title).where(
        SemesterResult.semester_id == semester.id, SemesterResult.profile_id == profile_id))
    return {"id": None, "title": title, "min_points": None, "description": ""} if title else None


# --------------------------------------------------------------------------
# Рейтинг
# --------------------------------------------------------------------------


@dataclass(slots=True)
class Standing:
    profile_id: int
    full_name: str
    study_group_id: int | None
    study_group_title: str
    earned: Decimal
    spent: int = 0
    level_title: str = ""
    place: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "place": self.place,
            "profile_id": self.profile_id,
            "full_name": self.full_name,
            "study_group_id": self.study_group_id,
            "study_group_title": self.study_group_title,
            "earned": float(self.earned),
            "level_title": self.level_title,
        }


def _rank(rows: list[Standing]) -> list[Standing]:
    """Места «1, 1, 3»: у равных по баллам одно место, следующее — по счёту."""
    rows.sort(key=lambda row: (-row.earned, row.full_name.lower(), row.profile_id))
    previous: int | None = None
    place = 0
    for index, row in enumerate(rows, start=1):
        if row.earned != previous:
            place = index
            previous = row.earned
        row.place = place
    return rows


async def live_standings(session: AsyncSession, semester: Semester) -> list[Standing]:
    """Рейтинг семестра по текущим начислениям.

    Снимок ФИО и группы — из самой свежей строки студента: перевёлся в другую
    группу — в рейтинге уже новая.
    """
    rows = (
        await session.execute(
            select(
                PointTransaction.id,
                PointTransaction.profile_id,
                PointTransaction.points,
                PointTransaction.full_name,
                PointTransaction.study_group_id,
                PointTransaction.study_group_title,
            )
            .where(PointTransaction.semester_id == semester.id)
            .order_by(PointTransaction.id)
        )
    ).all()
    by_profile: dict[int, Standing] = {}
    for row in rows:
        standing = by_profile.get(row.profile_id)
        if standing is None:
            standing = Standing(row.profile_id, "", None, "", 0)
            by_profile[row.profile_id] = standing
        standing.earned += row.points
        if row.full_name:
            standing.full_name = row.full_name
        if row.study_group_title or row.study_group_id:
            standing.study_group_id = row.study_group_id
            standing.study_group_title = row.study_group_title

    spent_rows = (
        await session.execute(
            select(PrizeReservation.profile_id, func.sum(PrizeReservation.points))
            .where(
                PrizeReservation.semester_id == semester.id,
                PrizeReservation.state == RESERVATION_COMMITTED,
            )
            .group_by(PrizeReservation.profile_id)
        )
    ).all()
    for profile_id, spent in spent_rows:
        if profile_id in by_profile:
            by_profile[profile_id].spent = int(spent or 0)

    return _rank(list(by_profile.values()))


async def standings(session: AsyncSession, semester: Semester) -> list[Standing]:
    """Рейтинг: у закрытого семестра — зафиксированный при закрытии итог."""
    if semester.status == SEMESTER_ACTIVE:
        return await live_standings(session, semester)
    results = (
        await session.scalars(
            select(SemesterResult).where(SemesterResult.semester_id == semester.id)
        )
    ).all()
    return _rank(
        [
            Standing(
                profile_id=row.profile_id,
                full_name=row.full_name,
                study_group_id=row.study_group_id,
                study_group_title=row.study_group_title,
                earned=row.earned,
                spent=row.spent,
                level_title=row.level_title,
            )
            for row in results
        ]
    )
