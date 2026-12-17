from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Role
from src.infrastructure.cache import (
    ACTION_LOGS_NAMESPACE,
    EMPLOYEES_NAMESPACE,
    ROLES_NAMESPACE,
    invalidate_cache_namespaces,
)
from src.repositories.action_log_repository import ActionLogRepository
from src.repositories.employee_repository import EmployeeRepository
from src.repositories.role_repository import RoleRepository
from src.services.action_log_service import ActionLogService


class AdminMaintenanceService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.employee_repo = EmployeeRepository(session)
        self.role_repo = RoleRepository(session)
        self.action_log_service = ActionLogService(ActionLogRepository(session))

    async def _log_action(
        self,
        *,
        actor_name: str,
        action: str,
        entity_type: str,
        entity_id: int | None,
        summary: str,
        details_json: dict[str, Any] | None = None,
    ) -> None:
        await self.action_log_service.record(
            actor_type="admin",
            actor_id=None,
            actor_name=actor_name,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            summary=summary,
            details_json=details_json or {},
        )

    async def create_employee(
        self,
        *,
        actor_name: str = "",
        full_name: str,
        max_user_id: int,
        surname: str = "",
        first_name: str = "",
        patronymic: str = "",
        role_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        assigned_roles: list[Role] = []
        emp = await self.employee_repo.create(
            max_user_id=max_user_id,
            full_name=full_name,
            surname=surname,
            first_name=first_name,
            patronymic=patronymic,
        )
        if role_ids:
            result = await self.session.scalars(
                select(Role).filter(Role.id.in_(role_ids))
            )
            assigned_roles = list(result)
        await self.employee_repo.sync_roles(emp, assigned_roles)
        await self._log_action(
            actor_name=actor_name,
            action="create",
            entity_type="employee",
            entity_id=emp.id,
            summary=f"Создан сотрудник {emp.full_name}",
            details_json={
                "full_name": emp.full_name,
                "max_user_id": emp.max_user_id,
                "role_ids": [role.id for role in assigned_roles],
            },
        )
        await self.session.commit()
        await invalidate_cache_namespaces(EMPLOYEES_NAMESPACE, ACTION_LOGS_NAMESPACE)
        return {
            "id": emp.id,
            "max_user_id": emp.max_user_id,
            "full_name": emp.full_name,
        }

    async def list_employees(
        self, search: str, limit: int, offset: int, role_id: int | None = None
    ) -> dict[str, Any]:
        if role_id is not None:
            items = await self.employee_repo.list_by_role(
                role_id, limit=limit, offset=offset
            )
            total = await self.employee_repo.count_by_role(role_id)
        elif search:
            items = await self.employee_repo.search(search, limit=limit)
            total = await self.employee_repo.count()
        else:
            items = await self.employee_repo.list(limit=limit, offset=offset)
            total = await self.employee_repo.count()
        return {
            "items": [
                {
                    "id": e.id,
                    "max_user_id": e.max_user_id,
                    "full_name": e.full_name,
                    "surname": e.surname,
                    "first_name": e.first_name,
                    "patronymic": e.patronymic,
                    "roles": [{"id": r.id, "name": r.name} for r in e.roles],
                }
                for e in items
            ],
            "total": total,
        }

    async def get_employee(self, employee_id: int) -> dict[str, Any] | None:
        e = await self.employee_repo.get_by_id(employee_id)
        if not e:
            return None
        return {
            "id": e.id,
            "max_user_id": e.max_user_id,
            "full_name": e.full_name,
            "surname": e.surname,
            "first_name": e.first_name,
            "patronymic": e.patronymic,
            "roles": [{"id": r.id, "name": r.name} for r in e.roles],
        }

    async def update_employee(
        self,
        employee_id: int,
        *,
        actor_name: str = "",
        full_name: str | None = None,
        surname: str | None = None,
        first_name: str | None = None,
        patronymic: str | None = None,
        max_user_id: int | None = None,
        role_ids: list[int] | None = None,
    ) -> bool:
        e = await self.employee_repo.get_by_id(employee_id)
        if not e:
            return False
        assigned_roles: list[Role] = list(e.roles)
        kwargs = {}
        if full_name is not None:
            kwargs["full_name"] = full_name
        if surname is not None:
            kwargs["surname"] = surname
        if first_name is not None:
            kwargs["first_name"] = first_name
        if patronymic is not None:
            kwargs["patronymic"] = patronymic
        if max_user_id is not None:
            kwargs["max_user_id"] = max_user_id
        if kwargs:
            await self.employee_repo.update(e, **kwargs)
        if role_ids is not None:
            result = await self.session.scalars(
                select(Role).filter(Role.id.in_(role_ids))
            )
            assigned_roles = list(result)
            await self.employee_repo.sync_roles(e, assigned_roles)
        await self._log_action(
            actor_name=actor_name,
            action="update",
            entity_type="employee",
            entity_id=e.id,
            summary=f"Обновлён сотрудник {e.full_name}",
            details_json={
                "employee_id": e.id,
                "full_name": e.full_name,
                "max_user_id": e.max_user_id,
                "role_ids": [role.id for role in assigned_roles],
            },
        )
        await self.session.commit()
        await invalidate_cache_namespaces(EMPLOYEES_NAMESPACE, ACTION_LOGS_NAMESPACE)
        return True

    async def delete_employee(self, employee_id: int, *, actor_name: str = "") -> bool:
        e = await self.employee_repo.get_by_id(employee_id)
        if not e:
            return False
        await self._log_action(
            actor_name=actor_name,
            action="delete",
            entity_type="employee",
            entity_id=e.id,
            summary=f"Удалён сотрудник {e.full_name}",
            details_json={"full_name": e.full_name, "max_user_id": e.max_user_id},
        )
        await self.employee_repo.delete(e)
        await self.session.commit()
        await invalidate_cache_namespaces(EMPLOYEES_NAMESPACE, ACTION_LOGS_NAMESPACE)
        return True

    async def list_roles(self) -> dict[str, Any]:
        items = await self.role_repo.list()
        return {
            "items": [
                {"id": r.id, "name": r.name, "employee_count": len(r.employees)}
                for r in items
            ]
        }

    async def create_role(self, name: str, *, actor_name: str = "") -> dict[str, Any]:
        existing = await self.role_repo.get_by_name(name)
        if existing:
            return {"error": "Такая роль уже существует"}
        role = await self.role_repo.create(name=name)
        await self._log_action(
            actor_name=actor_name,
            action="create",
            entity_type="role",
            entity_id=role.id,
            summary=f"Создана роль {role.name}",
            details_json={"name": role.name},
        )
        await self.session.commit()
        await invalidate_cache_namespaces(ROLES_NAMESPACE, ACTION_LOGS_NAMESPACE)
        return {"id": role.id, "name": role.name}

    async def update_role(
        self, role_id: int, *, name: str, actor_name: str = ""
    ) -> bool:
        role = await self.role_repo.get_by_id(role_id)
        if not role:
            return False
        await self.role_repo.update(role, name=name)
        await self._log_action(
            actor_name=actor_name,
            action="update",
            entity_type="role",
            entity_id=role.id,
            summary=f"Переименована роль {role.name}",
            details_json={"name": role.name},
        )
        await self.session.commit()
        await invalidate_cache_namespaces(ROLES_NAMESPACE, ACTION_LOGS_NAMESPACE)
        return True

    async def delete_role(self, role_id: int, *, actor_name: str = "") -> bool:
        role = await self.role_repo.get_by_id(role_id)
        if not role:
            return False
        await self._log_action(
            actor_name=actor_name,
            action="delete",
            entity_type="role",
            entity_id=role.id,
            summary=f"Удалена роль {role.name}",
            details_json={"name": role.name},
        )
        await self.role_repo.delete(role)
        await self.session.commit()
        await invalidate_cache_namespaces(ROLES_NAMESPACE, ACTION_LOGS_NAMESPACE)
        return True
