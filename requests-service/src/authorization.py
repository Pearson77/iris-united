"""Права домена «Заявки».

Решение принимает сам сервис: шлюз только доказывает, кто пришёл, и
подставляет `X-User-Id`, `X-User-Roles` и `X-User-Permissions`. Области у
домена две: своё (подать заявку и видеть свои) и всё (рассматривать любые).
Отдельный вид может открывать рассмотрение своим правом: заявки на обмен баллов
на призы решает тот, кто выдаёт призы, а не дирекция целиком.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from fastapi import HTTPException, Request, status

from src.db.models import AUTHOR_EMPLOYEE, AUTHOR_STUDENT
from src.request_types.appeal import REVIEWERS
from src.request_types.base import RequestType
from src.request_types.registry import REQUEST_TYPES, get_type, manage_permission_codes

# Схема та же, что в каталоге users-service: домен.ресурс.действие.область.
PERM_SYSTEM_ADMIN = "system.admin"
PERM_REQUESTS_CREATE_OWN = "requests.create.own"
PERM_REQUESTS_MANAGE_GLOBAL = "requests.manage.global"

SECTION_CODES: frozenset[str] = frozenset(
    {PERM_REQUESTS_CREATE_OWN, PERM_REQUESTS_MANAGE_GLOBAL, PERM_SYSTEM_ADMIN}
) | manage_permission_codes()

# Роли обучающихся. Всё остальное — сотрудники: преподаватель, кафедра, дирекция.
STUDENT_ROLES: frozenset[str] = frozenset({"student", "student_curator"})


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
class RequestsContext:
    """Кто пришёл и что ему можно."""

    actor_id: int | None = None
    # Логин из шлюза. Людям в карточке нужно ФИО — оно в `actor_full_name`.
    actor_name: str = ""
    actor_full_name: str = ""
    permissions: set[str] = field(default_factory=set)
    roles: set[str] = field(default_factory=set)
    departments: set[int] = field(default_factory=set)
    study_department: int | None = None

    @property
    def recipients(self) -> set[str]:
        return {key for key, roles in REVIEWERS.items() if self.roles & roles
                and (key != "department" or self.departments)}

    def can_review(self, request) -> bool:
        if request.type != "appeal" or self.is_system_admin:
            return self.can_manage_type(request.type)
        recipient = request.payload.get("recipient")
        return recipient in self.recipients and (
            recipient != "department" or request.payload.get("department_id") in self.departments
        )

    @property
    def is_system_admin(self) -> bool:
        return PERM_SYSTEM_ADMIN in self.permissions

    @property
    def can_reach_section(self) -> bool:
        return bool(self.permissions & SECTION_CODES)

    @property
    def can_create(self) -> bool:
        return self.is_system_admin or bool(
            self.permissions & {PERM_REQUESTS_CREATE_OWN, PERM_REQUESTS_MANAGE_GLOBAL}
        )

    @property
    def can_manage_all(self) -> bool:
        """Рассматривать заявки любого вида."""
        return self.is_system_admin or PERM_REQUESTS_MANAGE_GLOBAL in self.permissions

    def can_manage_type(self, request_type: RequestType | str | None) -> bool:
        code = request_type if isinstance(request_type, str) else getattr(request_type, "code", None)
        if code == "appeal":
            return self.is_system_admin or bool(self.recipients)
        if self.can_manage_all:
            return True
        if isinstance(request_type, str):
            request_type = get_type(request_type)
        return request_type is not None and bool(
            self.permissions & request_type.manage_permissions
        )

    def managed_types(self) -> tuple[str, ...] | None:
        """Виды, которые человек рассматривает; None — все."""
        if self.can_manage_all:
            return None
        return tuple(code for code, item in REQUEST_TYPES.items() if self.can_manage_type(item))

    @property
    def can_manage(self) -> bool:
        """Рассматривает ли человек хоть какие-то заявки."""
        return self.can_manage_all or bool(self.managed_types())

    def can_create_type(self, request_type: RequestType) -> bool:
        if request_type.code == "appeal" and not self.roles & STUDENT_ROLES:
            return False
        if not self.can_create:
            return False
        if not request_type.create_permission or self.is_system_admin:
            return True
        return request_type.create_permission in self.permissions

    @property
    def display_name(self) -> str:
        return (self.actor_full_name or self.actor_name).strip()

    @property
    def author_kind(self) -> str:
        if self.roles and self.roles <= STUDENT_ROLES:
            return AUTHOR_STUDENT
        return AUTHOR_EMPLOYEE

    def is_author(self, author_profile_id: int) -> bool:
        return self.actor_id is not None and self.actor_id == author_profile_id

    def can_view(self, author_profile_id: int, request_type: str) -> bool:
        return self.is_author(author_profile_id) or self.can_manage_type(request_type)


def require_section(context: RequestsContext) -> None:
    if not context.can_reach_section:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Раздел «Заявки» вам недоступен",
        )


def require_create(context: RequestsContext) -> None:
    if not context.can_create or context.actor_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недостаточно прав для подачи заявки",
        )


def require_manage(context: RequestsContext, request_type: str | None = None) -> None:
    allowed = (
        context.can_manage if request_type is None else context.can_manage_type(request_type)
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Рассматривать заявки может только дирекция или администратор",
        )
