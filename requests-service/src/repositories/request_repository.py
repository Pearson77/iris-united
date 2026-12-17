from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import Select, String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Request


@dataclass(slots=True)
class RequestQuery:
    # None — все авторы (так смотрит рассматривающий), иначе только свои.
    author_profile_id: int | None = None
    status: str | None = None
    type: str | None = None
    # Виды, которые человек рассматривает; None — без ограничения.
    types: tuple[str, ...] | None = None
    author_kind: str | None = None
    recipients: set[str] | None = None
    departments: tuple[int, ...] = ()
    search: str = ""
    created_from: date | None = None
    created_to: date | None = None
    limit: int = 50
    offset: int = 0


def _day_start(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=timezone.utc)


class RequestRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, request_id: int) -> Request | None:
        return await self.session.get(Request, request_id)

    def _conditions(self, query: RequestQuery) -> list:
        conditions: list = []
        if query.author_profile_id is not None:
            conditions.append(Request.author_profile_id == query.author_profile_id)
        if query.recipients is not None:
            recipient = Request.payload["recipient"].as_string()
            conditions.append(or_(
                Request.type != "appeal",
                recipient.in_(query.recipients - {"department"}),
                (recipient == "department") & Request.payload["department_id"].as_integer().in_(
                    query.departments if "department" in query.recipients else ()
                ),
            ))
        if query.status:
            conditions.append(Request.status == query.status)
        if query.type:
            conditions.append(Request.type == query.type)
        if query.types is not None:
            conditions.append(Request.type.in_(query.types))
        if query.author_kind:
            conditions.append(Request.author_kind == query.author_kind)
        if query.created_from is not None:
            conditions.append(Request.created_at >= _day_start(query.created_from))
        if query.created_to is not None:
            conditions.append(
                Request.created_at < _day_start(query.created_to + timedelta(days=1))
            )
        search = query.search.strip()
        if search:
            # «42» и «№42» ищут заявку по номеру, остальное — по заголовку и автору.
            pattern = f"%{search.lstrip('№').strip()}%"
            conditions.append(
                or_(
                    Request.title.ilike(pattern),
                    Request.author_name.ilike(pattern),
                    cast(Request.id, String).ilike(pattern),
                )
            )
        return conditions

    def _select(self, query: RequestQuery) -> Select:
        return select(Request).where(*self._conditions(query))

    async def page(self, query: RequestQuery) -> tuple[list[Request], int]:
        base = self._select(query)
        total = await self.session.scalar(
            select(func.count()).select_from(base.subquery())
        )
        rows = await self.session.scalars(
            base.order_by(Request.created_at.desc(), Request.id.desc())
            .limit(query.limit)
            .offset(query.offset)
        )
        return list(rows), int(total or 0)

    async def status_counts(self, query: RequestQuery) -> dict[str, int]:
        """Счётчики по статусам в той же области, но без фильтра по статусу."""
        conditions = self._conditions(
            RequestQuery(
                author_profile_id=query.author_profile_id,
                type=query.type,
                types=query.types,
                recipients=query.recipients,
                departments=query.departments,
                author_kind=query.author_kind,
                search=query.search,
                created_from=query.created_from,
                created_to=query.created_to,
            )
        )
        rows = await self.session.execute(
            select(Request.status, func.count()).where(*conditions).group_by(Request.status)
        )
        return {status: int(count) for status, count in rows.all()}
