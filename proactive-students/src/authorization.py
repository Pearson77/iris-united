"""Права домена «Инициативный студент».

Решение принимает сам сервис: шлюз только доказывает, кто пришёл, и
подставляет `X-User-Id`, `X-User-Roles` и `X-User-Permissions`.

* `proactive.view.own` — студент: свои баллы, подача достижений, рейтинг, каталог;
* `proactive.reports.view.global` — итоги семестра и категории для преподавателей;
* `proactive.achievements.review.global` — проверка достижений и ручные начисления;
* `proactive.prizes.issue.global` — выдача призов (решение по заявкам на обмен);
* `proactive.manage.global` — настройки раздела: каталог, категории, пороги,
  семестры и тарифы. Включает проверку и отчёты.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from fastapi import HTTPException, Request, status

PERM_SYSTEM_ADMIN = "system.admin"
PERM_VIEW_OWN = "proactive.view.own"
PERM_REPORTS = "proactive.reports.view.global"
PERM_REPORTS_UNIT = "proactive.reports.view.unit"
PERM_REVIEW = "proactive.achievements.review.global"
PERM_REVIEW_UNIT = "proactive.achievements.review.unit"
PERM_ISSUE = "proactive.prizes.issue.global"
PERM_MANAGE = "proactive.manage.global"

SECTION_CODES: frozenset[str] = frozenset(
    {PERM_VIEW_OWN, PERM_REPORTS_UNIT, PERM_REPORTS, PERM_REVIEW, PERM_REVIEW_UNIT, PERM_ISSUE, PERM_MANAGE, PERM_SYSTEM_ADMIN}
)


def _split(raw: str) -> set[str]:
    return {code.strip() for code in raw.split(",") if code.strip()}


def permissions_from_request(request: Request) -> set[str]:
    return _split(request.headers.get("x-user-permissions", ""))


def roles_from_request(request: Request) -> set[str]:
    return _split(request.headers.get("x-user-roles", ""))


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
class ProactiveContext:
    """Кто пришёл и что ему можно."""

    actor_id: int | None = None
    # Логин из шлюза. Людям нужно ФИО — оно в `actor_full_name`.
    actor_name: str = ""
    actor_full_name: str = ""
    permissions: set[str] = field(default_factory=set)
    roles: set[str] = field(default_factory=set)
    subdivision_ids: set[int] = field(default_factory=set)

    @property
    def is_system_admin(self) -> bool:
        return PERM_SYSTEM_ADMIN in self.permissions

    def _has(self, *codes: str) -> bool:
        return self.is_system_admin or bool(self.permissions & set(codes))

    @property
    def can_reach_section(self) -> bool:
        return bool(self.permissions & SECTION_CODES)

    @property
    def can_participate(self) -> bool:
        """Копить баллы и подавать достижения — это студенческое."""
        return PERM_VIEW_OWN in self.permissions

    @property
    def can_manage(self) -> bool:
        return self._has(PERM_MANAGE)

    @property
    def can_review(self) -> bool:
        return self.can_review_global or PERM_REVIEW_UNIT in self.permissions

    @property
    def can_review_global(self) -> bool:
        return self._has(PERM_REVIEW, PERM_MANAGE)

    @property
    def can_view_reports(self) -> bool:
        return self.can_view_reports_global or PERM_REPORTS_UNIT in self.permissions

    @property
    def can_view_reports_global(self) -> bool:
        return self._has(PERM_REPORTS, PERM_REVIEW, PERM_MANAGE)

    @property
    def can_issue(self) -> bool:
        return self._has(PERM_ISSUE, PERM_MANAGE)

    @property
    def display_name(self) -> str:
        return (self.actor_full_name or self.actor_name).strip()

    def capabilities(self) -> dict[str, bool]:
        return {
            "can_participate": self.can_participate,
            "can_review": self.can_review,
            "can_award_manually": self.can_review_global,
            "can_view_reports": self.can_view_reports,
            "can_issue": self.can_issue,
            "can_manage": self.can_manage,
        }


def _forbid(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def require_section(context: ProactiveContext) -> None:
    if not context.can_reach_section:
        raise _forbid("Раздел «Инициативный студент» вам недоступен")


def require_participant(context: ProactiveContext) -> None:
    if not context.can_participate or context.actor_id is None:
        raise _forbid("Баллы копят и подают достижения студенты")


def require_review(context: ProactiveContext) -> None:
    if not context.can_review:
        raise _forbid("Недостаточно прав для проверки достижений")


def require_reports(context: ProactiveContext) -> None:
    if not context.can_view_reports:
        raise _forbid("Недостаточно прав для просмотра итогов")


def require_manage(context: ProactiveContext) -> None:
    if not context.can_manage:
        raise _forbid("Настраивать раздел может только его администратор")
