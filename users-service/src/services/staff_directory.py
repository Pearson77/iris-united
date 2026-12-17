"""Справочник сотрудников для соседних сервисов.

Поиску научных статей (science-service) нужен весь штат целиком: найденную
во внешнем источнике работу он сопоставляет с людьми сам -- нечётко и с
транслитерацией, потому что OpenAlex и ORCID пишут авторов латиницей
(«Ivanov I. I.»). Точное сопоставление `match-staff` такую строку не узнает.
Второе назначение -- область `unit`: кто из сотрудников состоит в
подразделениях спрашивающего на момент запроса.

Сотрудник -- активный профиль хотя бы с одной ролью, кроме студенческих
(`student`, `student_curator`). Отдаются только ФИО и подразделения: ни
контактов, ни учётных данных справочнику не нужно.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    STUDENT_ROLE,
    Profile,
    ProfileRole,
    ProfileSubdivision,
    Role,
)

STUDENT_CURATOR_ROLE = "student_curator"
_STUDENT_ROLES = (STUDENT_ROLE, STUDENT_CURATOR_ROLE)


async def list_staff(
    session: AsyncSession,
    *,
    subdivision_ids: list[int] | None = None,
    profile_ids: list[int] | None = None,
) -> list[dict[str, Any]]:
    """Активные сотрудники, при необходимости -- только указанных подразделений.

    `subdivision_ids=[]` -- пустой ответ, а не весь штат: пустая область
    никогда не расширяется до глобальной.
    """
    if subdivision_ids is not None and not subdivision_ids:
        return []
    if profile_ids is not None and not profile_ids:
        return []

    staff_ids = (
        select(ProfileRole.profile_id)
        .join(Role, Role.id == ProfileRole.role_id)
        .where(Role.code.not_in(_STUDENT_ROLES))
    )
    query = (
        select(
            Profile.id,
            Profile.surname,
            Profile.first_name,
            Profile.patronymic,
            Profile.full_name,
        )
        .where(Profile.is_active.is_(True))
        .where(Profile.id.in_(staff_ids))
    )
    if subdivision_ids is not None:
        query = query.where(
            Profile.id.in_(
                select(ProfileSubdivision.profile_id).where(
                    ProfileSubdivision.subdivision_id.in_(subdivision_ids)
                )
            )
        )
    if profile_ids is not None:
        query = query.where(Profile.id.in_(profile_ids))
    people = (
        await session.execute(query.order_by(Profile.full_name, Profile.id))
    ).all()
    if not people:
        return []

    links = (
        await session.execute(
            select(ProfileSubdivision.profile_id, ProfileSubdivision.subdivision_id)
            .where(ProfileSubdivision.profile_id.in_([row.id for row in people]))
        )
    ).all()
    by_profile: dict[int, set[int]] = {}
    for link in links:
        by_profile.setdefault(link.profile_id, set()).add(link.subdivision_id)
    return [
        {
            "profile_id": row.id,
            "surname": row.surname,
            "first_name": row.first_name,
            "patronymic": row.patronymic,
            "full_name": row.full_name,
            "subdivision_ids": sorted(by_profile.get(row.id, ())),
        }
        for row in people
    ]
