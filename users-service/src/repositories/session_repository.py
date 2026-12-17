from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import AccessSession, RefreshSession


class SessionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_access(
        self,
        token: str,
        account_id: int,
        username: str,
        expires_at: datetime,
        *,
        sid: str | None = None,
    ) -> None:
        self.session.add(
            AccessSession(
                token=token,
                account_id=account_id,
                username=username,
                expires_at=expires_at,
                sid=sid,
            )
        )

    async def create_refresh(
        self,
        token: str,
        account_id: int,
        username: str,
        expires_at: datetime,
        *,
        sid: str | None = None,
        user_agent: str | None = None,
        ip: str | None = None,
        created_at: datetime | None = None,
        last_seen_at: datetime | None = None,
    ) -> None:
        self.session.add(
            RefreshSession(
                token=token,
                account_id=account_id,
                username=username,
                expires_at=expires_at,
                sid=sid,
                user_agent=user_agent,
                ip=ip,
                created_at=created_at,
                last_seen_at=last_seen_at,
            )
        )

    async def get_access(self, token: str) -> AccessSession | None:
        result = await self.session.execute(
            select(AccessSession).where(AccessSession.token == token)
        )
        return result.scalar_one_or_none()

    async def get_refresh(self, token: str) -> RefreshSession | None:
        result = await self.session.execute(
            select(RefreshSession).where(RefreshSession.token == token)
        )
        return result.scalar_one_or_none()

    async def delete_access(self, token: str) -> None:
        await self.session.execute(
            delete(AccessSession).where(AccessSession.token == token)
        )

    async def delete_refresh(self, token: str) -> None:
        await self.session.execute(
            delete(RefreshSession).where(RefreshSession.token == token)
        )

    async def delete_expired(self, now: datetime) -> int:
        access = await self.session.execute(
            delete(AccessSession).where(AccessSession.expires_at <= now)
        )
        refresh = await self.session.execute(
            delete(RefreshSession).where(RefreshSession.expires_at <= now)
        )
        return int(access.rowcount or 0) + int(refresh.rowcount or 0)

    async def list_access_for_account(self, account_id: int) -> list[AccessSession]:
        result = await self.session.execute(
            select(AccessSession)
            .where(AccessSession.account_id == account_id)
            .order_by(AccessSession.expires_at.desc())
        )
        return list(result.scalars().all())

    async def list_refresh_for_account(self, account_id: int) -> list[RefreshSession]:
        """Устройства, вошедшие под учётной записью, — новые сверху («мои сессии»).

        Строки, созданные до появления `created_at`, встают в конец: сортировка
        по нему в postgres кладёт NULL первыми, поэтому явный NULLS LAST.
        """
        result = await self.session.execute(
            select(RefreshSession)
            .where(RefreshSession.account_id == account_id)
            .order_by(
                RefreshSession.created_at.desc().nullslast(),
                RefreshSession.expires_at.desc(),
            )
        )
        return list(result.scalars().all())

    async def delete_device(self, account_id: int, sid: str) -> int:
        """Завершить сеанс одного устройства: и refresh-строку, и её access-пару.

        `account_id` в условии обязателен — `sid` приходит от клиента, и без него
        чужой идентификатор завершал бы чужую сессию.
        """
        removed = await self.session.execute(
            delete(RefreshSession).where(
                RefreshSession.account_id == account_id, RefreshSession.sid == sid
            )
        )
        await self.session.execute(
            delete(AccessSession).where(
                AccessSession.account_id == account_id, AccessSession.sid == sid
            )
        )
        return int(removed.rowcount or 0)

    async def delete_all_access_for_account(self, account_id: int) -> None:
        await self.session.execute(
            delete(AccessSession).where(AccessSession.account_id == account_id)
        )

    async def delete_access_for_account_except(
        self, account_id: int, keep_token: str | None
    ) -> int:
        query = delete(AccessSession).where(AccessSession.account_id == account_id)
        if keep_token:
            query = query.where(AccessSession.token != keep_token)
        result = await self.session.execute(query)
        return int(result.rowcount or 0)

    async def delete_all_refresh_for_account(self, account_id: int) -> None:
        await self.session.execute(
            delete(RefreshSession).where(RefreshSession.account_id == account_id)
        )

    async def delete_refresh_for_account_except(
        self, account_id: int, keep_token: str | None
    ) -> int:
        """Парная к `delete_access_for_account_except`, для той же операции «завершить
        остальные».

        Без неё «текущая вкладка остаётся авторизованной» держалось бы ровно до
        истечения access-токена: продлевать сессию было бы уже нечем.
        """
        query = delete(RefreshSession).where(RefreshSession.account_id == account_id)
        if keep_token:
            query = query.where(RefreshSession.token != keep_token)
        result = await self.session.execute(query)
        return int(result.rowcount or 0)
