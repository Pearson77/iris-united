
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Profile
from src.services.auth_service import VerifiedIdentity
from src.services.policy import (
    ACT_ASSIGN,
    ACT_MANAGE,
    ACT_UPDATE,
    ACT_VIEW,
    RES_ACCOUNTS,
    RES_MEMBERSHIPS,
    RES_PROFILES,
    RES_ROLES,
    AuthorizationContext,
    build_context,
    load_context,
    profile_subdivision_ids,
)


target_subdivision_ids = profile_subdivision_ids


@dataclass(slots=True)
class ManagementScope:

    context: AuthorizationContext

    @property
    def can_manage(self) -> bool:
        return any(
            self.context.scope_for(resource, action) is not None
            for resource, action in (
                (RES_PROFILES, ACT_UPDATE),
                (RES_ACCOUNTS, ACT_MANAGE),
                (RES_MEMBERSHIPS, ACT_MANAGE),
                (RES_ROLES, ACT_ASSIGN),
            )
        )

    @property
    def all_subdivisions(self) -> bool:
        """Возвращает признак доступа ко всем подразделениям."""
        return (
            self.context.is_global(RES_PROFILES, ACT_UPDATE)
            or self.context.is_system_admin
        )

    @property
    def subdivision_ids(self) -> set[int]:
        """Возвращает идентификаторы подразделений."""
        return set(self.context.subdivision_ids)

    @property
    def can_manage_admin(self) -> bool:
        return self.context.is_system_admin

    def can_assign_subdivisions(self, ids: Iterable[int]) -> bool:
        scope = self.context.scope_for(RES_MEMBERSHIPS, ACT_MANAGE)
        if scope is None:
            return False
        if self.context.is_global(RES_MEMBERSHIPS, ACT_MANAGE):
            return True
        return self.context.contains_subdivisions(ids)

    def covers_subdivisions(self, ids: Iterable[int]) -> bool:
        """Проверяет охват указанных подразделений."""
        if self.all_subdivisions:
            return True
        return self.context.covers_subdivisions(ids)

    def can_manage_target(self, profile: Profile) -> bool:
        return self.context.can_update_profile(profile)

    def can_manage_account_of(self, profile: Profile) -> bool:
        return self.context.can_manage_account(profile)

    def can_assign_roles_to(self, profile: Profile) -> bool:
        return self.context.can_assign_roles(profile)

    def can_manage_memberships_of(self, profile: Profile) -> bool:
        return self.context.can_manage_memberships(profile)


def resolve_scope(
    identity: VerifiedIdentity, actor_profile: Profile | None
) -> ManagementScope:
    return ManagementScope(
        build_context(identity.permissions, actor_profile, profile_id=identity.user_id)
    )


async def load_scope(
    session: AsyncSession, identity: VerifiedIdentity
) -> ManagementScope:
    return ManagementScope(await load_context(session, identity.user_id))


@dataclass(slots=True)
class ViewScope:

    context: AuthorizationContext

    @property
    def all_subdivisions(self) -> bool:
        """Возвращает признак доступа ко всем подразделениям."""
        return self.context.is_global(RES_PROFILES, ACT_VIEW)

    @property
    def subdivision_ids(self) -> set[int]:
        """Возвращает идентификаторы подразделений."""
        if self.context.scope_for(RES_PROFILES, ACT_VIEW) is None:
            return set()
        return set(self.context.subdivision_ids)

    @property
    def self_profile_id(self) -> int | None:
        """Возвращает идентификатор текущего профиля."""
        return self.context.profile_id

    def can_view(self, profile: Profile) -> bool:
        return self.context.can_view_profile(profile)


def resolve_view_scope(
    identity: VerifiedIdentity, actor_profile: Profile | None
) -> ViewScope:
    return ViewScope(
        build_context(identity.permissions, actor_profile, profile_id=identity.user_id)
    )


async def load_view_scope(
    session: AsyncSession, identity: VerifiedIdentity
) -> ViewScope:
    return ViewScope(await load_context(session, identity.user_id))
