"""Права домена «Наука» и область видимости запроса.

Решение принимает сам сервис: шлюз только доказывает, кто пришёл, и
подставляет `X-User-Id` и `X-User-Permissions` (уже раскрытые по `implies`).
Подразделения профиля шлюз не знает, поэтому область `unit` достраивается
запросом к users-service (`/internal/profiles/{id}/authorization`) -- так же,
как в events-service и sender-service.

Области:
- `own` -- свои статьи и свои найденные статьи;
- `unit` -- статьи сотрудников подразделений, где человек состоит сейчас;
- `global` -- весь институт.
Пустая область `unit` (нет членства) пуста, а не глобальна.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from fastapi import HTTPException, Request, status

PERM_SYSTEM_ADMIN = "system.admin"
PERM_SEARCH_GLOBAL = "science.publications.search.global"

PERM_MANAGE_OWN = "science.publications.manage.own"
PERM_VIEW_UNIT = "science.publications.view.unit"
PERM_MANAGE_UNIT = "science.publications.manage.unit"
PERM_VIEW_GLOBAL = "science.publications.view.global"
PERM_MANAGE_GLOBAL = "science.publications.manage.global"

SECTION_CODES: frozenset[str] = frozenset(
    {
        PERM_MANAGE_OWN,
        PERM_VIEW_UNIT,
        PERM_MANAGE_UNIT,
        PERM_VIEW_GLOBAL,
        PERM_MANAGE_GLOBAL,
        PERM_SYSTEM_ADMIN,
        PERM_SEARCH_GLOBAL,
    }
)

SCOPE_NONE = ""
SCOPE_OWN = "own"
SCOPE_UNIT = "unit"
SCOPE_GLOBAL = "global"


def permissions_from_request(request: Request) -> set[str]:
    raw = request.headers.get("x-user-permissions", "")
    return {code.strip() for code in raw.split(",") if code.strip()}


def actor_id_from_request(request: Request) -> int | None:
    raw = request.headers.get("x-user-id")
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def actor_name_from_request(request: Request) -> str:
    return request.headers.get("x-user-name", "")


@dataclass(slots=True)
class ScienceContext:
    actor_id: int | None = None
    actor_name: str = ""
    actor_full_name: str = ""
    permissions: set[str] = field(default_factory=set)
    subdivision_ids: set[int] = field(default_factory=set)
    role_codes: set[str] = field(default_factory=set)
    confirmation_subdivision_ids: set[int] = field(default_factory=set)

    @property
    def is_director(self) -> bool:
        # Old science.manage.global was also granted to the academic office.
        # A domain permission alone must not recreate institute-wide authority.
        return bool(self.role_codes & {"director", "deputy_director"})

    @property
    def is_system_admin(self) -> bool:
        return PERM_SYSTEM_ADMIN in self.permissions

    def has(self, *codes: str) -> bool:
        return self.is_system_admin or bool(self.permissions.intersection(codes))

    @property
    def can_reach_section(self) -> bool:
        return bool(self.permissions & SECTION_CODES)

    @property
    def has_own(self) -> bool:
        """Свои статьи: вести их может любой, кому открыт раздел."""
        return self.actor_id is not None and self.can_reach_section

    @property
    def view_scope(self) -> str:
        if self.is_system_admin or (self.is_director and self.has(PERM_VIEW_GLOBAL, PERM_MANAGE_GLOBAL)):
            return SCOPE_GLOBAL
        if self.subdivision_ids and self.has_own:
            return SCOPE_UNIT
        return SCOPE_OWN if self.has_own else SCOPE_NONE

    @property
    def manage_scope(self) -> str:
        if self.is_system_admin or (self.is_director and self.has(PERM_MANAGE_GLOBAL)):
            return SCOPE_GLOBAL
        if self.confirmation_subdivision_ids and self.has_own:
            return SCOPE_UNIT
        return SCOPE_OWN if self.has_own else SCOPE_NONE

    @property
    def confirmation_scope(self) -> str:
        if self.is_system_admin or (self.is_director and self.has(PERM_MANAGE_GLOBAL)):
            return SCOPE_GLOBAL
        if self.confirmation_subdivision_ids and self.has_own:
            return SCOPE_UNIT
        return SCOPE_NONE

    @property
    def can_view_all(self) -> bool:
        """«Все статьи» и все найденные статьи своей области."""
        return self.view_scope in (SCOPE_UNIT, SCOPE_GLOBAL)

    @property
    def can_run_search(self) -> bool:
        """«Поиск статей» -- запуск воркера по институту."""
        return self.manage_scope == SCOPE_GLOBAL and self.has(PERM_SEARCH_GLOBAL) and (self.is_system_admin or self.is_director)

    @property
    def display_name(self) -> str:
        return (self.actor_full_name or self.actor_name).strip()


def require_section(context: ScienceContext) -> None:
    if not context.can_reach_section:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Раздел «Наука» вам недоступен",
        )


def require_own(context: ScienceContext) -> None:
    if not context.has_own:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Раздел «Наука» вам недоступен",
        )


def require_view_all(context: ScienceContext) -> None:
    if not context.can_view_all:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Все статьи доступны руководству подразделений и дирекции",
        )


def require_search(context: ScienceContext) -> None:
    if not context.can_run_search:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Поиск статей доступен только дирекции и администратору",
        )
