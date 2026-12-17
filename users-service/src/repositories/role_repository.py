from __future__ import annotations

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    ADMIN_ROLE,
    PERMISSIONS,
    ROLES,
    Account,
    Permission,
    Profile,
    ProfileRole,
    Role,
    RolePermission,
)
from src.permissions.catalog import PERM_SYSTEM_ADMIN


class LastAdminError(RuntimeError):
    pass


class RoleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # -- roles --------------------------------------------------------------------------
    async def list(self) -> list[Role]:
        result = await self.session.execute(
            select(Role).order_by(Role.level, Role.code)
        )
        return list(result.scalars().all())

    async def get_by_code(self, code: str) -> Role | None:
        result = await self.session.execute(select(Role).where(Role.code == code))
        return result.scalar_one_or_none()

    async def get_by_id(self, role_id: int) -> Role | None:
        result = await self.session.execute(select(Role).where(Role.id == role_id))
        return result.scalar_one_or_none()

    async def get_by_ids(self, role_ids: list[int]) -> list[Role]:
        if not role_ids:
            return []
        result = await self.session.execute(select(Role).where(Role.id.in_(role_ids)))
        return list(result.scalars().all())

    async def create(
        self,
        *,
        code: str,
        name: str,
        description: str = "",
        level: int = 0,
        is_system: bool = False,
    ) -> Role:
        role = Role(
            code=code,
            name=name,
            description=description,
            level=level,
            is_system=is_system,
        )
        self.session.add(role)
        await self.session.flush()

        await self.session.refresh(role, attribute_names=["permission_links"])
        return role

    async def delete(self, role: Role) -> None:
        await self.session.delete(role)
        await self.session.flush()

    async def count_assignments(self, role_id: int) -> int:
        result = await self.session.execute(
            select(func.count())
            .select_from(ProfileRole)
            .where(ProfileRole.role_id == role_id)
        )
        return int(result.scalar_one())

    async def admin_role_ids(self) -> set[int]:
        result = await self.session.execute(
            select(RolePermission.role_id)
            .join(Permission, Permission.id == RolePermission.permission_id)
            .where(Permission.code == PERM_SYSTEM_ADMIN)
        )
        return {row[0] for row in result.all()}

    async def active_admin_profile_ids(
        self, *, exclude_profile_id: int | None = None
    ) -> set[int]:
        admin_roles = await self.admin_role_ids()
        if not admin_roles:
            return set()
        query = (
            select(Profile.id, Profile.denied_permissions)
            .join(ProfileRole, ProfileRole.profile_id == Profile.id)
            .join(Account, Account.profile_id == Profile.id)
            .where(
                ProfileRole.role_id.in_(admin_roles),
                Profile.is_active.is_(True),
                Account.is_active.is_(True),
            )
        )
        if exclude_profile_id is not None:
            query = query.where(Profile.id != exclude_profile_id)
        result = await self.session.execute(query)
        return {profile_id for profile_id, denied in result.all() if not denied}

    async def ensure_admin_remains(
        self, *, excluding_profile_id: int | None = None
    ) -> None:
        """Запрещает изменение, которое удалит последнего активного администратора."""
        current = await self.active_admin_profile_ids()
        if excluding_profile_id not in current:
            return
        if not (current - {excluding_profile_id}):
            raise LastAdminError(
                "Нельзя лишить систему последнего активного администратора"
            )

    async def list_permissions(self) -> list[Permission]:
        result = await self.session.execute(select(Permission).order_by(Permission.id))
        return list(result.scalars().all())

    async def get_permissions_by_ids(
        self, permission_ids: list[int]
    ) -> list[Permission]:
        if not permission_ids:
            return []
        result = await self.session.execute(
            select(Permission).where(Permission.id.in_(permission_ids))
        )
        return list(result.scalars().all())

    async def get_permissions_by_codes(self, codes: list[str]) -> list[Permission]:
        if not codes:
            return []
        result = await self.session.execute(
            select(Permission).where(Permission.code.in_(codes))
        )
        return list(result.scalars().all())

    async def set_role_permissions(self, role: Role, permission_ids: list[int]) -> None:
        """Заменяет набор разрешений роли."""
        await self.session.execute(
            delete(RolePermission).where(RolePermission.role_id == role.id)
        )
        await self.session.flush()
        for permission_id in dict.fromkeys(permission_ids):
            self.session.add(
                RolePermission(role_id=role.id, permission_id=permission_id)
            )
        await self.session.flush()
        await self.session.refresh(role, attribute_names=["permission_links"])

    async def set_role_permission_codes(
        self, role: Role, codes: list[str]
    ) -> list[str]:
        """Заменяет разрешения по кодам, сохраняя защищённое право `system.admin`."""
        requested = [code for code in dict.fromkeys(codes) if code != PERM_SYSTEM_ADMIN]
        rows = await self.get_permissions_by_codes(requested)
        by_code = {row.code: row for row in rows}
        missing = [code for code in requested if code not in by_code]
        if missing:
            raise ValueError(f"Неизвестные разрешения: {', '.join(sorted(missing))}")
        keep_wildcard = PERM_SYSTEM_ADMIN in role.permission_codes
        permission_ids = [by_code[code].id for code in requested]
        if keep_wildcard:
            wildcard = await self.get_permissions_by_codes([PERM_SYSTEM_ADMIN])
            permission_ids.extend(row.id for row in wildcard)
        await self.set_role_permissions(role, permission_ids)
        return sorted(role.permission_codes)

    async def _seed_permissions(self) -> dict[str, Permission]:
        # Каталог дополняется без удаления устаревших строк до отдельной миграции.
        perm_by_code: dict[str, Permission] = {
            p.code: p for p in await self.list_permissions()
        }
        for code, description in PERMISSIONS:
            existing = perm_by_code.get(code)
            if existing is None:
                perm = Permission(code=code, description=description)
                self.session.add(perm)
                perm_by_code[code] = perm
            elif existing.description != description:
                existing.description = description
        await self.session.flush()
        return perm_by_code

    async def _seed_roles(self) -> dict[str, Role]:
        # Метаданные встроенных ролей принадлежат seed; пользовательские роли не меняются.
        role_by_code: dict[str, Role] = {r.code: r for r in await self.list()}
        for code, name, description, level, _perms in ROLES:
            existing = role_by_code.get(code)
            if existing is None:
                role = Role(
                    code=code,
                    name=name,
                    description=description,
                    level=level,
                    is_system=True,
                )
                self.session.add(role)
                role_by_code[code] = role
            else:
                existing.name = name
                existing.description = description
                existing.level = level
                existing.is_system = True
        await self.session.flush()
        return role_by_code

    async def _seed_role_permissions(
        self,
        *,
        perm_by_code: dict[str, Permission],
        role_by_code: dict[str, Role],
    ) -> list[Role]:
        existing_links = await self.session.execute(select(RolePermission))
        have: set[tuple[int, int]] = {
            (rp.role_id, rp.permission_id) for rp in existing_links.scalars().all()
        }
        configured_roles = {role_id for role_id, _ in have}
        touched: list[Role] = []
        for code, _name, _desc, _level, perms in ROLES:
            role = role_by_code[code]
            if role.id in configured_roles and code != ADMIN_ROLE:
                continue
            for perm_code in perms:
                perm = perm_by_code[perm_code]
                if (role.id, perm.id) not in have:
                    self.session.add(
                        RolePermission(role_id=role.id, permission_id=perm.id)
                    )
                    have.add((role.id, perm.id))
                    touched.append(role)
        await self.session.flush()
        return list(dict.fromkeys(touched))

    # -- seeding ------------------------------------------------------------------------
    async def ensure_seed(self) -> None:
        """Идемпотентно создаёт каталог разрешений и встроенные роли."""
        perm_by_code = await self._seed_permissions()
        role_by_code = await self._seed_roles()
        touched = await self._seed_role_permissions(
            perm_by_code=perm_by_code, role_by_code=role_by_code
        )
        for role in touched:
            await self.session.refresh(role, attribute_names=["permission_links"])
