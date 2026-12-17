from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Account


class AccountRepository:

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(self) -> list[Account]:
        result = await self.session.execute(select(Account).order_by(Account.username))
        return list(result.scalars().all())

    async def get_by_id(self, account_id: int) -> Account | None:
        result = await self.session.execute(
            select(Account).where(Account.id == account_id)
        )
        return result.scalar_one_or_none()

    async def get_by_username(self, username: str) -> Account | None:
        result = await self.session.execute(
            select(Account).where(Account.username == username)
        )
        return result.scalar_one_or_none()

    async def get_by_profile_id(self, profile_id: int) -> Account | None:
        result = await self.session.execute(
            select(Account).where(Account.profile_id == profile_id)
        )
        return result.scalar_one_or_none()

    async def create(
        self,
        *,
        profile_id: int,
        username: str,
        password_hash: str,
        is_active: bool = True,
    ) -> Account:
        account = Account(
            profile_id=profile_id,
            username=username,
            password_hash=password_hash,
            is_active=is_active,
        )
        self.session.add(account)
        await self.session.flush()
        return account
