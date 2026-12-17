"""Права домена «Мероприятия» и область видимости запроса.

Решение принимает сам сервис: шлюз только доказывает, кто пришёл, и
подставляет `X-User-Id` и `X-User-Permissions`. Связи профиля с кафедрами
шлюз не знает, поэтому область `unit` достраивается запросом к users-service
(`/internal/profiles/{id}/authorization`) — так же, как это делает
sender-service.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from fastapi import HTTPException, Request, status

# --------------------------------------------------------------------------
# Коды прав
#
# Схема та же, что в каталоге users-service: домен.ресурс.действие.область.
# --------------------------------------------------------------------------

PERM_SYSTEM_ADMIN = "system.admin"

PERM_EVENTS_VIEW_OWN = "events.view.own"
PERM_EVENTS_VIEW_UNIT = "events.view.unit"
PERM_EVENTS_MANAGE_UNIT = "events.manage.unit"
PERM_EVENTS_VIEW_GLOBAL = "events.view.global"
PERM_EVENTS_MANAGE_GLOBAL = "events.manage.global"
PERM_EVENTS_PLAN_MANAGE_GLOBAL = "events.plan.manage.global"
PERM_EVENTS_REVIEW_GLOBAL = "events.review.global"
PERM_EVENTS_REPORTS_VIEW_GLOBAL = "events.reports.view.global"

# Любое из этих прав открывает раздел «Мероприятия» как таковой.
SECTION_CODES: frozenset[str] = frozenset(
    {
        PERM_EVENTS_VIEW_OWN,
        PERM_EVENTS_VIEW_UNIT,
        PERM_EVENTS_MANAGE_UNIT,
        PERM_EVENTS_VIEW_GLOBAL,
        PERM_EVENTS_MANAGE_GLOBAL,
        PERM_EVENTS_PLAN_MANAGE_GLOBAL,
        PERM_EVENTS_REVIEW_GLOBAL,
        PERM_EVENTS_REPORTS_VIEW_GLOBAL,
        PERM_SYSTEM_ADMIN,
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
class EventsContext:
    """Кто пришёл и что ему видно."""

    actor_id: int | None = None
    actor_name: str = ""
    # ФИО из users-service. `actor_name` -- логин из шлюза: он идёт в журнал,
    # а в карточке («загрузил», «принял») людям нужно ФИО.
    actor_full_name: str = ""
    permissions: set[str] = field(default_factory=set)
    # Кафедры, к которым человек привязан в users-service. Пусто у дирекции:
    # ей область `unit` не нужна, она работает глобально.
    subdivision_ids: set[int] = field(default_factory=set)

    # -- базовые проверки ---------------------------------------------------
    @property
    def is_system_admin(self) -> bool:
        return PERM_SYSTEM_ADMIN in self.permissions

    def has(self, *codes: str) -> bool:
        return bool(self.permissions.intersection(codes))

    @property
    def can_reach_section(self) -> bool:
        return bool(self.permissions & SECTION_CODES)

    # -- области ------------------------------------------------------------
    @property
    def view_scope(self) -> str:
        if self.is_system_admin:
            return SCOPE_GLOBAL
        if self.has(
            PERM_EVENTS_VIEW_GLOBAL,
            PERM_EVENTS_MANAGE_GLOBAL,
            PERM_EVENTS_PLAN_MANAGE_GLOBAL,
            PERM_EVENTS_REVIEW_GLOBAL,
            PERM_EVENTS_REPORTS_VIEW_GLOBAL,
        ):
            return SCOPE_GLOBAL
        if self.has(PERM_EVENTS_VIEW_UNIT, PERM_EVENTS_MANAGE_UNIT):
            return SCOPE_UNIT
        if self.has(PERM_EVENTS_VIEW_OWN):
            return SCOPE_OWN
        return SCOPE_NONE

    @property
    def manage_scope(self) -> str:
        if self.is_system_admin:
            return SCOPE_GLOBAL
        if self.has(PERM_EVENTS_MANAGE_GLOBAL):
            return SCOPE_GLOBAL
        if self.has(PERM_EVENTS_MANAGE_UNIT):
            return SCOPE_UNIT
        return SCOPE_NONE

    @property
    def display_name(self) -> str:
        return (self.actor_full_name or self.actor_name).strip()

    @property
    def can_manage_plan(self) -> bool:
        """Импорт плана и правка плановых полей — только дирекция."""
        return self.is_system_admin or self.has(PERM_EVENTS_PLAN_MANAGE_GLOBAL)

    @property
    def can_review(self) -> bool:
        """Принять мероприятие или вернуть на доработку."""
        return self.is_system_admin or self.has(PERM_EVENTS_REVIEW_GLOBAL)

    @property
    def can_view_reports(self) -> bool:
        return self.is_system_admin or self.has(PERM_EVENTS_REPORTS_VIEW_GLOBAL)

    # -- доступ к конкретному мероприятию -----------------------------------
    def _allows(
        self, scope: str, subdivision_id: int | None, responsible_profile_id: int | None, subdivision_ids=None
    ) -> bool:
        if scope == SCOPE_GLOBAL:
            return True
        if scope == SCOPE_UNIT:
            return bool(({subdivision_id} | set(subdivision_ids or [])) & self.subdivision_ids)
        if scope == SCOPE_OWN:
            return (
                self.actor_id is not None
                and responsible_profile_id == self.actor_id
            )
        return False

    def can_view_event(
        self, subdivision_id: int | None, responsible_profile_id: int | None = None, subdivision_ids=None
    ) -> bool:
        return self._allows(self.view_scope, subdivision_id, responsible_profile_id, subdivision_ids)

    def can_manage_event(
        self, subdivision_id: int | None, responsible_profile_id: int | None = None, subdivision_ids=None
    ) -> bool:
        return self._allows(self.manage_scope, subdivision_id, responsible_profile_id, subdivision_ids)


def require_section(context: EventsContext) -> None:
    if not context.can_reach_section:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Раздел «Мероприятия» вам недоступен",
        )


def require_manage(context: EventsContext) -> None:
    if context.manage_scope == SCOPE_NONE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недостаточно прав для изменения мероприятий",
        )


def require_plan_manage(context: EventsContext) -> None:
    if not context.can_manage_plan:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Управление планом мероприятий доступно только дирекции",
        )


def require_review(context: EventsContext) -> None:
    if not context.can_review:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Приёмка мероприятий доступна только дирекции",
        )


def require_reports(context: EventsContext) -> None:
    if not context.can_view_reports:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Сводные отчёты доступны только дирекции",
        )
