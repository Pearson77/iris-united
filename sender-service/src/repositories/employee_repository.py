from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import set_committed_value

from src.db.models import Employee, employee_roles


class EmployeeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(self, limit: int = 100, offset: int = 0) -> list[Employee]:
        result = await self.session.scalars(
            select(Employee)
            .options(selectinload(Employee.roles))
            .order_by(Employee.full_name)
            .offset(offset)
            .limit(limit)
        )
        return list(result)

    async def get_by_id(self, employee_id: int) -> Employee | None:
        result = await self.session.scalars(
            select(Employee)
            .options(selectinload(Employee.roles))
            .filter(Employee.id == employee_id)
            .execution_options(populate_existing=True)
        )
        return result.first()

    async def get_by_max_user_id(self, max_user_id: int) -> Employee | None:
        result = await self.session.scalars(
            select(Employee)
            .options(selectinload(Employee.roles))
            .filter(Employee.max_user_id == max_user_id)
        )
        return result.first()

    async def create(self, **kwargs: Any) -> Employee:
        emp = Employee(**kwargs)
        self.session.add(emp)
        await self.session.flush()
        return emp

    async def update(self, employee: Employee, **kwargs: Any) -> Employee:
        for key, value in kwargs.items():
            setattr(employee, key, value)
        await self.session.flush()
        return employee

    async def sync_roles(self, employee: Employee, roles: list[Any]) -> Employee:
        await self.session.execute(
            delete(employee_roles).where(employee_roles.c.employee_id == employee.id)
        )
        if roles:
            await self.session.execute(
                insert(employee_roles),
                [{"employee_id": employee.id, "role_id": role.id} for role in roles],
            )
        set_committed_value(employee, "roles", list(roles))
        await self.session.flush()
        return employee

    async def delete(self, employee: Employee) -> None:
        await self.session.delete(employee)
        await self.session.flush()

    async def count(self) -> int:
        result = await self.session.scalar(select(func.count()).select_from(Employee))
        return int(result or 0)

    async def search(self, query: str, limit: int = 50) -> list[Employee]:
        like = f"%{query}%"
        result = await self.session.scalars(
            select(Employee)
            .options(selectinload(Employee.roles))
            .filter(Employee.full_name.ilike(like))
            .order_by(Employee.full_name)
            .limit(limit)
        )
        return list(result)

    async def list_by_role(
        self, role_id: int, limit: int = 1000, offset: int = 0
    ) -> list[Employee]:
        result = await self.session.scalars(
            select(Employee)
            .options(selectinload(Employee.roles))
            .join(employee_roles, Employee.id == employee_roles.c.employee_id)
            .filter(employee_roles.c.role_id == role_id)
            .order_by(Employee.full_name)
            .offset(offset)
            .limit(limit)
        )
        return list(result)

    async def count_by_role(self, role_id: int) -> int:
        result = await self.session.scalar(
            select(func.count())
            .select_from(Employee)
            .join(employee_roles, Employee.id == employee_roles.c.employee_id)
            .filter(employee_roles.c.role_id == role_id)
        )
        return int(result or 0)
