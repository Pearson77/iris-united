"""Сопоставление ФИО ответственного с профилем сотрудника.

В плане мероприятий ответственный записан строкой: «Иванов И.И.», «доц.
Иванов Иван Иванович», «Иванов Иван». Чтобы в таблице он стал ссылкой на
профиль, строку нужно превратить в `profile_id` -- а профили живут здесь.

Правило то же, что и у участников: молча не угадывать, и здесь оно строже.
Совпадение с ответственным даёт человеку право вести мероприятие (область
«своё»), поэтому поправки на опечатки нет вовсе: только точное ФИО или
фамилия с инициалами, и только если такой сотрудник один. Однофамильцев
различает кафедра мероприятия; не различила -- строка остаётся текстом.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import STUDENT_ROLE, Profile, ProfileRole, ProfileSubdivision, Role, StaffAppointment
from src.repositories.profile_repository import full_name_matches, normalize_full_name

MATCH_MATCHED = "matched"
MATCH_AMBIGUOUS = "ambiguous"
MATCH_NOT_FOUND = "not_found"


def strip_position(value: str) -> str:
    """Убирает должность и степень вокруг ФИО: «доц. Иванов И.И.» -> «Иванов И.И.».

    ФИО в плане всегда пишут с заглавной буквы, а «доц.», «ст. преп.»,
    «к.т.н.» -- со строчной. По этому признаку их и отрезаем, не заводя
    словарь должностей, который всё равно никогда не будет полным.
    """
    tokens = (value or "").replace(",", " ").split()
    while tokens and not tokens[0][:1].isupper():
        tokens.pop(0)
    while tokens and not tokens[-1][:1].isupper():
        tokens.pop()
    return " ".join(tokens)


@dataclass(slots=True)
class StaffRow:
    full_name: str = ""
    # Кафедра мероприятия: различает однофамильцев. Не фильтр -- сотрудник
    # другой кафедры тоже может быть ответственным, если он такой один.
    subdivision_id: int | None = None
    # Ключ строки возвращается как есть: вызывающий сопоставляет ответ со
    # своими записями по нему, а не по порядку.
    key: str = ""


@dataclass(slots=True)
class StaffCandidate:
    profile_id: int
    full_name: str
    subdivision_ids: frozenset[int]


class StaffMatcher:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def match(self, rows: list[StaffRow]) -> list[dict[str, Any]]:
        if not rows:
            return []
        pool = await self._staff()
        return [self._match_one(row, pool) for row in rows]

    @staticmethod
    def _match_one(row: StaffRow, pool: list[StaffCandidate]) -> dict[str, Any]:
        result: dict[str, Any] = {
            "key": row.key,
            "match_status": MATCH_NOT_FOUND,
            "profile_id": None,
            "full_name": "",
        }
        typed = strip_position(row.full_name)
        if not normalize_full_name(typed):
            return result

        found = [person for person in pool if full_name_matches(person.full_name, typed)]
        if len(found) > 1 and row.subdivision_id is not None:
            local = [p for p in found if row.subdivision_id in p.subdivision_ids]
            if local:
                found = local
        if len(found) == 1:
            result.update(
                match_status=MATCH_MATCHED,
                profile_id=found[0].profile_id,
                full_name=found[0].full_name,
            )
        elif found:
            result["match_status"] = MATCH_AMBIGUOUS
        return result

    async def _staff(self) -> list[StaffCandidate]:
        """Активные сотрудники: служебная роль -- любая, кроме `student`.

        Колонками, а не целыми профилями: у профиля полтора десятка связей
        с `selectin`, и тянуть их ради ФИО на весь штат незачем.
        """
        staff_ids = (
            select(ProfileRole.profile_id)
            .join(Role, Role.id == ProfileRole.role_id)
            .where(Role.code != STUDENT_ROLE)
        )
        people = (
            await self.session.execute(
                select(Profile.id, Profile.full_name)
                .where(Profile.is_active.is_(True))
                .where(Profile.id.in_(staff_ids))
                .order_by(Profile.full_name, Profile.id)
            )
        ).all()
        if not people:
            return []
        links = (
            await self.session.execute(
                select(ProfileSubdivision.profile_id, ProfileSubdivision.subdivision_id)
                .where(ProfileSubdivision.profile_id.in_([row.id for row in people]))
                .union(select(StaffAppointment.profile_id, StaffAppointment.subdivision_id)
                    .where(StaffAppointment.profile_id.in_([row.id for row in people])))
            )
        ).all()
        by_profile: dict[int, set[int]] = {}
        for link in links:
            by_profile.setdefault(link.profile_id, set()).add(link.subdivision_id)
        return [
            StaffCandidate(
                profile_id=row.id,
                full_name=row.full_name,
                subdivision_ids=frozenset(by_profile.get(row.id, ())),
            )
            for row in people
        ]
