"""Хранит заявки на регистрацию: их подаёт бот, а закрывает администратор.

Выборки здесь простые -- заявок на порядки меньше, чем сообщений, и области видимости
у них нет: решение доступно только глобальному праву, а до решения у заявки нет ни
подразделения, ни группы, по которым её можно было бы отнести к чьей-то зоне.
"""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    REGISTRATION_REQUEST_PENDING,
    RegistrationRequest,
)


class RegistrationRequestRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # -- чтение -----------------------------------------------------------------------

    @staticmethod
    def _apply_filters(query, *, status: str | None, search: str | None, channel: str | None):
        if status:
            query = query.where(RegistrationRequest.status == status)
        if channel:
            query = query.where(RegistrationRequest.channel == channel)
        if search:
            like = f"%{search.strip()}%"
            # Ищем и по тому, что ввёл человек, и по подписи в мессенджере: заявку
            # чаще всего разыскивают по имени из переписки, а не по введённому ФИО.
            query = query.where(
                or_(
                    RegistrationRequest.claimed_full_name.ilike(like),
                    RegistrationRequest.approved_full_name.ilike(like),
                    RegistrationRequest.messenger_name.ilike(like),
                    RegistrationRequest.group_query.ilike(like),
                    RegistrationRequest.study_group_title.ilike(like),
                )
            )
        return query

    async def list(
        self,
        *,
        status: str | None = None,
        search: str | None = None,
        channel: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[RegistrationRequest]:
        query = self._apply_filters(
            select(RegistrationRequest), status=status, search=search, channel=channel
        )
        # Ожидающие сверху и от старых к новым: разбирают их по очереди, а не по
        # свежести -- дольше всех ждёт тот, кто подал первым.
        query = query.order_by(
            RegistrationRequest.status != REGISTRATION_REQUEST_PENDING,
            RegistrationRequest.created_at.desc(),
            RegistrationRequest.id.desc(),
        )
        result = await self.session.execute(query.limit(limit).offset(offset))
        return list(result.scalars().all())

    async def count(
        self,
        *,
        status: str | None = None,
        search: str | None = None,
        channel: str | None = None,
    ) -> int:
        query = self._apply_filters(
            select(func.count(RegistrationRequest.id)),
            status=status,
            search=search,
            channel=channel,
        )
        return int((await self.session.execute(query)).scalar_one())

    async def pending_count(self) -> int:
        return await self.count(status=REGISTRATION_REQUEST_PENDING)

    async def get(self, request_id: int) -> RegistrationRequest | None:
        return await self.session.get(RegistrationRequest, int(request_id))

    async def lock(self, request_id: int) -> RegistrationRequest | None:
        """Берёт заявку под блокировку строки перед решением.

        Две вкладки админки одинаково нажмут «Одобрить», и без блокировки обе дошли
        бы до создания профиля. На sqlite (тесты) `with_for_update` игнорируется --
        там параллельных решений и не бывает.
        """
        result = await self.session.execute(
            select(RegistrationRequest)
            .where(RegistrationRequest.id == int(request_id))
            .with_for_update()
        )
        return result.scalars().one_or_none()

    async def active_for_messenger(
        self, channel: str, user_id: int
    ) -> RegistrationRequest | None:
        """Открытая заявка этого аккаунта, если она есть."""
        result = await self.session.execute(
            select(RegistrationRequest)
            .where(
                RegistrationRequest.channel == channel,
                RegistrationRequest.messenger_user_id == int(user_id),
                RegistrationRequest.status == REGISTRATION_REQUEST_PENDING,
            )
            .order_by(RegistrationRequest.id.desc())
        )
        return result.scalars().first()

    # -- запись -----------------------------------------------------------------------

    async def create(self, **kwargs: object) -> RegistrationRequest:
        request = RegistrationRequest(**kwargs)
        self.session.add(request)
        await self.session.flush()
        return request
