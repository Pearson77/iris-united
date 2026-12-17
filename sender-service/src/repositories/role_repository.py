from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.db.models import Role


class RoleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(self) -> list[Role]:
        result = await self.session.scalars(
            select(Role).options(selectinload(Role.employees)).order_by(Role.name)
        )
        return list(result)

    async def get_by_id(self, role_id: int) -> Role | None:
        result = await self.session.scalars(
            select(Role)
            .options(selectinload(Role.employees))
            .filter(Role.id == role_id)
        )
        return result.first()

    async def get_by_name(self, name: str) -> Role | None:
        result = await self.session.scalars(
            select(Role).options(selectinload(Role.employees)).filter(Role.name == name)
        )
        return result.first()

    async def get_or_create(self, name: str) -> Role:
        role = await self.get_by_name(name)
        if not role:
            role = Role(name=name)
            self.session.add(role)
            await self.session.flush()
        return role

    async def create(self, name: str) -> Role:
        role = Role(name=name)
        self.session.add(role)
        await self.session.flush()
        return role

    async def update(self, role: Role, **kwargs: Any) -> Role:
        for key, value in kwargs.items():
            setattr(role, key, value)
        await self.session.flush()
        return role

    async def delete(self, role: Role) -> None:
        await self.session.delete(role)
        await self.session.flush()
