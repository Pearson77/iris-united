"""Какие сотрудники попадают в область просмотра или управления.

`None` -- область глобальная, ограничений нет. Множество -- только эти
профили. Для `unit` состав подразделений берётся у users-service на момент
запроса; недоступность users-service отклоняет запрос (закрытая проверка),
а не расширяет его.
"""

from __future__ import annotations

from fastapi import HTTPException, status

from src.authorization import SCOPE_GLOBAL, SCOPE_OWN, SCOPE_UNIT, ScienceContext
from src.services.users_client import UsersClient, UsersServiceError


async def profiles_in_scope(
    context: ScienceContext, scope: str, users: UsersClient | None, *, for_management: bool = False
) -> set[int] | None:
    if scope == SCOPE_GLOBAL:
        return None
    own = {context.actor_id} if context.actor_id is not None else set()
    if scope == SCOPE_OWN:
        return own
    if scope == SCOPE_UNIT:
        subdivision_ids = context.confirmation_subdivision_ids if for_management else context.subdivision_ids
        if not subdivision_ids:
            return own
        if users is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Справочник сотрудников недоступен",
            )
        try:
            staff = await users.list_staff(subdivision_ids=sorted(subdivision_ids))
        except UsersServiceError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Справочник сотрудников недоступен, попробуйте позже",
            ) from exc
        return own | {int(item["profile_id"]) for item in staff}
    return set()


def allows(profile_ids: set[int] | None, profile_id: int | None) -> bool:
    if profile_ids is None:
        return True
    return profile_id is not None and profile_id in profile_ids
