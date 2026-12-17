"""Начисления: мероприятия, опросы рассылок, достижения и ручные.

Каждое начисление идентифицируется тройкой (источник, ссылка, студент). Повтор
того же вызова находит ту же строку и ничего не удваивает — поэтому соседи могут
присылать одно и то же сколько угодно раз.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    SEMESTER_ACTIVE,
    SETTING_EVENT_DEFAULT_POINTS,
    SOURCE_EVENT,
    SOURCE_SURVEY,
    PointTransaction,
    Semester,
    TrackedEvent,
    now_utc,
)
from src.services.ledger import active_semester, get_setting, semester_for_date
from src.services.canonical_identities import canonical_id, canonical_ids

logger = logging.getLogger(__name__)

# Потолок баллов за один опрос: число задаёт автор рассылки, и опечатка вроде
# 1000 вместо 10 не должна молча переворачивать рейтинг семестра.
SURVEY_MAX_POINTS = 100


@dataclass(slots=True)
class Person:
    """Снимок студента на момент начисления."""

    profile_id: int
    full_name: str = ""
    study_group_id: int | None = None
    study_group_title: str = ""

    @classmethod
    def from_scope_info(cls, profile_id: int, info: dict[str, Any] | None) -> "Person":
        info = info or {}
        group_id = info.get("study_group_id")
        return cls(
            profile_id=profile_id,
            full_name=str(info.get("full_name") or ""),
            study_group_id=int(group_id) if group_id else None,
            study_group_title=str(info.get("study_group_title") or ""),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "full_name": self.full_name,
            "study_group_id": self.study_group_id,
            "study_group_title": self.study_group_title,
        }


async def find_award(
    session: AsyncSession, source: str, source_ref: str, profile_id: int
) -> PointTransaction | None:
    profile_id = await canonical_id(session, profile_id)
    return await session.scalar(
        select(PointTransaction).where(
            PointTransaction.source == source,
            PointTransaction.source_ref == source_ref,
            PointTransaction.profile_id == profile_id,
        )
    )


async def _put_award(
    session: AsyncSession,
    *,
    source: str,
    source_ref: str,
    person: Person,
    semester_id: int,
    points: int | Decimal,
    title: str,
    comment: str = "",
    actor_profile_id: int | None = None,
    actor_name: str = "",
) -> tuple[PointTransaction | None, bool]:
    """Ставит начисление в нужное состояние: создаёт, правит или убирает (0 баллов)."""
    person = replace(person, profile_id=await canonical_id(session, person.profile_id))
    row = await find_award(session, source, source_ref, person.profile_id)
    if points == 0:
        if row is not None:
            await session.delete(row)
        return None, False
    created = row is None
    if row is None:
        row = PointTransaction(
            source=source,
            source_ref=source_ref,
            profile_id=person.profile_id,
            created_at=now_utc(),
        )
    row.semester_id = semester_id
    row.points = points
    row.title = title[:300]
    row.comment = comment
    if person.full_name:
        row.full_name = person.full_name[:255]
    if person.full_name or person.study_group_title:
        row.study_group_id = person.study_group_id
        row.study_group_title = person.study_group_title[:255]
    row.actor_profile_id = actor_profile_id
    row.actor_name = actor_name[:255]
    row.updated_at = now_utc()
    if created:
        try:
            async with session.begin_nested():
                session.add(row)
                await session.flush()
        except IntegrityError as error:
            if not session.is_active or not _source_collision(error, session.bind.dialect.name):
                raise
            existing = await find_award(session, source, source_ref, person.profile_id)
            if existing is None:
                raise
            return existing, False
    return row, created


def _source_collision(error: IntegrityError, dialect: str) -> bool:
    original = error.orig
    constraint = getattr(original, 'constraint_name', None) or getattr(getattr(original, '__cause__', None), 'constraint_name', None)
    if constraint is not None:
        return constraint == 'uq_point_transactions_source'
    if dialect == 'sqlite':
        message = str(original)
        if not message.startswith('UNIQUE constraint failed: '):
            return False
        columns = {item.strip() for item in message.split(': ', 1)[1].split(',')}
        return columns == {'point_transactions.source', 'point_transactions.source_ref', 'point_transactions.profile_id'}
    return False


async def put_award(session: AsyncSession, *, source: str, source_ref: str, person: Person,
                    semester_id: int, points: int | Decimal, title: str, comment: str = '',
                    actor_profile_id: int | None = None, actor_name: str = '') -> PointTransaction | None:
    row, _created = await _put_award(session, source=source, source_ref=source_ref, person=person,
        semester_id=semester_id, points=points, title=title, comment=comment,
        actor_profile_id=actor_profile_id, actor_name=actor_name)
    return row


# --------------------------------------------------------------------------
# Мероприятия
# --------------------------------------------------------------------------


@dataclass(slots=True)
class EventSyncResult:
    status: str
    awarded: int = 0
    removed: int = 0
    points: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "awarded": self.awarded,
            "removed": self.removed,
            "points": self.points,
        }


def event_title(tracked: TrackedEvent) -> str:
    return f"Участие в мероприятии «{tracked.title}»" if tracked.title else "Участие в мероприятии"


async def apply_event(session: AsyncSession, tracked: TrackedEvent) -> EventSyncResult:
    """Приводит начисления мероприятия к его составу и тарифу."""
    existing = {
        row.profile_id: row
        for row in (
            await session.scalars(
                select(PointTransaction).where(
                    PointTransaction.source == SOURCE_EVENT,
                    PointTransaction.source_ref == str(tracked.event_id),
                )
            )
        ).all()
    }
    semester = (
        await session.get(Semester, tracked.semester_id) if tracked.semester_id else None
    )
    # Итоги закрытого семестра уже переданы преподавателям — задним числом их не
    # меняем. Мероприятие вне семестров баллов не даёт.
    if semester is not None and semester.status != SEMESTER_ACTIVE:
        return EventSyncResult(status="semester_closed")
    if semester is None:
        removed = 0
        for row in existing.values():
            row_semester = await session.get(Semester, row.semester_id)
            if row_semester is not None and row_semester.status == SEMESTER_ACTIVE:
                await session.delete(row)
                removed += 1
        return EventSyncResult(status="no_semester", removed=removed)

    points = (
        tracked.points
        if tracked.points is not None
        else await get_setting(session, SETTING_EVENT_DEFAULT_POINTS)
    )
    participants = tracked.participants or []
    aliases = await canonical_ids(session, [int(item["profile_id"]) for item in participants])
    wanted = {aliases[int(item["profile_id"])]: {**item, "profile_id": aliases[int(item["profile_id"])]} for item in participants}
    result = EventSyncResult(status="ok", points=points)
    for profile_id, row in existing.items():
        if profile_id not in wanted or points == 0:
            await session.delete(row)
            result.removed += 1
    if points == 0:
        return result
    for profile_id, item in wanted.items():
        await put_award(
            session,
            source=SOURCE_EVENT,
            source_ref=str(tracked.event_id),
            person=Person(
                profile_id=profile_id,
                full_name=str(item.get("full_name") or ""),
                study_group_id=item.get("study_group_id"),
                study_group_title=str(item.get("study_group_title") or ""),
            ),
            semester_id=semester.id,
            points=points,
            title=event_title(tracked),
        )
        result.awarded += 1
    return result


async def sync_event(
    session: AsyncSession,
    *,
    event_id: int,
    title: str,
    held_on: date | None,
    participants: list[Person],
) -> EventSyncResult:
    """Принимает состав проведённого мероприятия из events-service.

    Пустой состав — мероприятие перестало быть проведённым (или из него убрали
    всех): баллы за него снимаются.
    """
    from src.services.event_import_tariff import lock_event
    tracked = await lock_event(session, event_id)
    if tracked is None and not participants:
        # Запланированное или отменённое мероприятие, за которое баллов не было:
        # запоминать нечего.
        return EventSyncResult(status="ignored")
    if tracked is None:
        tracked = TrackedEvent(event_id=event_id, participants=[])
        session.add(tracked)
    tracked.title = title[:500]
    tracked.held_on = held_on
    identity_map = await canonical_ids(session, [person.profile_id for person in participants])
    unique: dict[int, Person] = {}
    for person in participants:
        person = replace(person, profile_id=identity_map[person.profile_id])
        unique.setdefault(person.profile_id, person)
    tracked.participants = [person.as_dict() for person in unique.values()]
    tracked.participants_count = len(unique)
    tracked.updated_at = now_utc()

    previous = (
        await session.get(Semester, tracked.semester_id) if tracked.semester_id else None
    )
    if previous is not None and previous.status != SEMESTER_ACTIVE:
        # Мероприятие уже учтено в закрытом семестре: состав запоминаем, баллы — нет.
        await session.flush()
        return EventSyncResult(status="semester_closed")
    semester = await semester_for_date(session, held_on) if held_on else None
    tracked.semester_id = semester.id if semester is not None else None
    await session.flush()
    return await apply_event(session, tracked)


# --------------------------------------------------------------------------
# Опрос за баллы из рассылки
# --------------------------------------------------------------------------


def survey_ref(broadcast_id: int) -> str:
    """Ссылка начисления: одна рассылка — один опрос, ответ засчитывается раз."""
    return f"broadcast:{broadcast_id}"


async def award_survey_answer(
    session: AsyncSession,
    *,
    broadcast_id: int,
    title: str,
    points: int,
    person: Person,
) -> tuple[str, PointTransaction | None]:
    """Начисление за ответ на опрос рассылки.

    Баллы приносит первый ответ: повторное нажатие или смена варианта ничего не
    меняют, иначе студент мог бы «перевыбирать» ответ ради баллов.
    """
    existing = await find_award(
        session, SOURCE_SURVEY, survey_ref(broadcast_id), person.profile_id
    )
    if existing is not None:
        return "already_awarded", existing
    semester = await active_semester(session)
    if semester is None:
        return "no_semester", None
    title = " ".join(title.split()) or f"Рассылка №{broadcast_id}"
    row, created = await _put_award(
        session,
        source=SOURCE_SURVEY,
        source_ref=survey_ref(broadcast_id),
        person=person,
        semester_id=semester.id,
        points=min(points, SURVEY_MAX_POINTS),
        title=f"Ответ на опрос: {title}",
    )
    return "awarded" if created else "already_awarded", row
