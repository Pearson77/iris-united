from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo
from typing import Any, Sequence

from sqlalchemy import Select, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.authorization import SCOPE_GLOBAL, SCOPE_NONE, SCOPE_OWN, SCOPE_UNIT
from src.db.models import Event, EventDocument, EventParticipant, EventSubdivision


@dataclass(slots=True)
class EventQuery:
    """Фильтры списка мероприятий.

    Область видимости здесь же, а не поверх результата: иначе пагинация считала
    бы страницы по чужим мероприятиям и отдавала бы полупустые экраны.
    """

    scope: str = SCOPE_NONE
    actor_id: int | None = None
    subdivision_ids: set[int] = field(default_factory=set)

    academic_year: str = ""
    subdivision_id: int | None = None
    responsible_profile_id: int | None = None
    status: str = ""
    review_status: str = ""
    direction: str = ""
    level: str = ""
    # None — «не важно», иначе только отмеченные / только неотмеченные.
    is_fundamental: bool | None = None
    search: str = ""
    held_from: date | None = None
    held_to: date | None = None
    # Только мероприятия, которым чего-то не хватает до закрытия.
    incomplete_only: bool = False
    activity_projection: bool = False

    limit: int = 50
    offset: int = 0
    sort: str = ""
    sort_dir: str = "asc"


class EventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------------ scope
    @staticmethod
    def _scope_condition(query: EventQuery):
        """Что человеку вообще видно.

        `SCOPE_NONE` возвращает заведомо ложное условие, а не «всё»: пустой
        список безопаснее случайно открытого института.
        """
        if query.scope == SCOPE_GLOBAL:
            return None
        if query.scope == SCOPE_UNIT:
            if not query.subdivision_ids:
                # Право на кафедру есть, а кафедр нет — показывать нечего.
                # Мероприятия, где человек ответственный, всё равно остаются.
                return (
                    Event.responsible_profile_id == query.actor_id
                    if query.actor_id is not None
                    else Event.id.is_(None)
                )
            condition = or_(Event.subdivision_id.in_(sorted(query.subdivision_ids)), Event.subdivisions.any(EventSubdivision.subdivision_id.in_(sorted(query.subdivision_ids))))
            if query.actor_id is not None:
                return or_(condition, Event.responsible_profile_id == query.actor_id)
            return condition
        if query.scope == SCOPE_OWN and query.actor_id is not None:
            return Event.responsible_profile_id == query.actor_id
        return Event.id.is_(None)

    @classmethod
    def _conditions(cls, query: EventQuery) -> list[Any]:
        conditions: list[Any] = []
        scope = cls._scope_condition(query)
        if scope is not None:
            conditions.append(scope)
        if query.academic_year:
            conditions.append(Event.academic_year == query.academic_year)
        if query.subdivision_id is not None:
            conditions.append(or_(Event.subdivision_id == query.subdivision_id, Event.subdivisions.any(EventSubdivision.subdivision_id == query.subdivision_id)))
        if query.responsible_profile_id is not None:
            conditions.append(or_(Event.responsible_profile_id == query.responsible_profile_id, Event.subdivisions.any(or_(EventSubdivision.education_profile_id == query.responsible_profile_id, EventSubdivision.accompanying_profile_id == query.responsible_profile_id))))
        if query.status:
            conditions.append(Event.status == query.status)
        if query.review_status:
            conditions.append(Event.review_status == query.review_status)
        if query.direction:
            conditions.append(Event.direction == query.direction)
        if query.level:
            conditions.append(Event.level == query.level)
        if query.is_fundamental is not None:
            conditions.append(Event.is_fundamental == query.is_fundamental)
        if query.held_from is not None:
            conditions.append(Event.held_on >= query.held_from)
        if query.held_to is not None:
            conditions.append(Event.held_on <= query.held_to)
        if query.search.strip():
            like = f"%{query.search.strip()}%"
            conditions.append(
                or_(
                    Event.title.ilike(like),
                    Event.subdivision_name.ilike(like),
                    Event.responsible_name.ilike(like),
                    Event.industrial_partner.ilike(like),
                )
            )
        return conditions

    def _base(self, query: EventQuery) -> Select:
        statement = select(Event)
        if query.activity_projection:
            from src.services.event_reporting import ReportingEnabled
            statement = statement.where(ReportingEnabled(Event.templates_json))
        for condition in self._conditions(query):
            statement = statement.where(condition)
        return statement

    # ------------------------------------------------------------------ reads
    def _ordering(self, query: EventQuery):
        when = func.coalesce(Event.held_on, Event.planned_to, Event.planned_from)
        doc_count = select(func.count(EventDocument.id)).where(EventDocument.event_id == Event.id).correlate(Event).scalar_subquery()
        people = select(func.count(EventParticipant.id)).where(EventParticipant.event_id == Event.id).correlate(Event).scalar_subquery()
        # Match the visible four-artifact indicator, including confirmed order,
        # memo, participant list, and news. Drafts still qualify for default priority.
        order_ready = select(case(((EventDocument.requisites_confirmed.is_(True)
            & (func.trim(EventDocument.doc_number) != '') & EventDocument.doc_date.is_not(None)), 1), else_=0)).where(
                EventDocument.event_id == Event.id, EventDocument.kind == 'order').order_by(
                    EventDocument.uploaded_at.desc(), EventDocument.id.desc()).limit(1).correlate(Event).scalar_subquery()
        memo_exists = select(EventDocument.id).where(EventDocument.event_id == Event.id, EventDocument.kind == 'memo').exists()
        progress = func.coalesce(order_ready,0) + case((memo_exists,1),else_=0) + case((people > 0,1),else_=0) + case((func.trim(Event.news_url) != '',1),else_=0)
        status_label = case({'accepted':'Принято','pending':'Ждёт приёмки','rework':'На доработку'}, value=Event.review_status,
            else_=case({'planned':'Запланировано','held':'Проведено','closed':'Закрыто','cancelled':'Отменено'},value=Event.status,else_=''))
        mapping = {'title':func.lower(Event.title),
                   'subdivision_name':func.lower(func.coalesce(func.nullif(Event.subdivision_short_name,''),Event.subdivision_name)),
                   'responsible_name':func.lower(Event.responsible_name), 'when':when,
                   'status':status_label, 'artifacts':progress, 'participants':people}
        if query.sort in mapping:
            value = mapping[query.sort]
            return ((value.desc() if query.sort_dir == 'desc' else value.asc()).nullslast(), Event.id.asc())
        today = datetime.now(ZoneInfo('Europe/Moscow')).date()
        first = today.replace(day=1)
        following = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
        rank = case((Event.review_status == 'accepted',0),(doc_count > 0,1),
                    ((when >= first) & (when < following),2),else_=3)
        return (rank.asc(), when.asc().nullslast(), func.lower(Event.title).asc(), Event.id.asc())

    async def page(self, query: EventQuery) -> tuple[list[Event], int]:
        statement = self._base(query)
        total = await self.session.scalar(
            select(func.count()).select_from(statement.subquery())
        )
        # Сначала проведённые по возрастанию даты, затем запланированные по
        # началу периода. Мероприятие без дат уходит в конец.
        rows = await self.session.execute(
            statement.order_by(*self._ordering(query))
            .limit(query.limit)
            .offset(query.offset)
        )
        items = list(rows.scalars().unique().all())
        if query.incomplete_only:
            # Полнота считается по документам и ссылке на новость, то есть по
            # связям, а не по колонке. В SQL это превратилось бы в три LEFT JOIN
            # с группировкой ради фильтра, который почти всегда применяют к уже
            # суженной выборке одной кафедры за год.
            items = [event for event in items if not event.is_complete]
        return items, int(total or 0)

    async def get(self, event_id: int, *, for_update: bool = False) -> Event | None:
        if for_update:
            return await self.session.scalar(select(Event).where(Event.id == event_id).with_for_update())
        return await self.session.get(Event, event_id)

    async def load_relations(self, event: Event) -> Event:
        """Подтягивает участников и документы явным запросом.

        `lazy="selectin"` срабатывает при загрузке через select(), но не на
        объекте, который только что создали или изменили в этой же сессии. А
        сериализация всегда смотрит на связи: полнота мероприятия считается по
        ним. Без явной подгрузки это оборачивается ленивым запросом из
        async-кода и падением на MissingGreenlet.
        """
        await self.session.refresh(event, attribute_names=["participants", "documents", "subdivisions"])
        return event

    async def list_all(self, query: EventQuery) -> list[Event]:
        """Вся выборка без пагинации — для отчётов и выгрузок."""
        statement = self._base(query).order_by(*self._ordering(query))
        rows = await self.session.execute(statement)
        return list(rows.scalars().unique().all())

    async def exists_same_plan_row(
        self, *, title: str, academic_year: str, subdivision_id: int | None
    ) -> Event | None:
        """Ищет строку плана, уже заведённую этим же импортом.

        Ключ — название плюс кафедра плюс учебный год: идентификатора у строки
        XLSX нет, а повторный прогон файла не должен удваивать план.
        """
        statement = (
            select(Event)
            .where(Event.title == title)
            .where(Event.academic_year == academic_year)
        )
        statement = statement.where(
            Event.subdivision_id == subdivision_id
            if subdivision_id is not None
            else Event.subdivision_id.is_(None)
        )
        rows = await self.session.execute(statement.limit(1))
        return rows.scalars().first()

    # --------------------------------------------------------------- участники
    async def participants(self, event_id: int) -> list[EventParticipant]:
        rows = await self.session.execute(
            select(EventParticipant)
            .where(EventParticipant.event_id == event_id)
            .order_by(EventParticipant.row_number, EventParticipant.id)
        )
        return list(rows.scalars().all())

    async def replace_participants(
        self, event_id: int, participants: Sequence[EventParticipant]
    ) -> None:
        """Полностью заменяет список участников.

        Список загружают файлом целиком, и «дозаливка» здесь была бы ловушкой:
        повторная загрузка исправленного файла оставила бы в базе и старые
        строки, и новые.
        """
        existing = await self.participants(event_id)
        for row in existing:
            await self.session.delete(row)
        await self.session.flush()
        for participant in participants:
            participant.event_id = event_id
            self.session.add(participant)
        await self.session.flush()

    # --------------------------------------------------------------- документы
    async def documents(self, event_id: int) -> list[EventDocument]:
        rows = await self.session.execute(
            select(EventDocument)
            .where(EventDocument.event_id == event_id)
            .order_by(EventDocument.uploaded_at.desc(), EventDocument.id.desc())
        )
        return list(rows.scalars().all())

    async def document(self, document_id: int) -> EventDocument | None:
        return await self.session.get(EventDocument, document_id)

    # ------------------------------------------------------------------ writes
    def add(self, event: Event) -> Event:
        self.session.add(event)
        return event

    async def delete(self, event: Event) -> None:
        await self.session.delete(event)
