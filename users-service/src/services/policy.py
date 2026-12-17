"""Проверяет разрешения пользователя с учётом области доступа к объекту."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from src.config import get_settings
from src.db.models import Profile
from src.permissions.catalog import (
    PERMISSION_BY_CODE,
    PERM_SYSTEM_ADMIN,
    SCOPE_CURATED,
    SCOPE_GLOBAL,
    SCOPE_OWN,
    SCOPE_SELF,
    SCOPE_UNIT,
    closure,
    widest_scope,
)
from src.repositories.profile_repository import ProfileRepository

# Общие имена ресурсов и действий исключают опечатки в проверках доступа.
RES_PROFILES = "profiles"
RES_ACCOUNTS = "accounts"
RES_PROFILE_AVATAR = "profiles.avatar"
RES_PROFILE_CONTACTS = "profiles.contacts"
RES_MEMBERSHIPS = "profiles.memberships"
RES_ROLES = "access.roles"
RES_ROLE_PERMISSIONS = "access.roles.permissions"
RES_SUBDIVISIONS = "structure.subdivisions"
RES_DIRECTIONS = "structure.directions"
RES_GROUPS = "structure.groups"
RES_BROADCASTS = "broadcasts"

ACT_VIEW = "view"
ACT_UPDATE = "update"
ACT_MANAGE = "manage"
ACT_ASSIGN = "assign"
ACT_CREATE = "create"

# Действия, которые меняют человека, а не просто показывают его. Только они
# упираются в ранг ролей: смотреть вышестоящего коллегу руководителю кафедры
# никто не запрещал, а править -- да.
WRITE_ACTIONS: frozenset[str] = frozenset({ACT_UPDATE, ACT_MANAGE, ACT_ASSIGN})


def personal_fields_hidden() -> bool:
    """Сообщает, действует ли временное сокрытие персональных данных.

    Пока оно включено, контакты, дата рождения и личный номер не только не
    отдаются наружу, но и не принимаются на запись: форма, которая больше не видит
    этих данных, иначе сохранила бы поверх них пустоту и стёрла бы их в БД
    безвозвратно. То же правило действует и на запись из бота -- одобрение заявки
    на регистрацию заводит профиль теми же полями.
    """
    return get_settings().hide_personal_fields


def profile_role_level(profile: Profile) -> int:
    """Возвращает ранг человека — уровень его старшей роли.

    `Role.level` уже задаёт порядок ролей (и по нему считается `highest_role`),
    поэтому отдельного поля ранга не заводим. Профиль без ролей — ранг 0: это
    заготовка, которую администратор ещё не наполнил, и запирать её от
    руководителя кафедры значило бы сделать нового сотрудника нередактируемым.
    """
    return max((role.level for role in profile.roles), default=0)


def profile_subdivision_ids(profile: Profile) -> set[int]:
    """Возвращает подразделения сотрудника или подразделение группы студента."""
    ids = set(profile.subdivision_ids)
    groups = ([link.study_group for link in profile.broadcast_enrollments]
              if getattr(profile, "broadcast_education_allowed", None) is True else [profile.study_group])
    for group in groups:
        if group is not None and group.effective_subdivision_id is not None:
            ids.add(group.effective_subdivision_id)
    return ids


@dataclass(slots=True)
class AuthorizationContext:
    """Хранит актуальные права пользователя и доступные ему объекты."""

    profile_id: int | None
    permissions: frozenset[str] = frozenset()
    subdivision_ids: frozenset[int] = frozenset()
    curated_group_ids: frozenset[int] = frozenset()
    is_active: bool = True
    # Ранг пользователя — уровень его старшей роли (`profile_role_level`).
    # Ограничивает правку чужих профилей в области подразделения.
    role_level: int = 0

    @property
    def is_system_admin(self) -> bool:
        return PERM_SYSTEM_ADMIN in self.permissions

    def has(self, code: str) -> bool:
        return code in self.permissions

    def has_any(self, *codes: str) -> bool:
        return bool(self.permissions.intersection(codes))

    def scope_for(self, resource: str, action: str) -> str | None:
        """Возвращает наиболее широкую область доступа к действию."""
        if not self.is_active:
            return None
        return widest_scope(self.permissions, resource, action)

    def is_global(self, resource: str, action: str) -> bool:
        return self.scope_for(resource, action) == SCOPE_GLOBAL

    def has_scope(self, resource: str, action: str, scope: str) -> bool:
        """Проверяет наличие права ровно с этой областью, а не самой широкой.

        Нужно там, где узкая область не поглощается широкой, а дополняет её:
        куратор чужой кафедры видит свою группу по `curated`, хотя его широкая
        область -- `unit` и по подразделению группа не проходит. Проверять надо
        именно наличие curated-права: у `manage` его в каталоге нет, поэтому
        управление курируемыми группами так не открывается.
        """
        if not self.is_active:
            return False
        for code in self.permissions:
            definition = PERMISSION_BY_CODE.get(code)
            if (
                definition is not None
                and definition.resource == resource
                and definition.action == action
                and definition.scope == scope
            ):
                return True
        return False

    def not_outranked_by(self, profile: Profile) -> bool:
        """Проверяет, что человек не старше по роли, чем сам пользователь.

        Равный ранг допустим: заведующие одной кафедры и её заместители ведут
        людей друг друга, и запирать их друг от друга никто не просил. Запрещено
        именно «снизу вверх» — правка вышестоящего.
        """
        return profile_role_level(profile) <= self.role_level

    def covers_subdivisions(self, ids: Iterable[int]) -> bool:
        """Проверяет доступ хотя бы к одному из подразделений."""
        return bool(self.subdivision_ids & set(ids))

    def contains_subdivisions(self, ids: Iterable[int]) -> bool:
        """Проверяет доступ ко всем указанным подразделениям."""
        return set(ids).issubset(self.subdivision_ids)

    def allows_profile(self, profile: Profile, resource: str, action: str) -> bool:
        """Проверяет разрешение на действие с профилем в доступной области."""
        scope = self.scope_for(resource, action)
        if scope is None:
            return False
        if scope == SCOPE_GLOBAL:
            return True
        if scope == SCOPE_UNIT:
            if not self.covers_subdivisions(profile_subdivision_ids(profile)):
                return False
            # Руководитель кафедры правит своих людей, но не вышестоящих: иначе
            # заведующий мог бы отредактировать директора, если тот числится на
            # его кафедре. Свой профиль под ранг не подпадает -- он всегда свой.
            if action in WRITE_ACTIONS and profile.id != self.profile_id:
                return self.not_outranked_by(profile)
            return True
        if scope == SCOPE_CURATED:
            groups=([r.study_group_id for r in profile.broadcast_enrollments]if profile.broadcast_education_allowed else [profile.study_group_id])
            return bool(set(groups)&set(self.curated_group_ids))
        if scope in (SCOPE_SELF, SCOPE_OWN):
            return self.profile_id is not None and profile.id == self.profile_id
        return False

    def allows_subdivision(
        self, subdivision_id: int | None, resource: str, action: str
    ) -> bool:
        """Проверяет доступ к подразделению."""
        scope = self.scope_for(resource, action)
        if scope is None:
            return False
        if scope == SCOPE_GLOBAL:
            return True
        if scope == SCOPE_UNIT:
            return subdivision_id is not None and subdivision_id in self.subdivision_ids
        return False

    def allows_group(
        self,
        subdivision_id: int | None,
        group_id: int | None,
        resource: str,
        action: str,
    ) -> bool:
        """Проверяет доступ к группе через подразделение или кураторство."""
        scope = self.scope_for(resource, action)
        if scope is None:
            return False
        if scope == SCOPE_GLOBAL:
            return True
        if scope == SCOPE_UNIT and subdivision_id in self.subdivision_ids:
            return True
        # Кураторство не поглощается подразделением: группу могут вести с чужой
        # кафедры, и широкая область `unit` до неё не дотягивается. Проверяем
        # наличие именно curated-права, а не самую широкую область, иначе
        # `manage.unit` открыл бы управление любой курируемой группой.
        if group_id is not None and group_id in self.curated_group_ids:
            return self.has_scope(resource, action, SCOPE_CURATED)
        return False

    def can_view_profile(self, profile: Profile) -> bool:
        if self.profile_id is not None and profile.id == self.profile_id:
            return True
        return self.allows_profile(profile, RES_PROFILES, ACT_VIEW)

    def can_update_profile(self, profile: Profile) -> bool:
        return self.allows_profile(profile, RES_PROFILES, ACT_UPDATE)

    def can_manage_account(self, profile: Profile) -> bool:
        return self.allows_profile(profile, RES_ACCOUNTS, ACT_MANAGE)

    def can_manage_memberships(self, profile: Profile) -> bool:
        return self.allows_profile(profile, RES_MEMBERSHIPS, ACT_MANAGE)

    def can_assign_roles(self, profile: Profile) -> bool:
        return self.allows_profile(profile, RES_ROLES, ACT_ASSIGN)

    def can_link_max_profile(self, profile: Profile) -> bool:
        """Проверяет право получить ссылку на профиль человека в MAX.

        Ссылка -- не переписка, а способ найти человека в мессенджере, поэтому
        она открыта не по `dialogs.*`: раздел «Диалоги» начинается с зам.
        заведующего, а ссылка нужна и куратору-преподавателю. Границу задаёт
        область обращения к людям -- `broadcasts.create`: по ней куратор
        достаёт своих студентов, руководитель кафедры -- её людей, учебная
        часть и дирекция -- институт.
        """
        scope = self.scope_for(RES_BROADCASTS, ACT_CREATE)
        if scope is None:
            return False
        if scope == SCOPE_GLOBAL:
            return True
        if scope == SCOPE_UNIT and self.covers_subdivisions(
            profile_subdivision_ids(profile)
        ):
            return True
        # Кураторство не поглощается подразделением: группу ведут и с чужой
        # кафедры. Отдельно на curated-право не смотрим -- у этой лестницы вся
        # нижняя ступень и есть кураторская, поэтому любая ненулевая область
        # своих студентов уже открывает. Так же считает и sender-service, где
        # запрос ссылки проверяется повторно.
        return (
            profile.study_group_id is not None
            and profile.study_group_id in self.curated_group_ids
        )

    @property
    def can_view_any_profile(self) -> bool:
        """Проверяет наличие доступа к справочнику профилей."""
        return self.scope_for(RES_PROFILES, ACT_VIEW) is not None

    @property
    def can_assign_roles_at_all(self) -> bool:
        return self.scope_for(RES_ROLES, ACT_ASSIGN) is not None

    @property
    def can_manage_memberships_at_all(self) -> bool:
        return self.scope_for(RES_MEMBERSHIPS, ACT_MANAGE) is not None


ANONYMOUS = AuthorizationContext(profile_id=None, is_active=False)


def build_context(
    permissions: Iterable[str],
    profile: Profile | None,
    *,
    profile_id: int | None = None,
) -> AuthorizationContext:
    """Формирует контекст авторизации из прав и профиля пользователя."""
    if profile is None:
        return AuthorizationContext(
            profile_id=profile_id,
            permissions=frozenset(closure(set(permissions))),
            is_active=profile_id is not None,
        )
    return AuthorizationContext(
        profile_id=profile.id,
        permissions=frozenset(closure(set(permissions))),
        subdivision_ids=frozenset(profile_subdivision_ids(profile)),
        curated_group_ids=frozenset(
            link.study_group_id for link in profile.curator_links
        ),
        is_active=profile.is_active,
        role_level=profile_role_level(profile),
    )


async def load_context(
    session: AsyncSession, profile_id: int | None
) -> AuthorizationContext:
    """Загружает актуальный контекст авторизации непосредственно из базы данных."""
    if profile_id is None:
        return ANONYMOUS
    from src.services.authorization_snapshot import authorization_snapshot
    from src.services.access_boundaries import DEPARTMENT_ROLES,GLOBAL_ROLES
    value=await authorization_snapshot(session,profile_id)
    departments=value['subdivision_ids']
    if set(value['role_codes'])&DEPARTMENT_ROLES and not (set(value['role_codes'])&GLOBAL_ROLES or 'system.admin'in value['permissions']):departments=value['managed_subdivision_ids']
    return AuthorizationContext(profile_id=profile_id,permissions=frozenset(closure(set(value['permissions']))),subdivision_ids=frozenset(departments),curated_group_ids=frozenset(value['curated_group_ids']),is_active=value['is_active'],role_level=value['role_level'])


@dataclass(slots=True)
class ScopeFilter:
    """Описывает ограничение списочного запроса областью пользователя."""

    everything: bool = False
    subdivision_ids: set[int] = field(default_factory=set)
    include_self: bool = True

    @property
    def is_empty(self) -> bool:
        return not self.everything and not self.subdivision_ids


def list_filter(
    context: AuthorizationContext, resource: str, action: str
) -> ScopeFilter | None:
    """Возвращает фильтр списка или `None` при отсутствии доступа."""
    scope = context.scope_for(resource, action)
    if scope is None:
        return None
    if scope == SCOPE_GLOBAL:
        return ScopeFilter(everything=True)
    if scope == SCOPE_UNIT:
        return ScopeFilter(subdivision_ids=set(context.subdivision_ids))
    return ScopeFilter()
