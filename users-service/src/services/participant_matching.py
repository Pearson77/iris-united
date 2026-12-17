"""Сопоставление строк «ФИО + группа» с профилями студентов.

Списки участников мероприятий заведующие приносят в своём виде: где-то полное
ФИО, где-то «Иванов И. И.», в группе то «ИКБО-01-24», то «икбо 01 24». Разбирать
это в events-service нечем -- профили живут здесь, -- поэтому матчинг делается
тут и отдаётся пачкой.

Главное правило: молча не угадывать. Неоднозначное возвращается как
`ambiguous` со списком кандидатов и разбирается человеком. Ошибка здесь стоит
дорого: сопоставив однофамильца, мы припишем участие не тому и испортим
«уникальных студентов института» так, что этого никто не заметит.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, load_only, raiseload

from src.db.models import Profile, StudyGroup
from src.repositories.profile_repository import (
    full_name_matches,
    normalize_full_name,
    rank_by_similarity,
)
from src.repositories.structure_repository import compact_group_title

MATCH_MATCHED = "matched"
MATCH_AMBIGUOUS = "ambiguous"
MATCH_NOT_FOUND = "not_found"

# Сколько кандидатов показываем человеку при неоднозначности. Больше пяти --
# это не выбор, а свалка: значит, строка написана так, что по ней вообще ничего
# не понять, и разбирать её надо не кнопкой.
CANDIDATE_LIMIT = 5


def participant_name(value):
    normalized=normalize_full_name(value)
    parts=normalized.replace('.',' ').split()
    if len(parts)>=2:
        initials=''.join(parts[1:])
        if len(initials)==2 and all(len(p)<=2 for p in parts[1:]):
            return parts[0]+' '+'. '.join(initials)+'.'
    return value


def name_matches(stored,typed):
    return full_name_matches(stored,participant_name(typed))


@dataclass(slots=True)
class ParticipantRow:
    full_name: str = ""
    group_title: str = ""
    # Порядковый номер строки в файле — возвращается как есть, чтобы
    # events-service показал разбор в том же порядке, что и исходный список.
    row_number: int = 0


@dataclass(slots=True)
class ParticipantMatch:
    row: ParticipantRow
    match_status: str = MATCH_NOT_FOUND
    profile_id: int | None = None
    full_name: str = ""
    study_group_id: int | None = None
    study_group_title: str = ""
    candidates: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "row_number": self.row.row_number,
            "full_name": self.full_name or self.row.full_name,
            "group_title": self.row.group_title,
            "match_status": self.match_status,
            "profile_id": self.profile_id,
            "study_group_id": self.study_group_id,
            "study_group_title": self.study_group_title or self.row.group_title,
            "candidates": self.candidates,
        }


def _candidate(profile: Profile) -> dict[str, Any]:
    group = profile.study_group
    return {
        "profile_id": profile.id,
        "full_name": profile.full_name,
        "study_group_id": profile.study_group_id,
        "study_group_title": group.title if group is not None else "",
    }


class ParticipantMatcher:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def match(self, rows: list[ParticipantRow]) -> list[ParticipantMatch]:
        if not rows:
            return []

        groups_by_key = await self._group_index()
        # Учебные группы, которые вообще встретились в списке. Только их состав
        # и загружаем: тянуть всех студентов института ради одного мероприятия
        # бессмысленно.
        wanted_group_ids: set[int] = set()
        resolved_groups: dict[int, StudyGroup | None] = {}
        for index, row in enumerate(rows):
            group = groups_by_key.get(compact_group_title(row.group_title))
            resolved_groups[index] = group
            if group is not None:
                wanted_group_ids.add(group.id)

        students_by_group = await self._students_by_group(sorted(wanted_group_ids))
        # Строки без опознанной группы ищем по всему составу — но строго, без
        # поправки на опечатки: без группы у нас нет ничего, что отличило бы
        # однофамильцев друг от друга.
        fallback_pool: list[Profile] | None = None
        # Most reports already carry canonical groups. Load the full directory
        # only if an exact in-group match fails, so a monthly export does not
        # materialize thousands of unrelated profiles for every event.

        results: list[ParticipantMatch] = []
        for index, row in enumerate(rows):
            group = resolved_groups[index]
            if group is not None:
                pool = students_by_group.get(group.id, [])
                # A real but stale/mistyped group must not hide an exact full-name
                # match in the authoritative directory. Resolve exact names before
                # considering fuzzy candidates within the supplied group.
                exact_in_group = [p for p in pool if name_matches(p.full_name, row.full_name)]
                if exact_in_group:
                    results.append(self._match_in_group(row, group, pool))
                    continue
                if fallback_pool is None:
                    fallback_pool=await self._all_students()
                global_exact = [p for p in fallback_pool if name_matches(p.full_name,row.full_name)]
                if global_exact:
                    results.append(self._match_without_group(row, global_exact))
                    continue
                result = self._match_in_group(row, group, pool)
                if result.match_status == MATCH_NOT_FOUND:
                    suggested = self._global_suggestions(row,fallback_pool)
                    if suggested.match_status == MATCH_AMBIGUOUS:
                        result = suggested
                results.append(result)
            else:
                if fallback_pool is None:
                    fallback_pool=await self._all_students()
                result=self._match_without_group(row, fallback_pool or [])
                results.append(self._global_suggestions(row,fallback_pool or []) if result.match_status==MATCH_NOT_FOUND else result)
        return results

    def _global_suggestions(self,row,pool):
        # A typo outside the stated group is a suggestion, never a silent guess.
        name=normalize_full_name(row.full_name)
        surname=name.split()[0] if name else ''
        candidates=[p for p in pool if normalize_full_name(p.full_name).split()[:1]==[surname]] if surname else []
        ranked=rank_by_similarity(candidates,row.full_name)
        return self._ambiguous(ParticipantMatch(row=row),ranked) if ranked else ParticipantMatch(row=row)

    # ---------------------------------------------------------------- matching
    def _match_in_group(
        self, row: ParticipantRow, group: StudyGroup, pool: list[Profile]
    ) -> ParticipantMatch:
        result = ParticipantMatch(
            row=row, study_group_id=group.id, study_group_title=group.title
        )
        if not normalize_full_name(row.full_name):
            return result

        exact = [p for p in pool if name_matches(p.full_name, row.full_name)]
        if len(exact) == 1:
            return self._matched(result, exact[0])
        if len(exact) > 1:
            return self._ambiguous(result, exact)

        # Опечатка в фамилии — обычное дело в списках, набранных руками. Внутри
        # одной группы поправка на неё безопасна: круг кандидатов мал и заведомо
        # состоит из людей, которые на мероприятии и правда могли быть.
        fuzzy = rank_by_similarity(pool, row.full_name)
        if len(fuzzy) == 1:
            return self._matched(result, fuzzy[0])
        if len(fuzzy) > 1:
            return self._ambiguous(result, fuzzy)
        return result

    def _match_without_group(
        self, row: ParticipantRow, pool: list[Profile]
    ) -> ParticipantMatch:
        result = ParticipantMatch(row=row)
        if not normalize_full_name(row.full_name):
            return result
        exact = [p for p in pool if name_matches(p.full_name, row.full_name)]
        if len(exact) == 1:
            profile = exact[0]
            result.study_group_id = profile.study_group_id
            result.study_group_title = (
                profile.study_group.title if profile.study_group is not None else ""
            )
            return self._matched(result, profile)
        if len(exact) > 1:
            return self._ambiguous(result, exact)
        return result

    @staticmethod
    def _matched(result: ParticipantMatch, profile: Profile) -> ParticipantMatch:
        result.match_status = MATCH_MATCHED
        result.profile_id = profile.id
        result.full_name = profile.full_name
        return result

    @staticmethod
    def _ambiguous(
        result: ParticipantMatch, profiles: list[Profile]
    ) -> ParticipantMatch:
        result.match_status = MATCH_AMBIGUOUS
        result.candidates = [_candidate(p) for p in profiles[:CANDIDATE_LIMIT]]
        return result

    # ------------------------------------------------------------------- data
    async def _group_index(self) -> dict[str, StudyGroup]:
        result = await self.session.execute(select(StudyGroup).options(
            load_only(StudyGroup.id, StudyGroup.title), raiseload('*')))
        index: dict[str, StudyGroup] = {}
        for group in result.scalars().unique().all():
            key = compact_group_title(group.title)
            # Одинаковых сжатых названий быть не должно, но если они есть, то
            # опознавать по ним нельзя вовсе: пусть строка честно уйдёт в
            # «группа не найдена», а не прицепится к первой попавшейся.
            if key in index:
                index[key] = None  # type: ignore[assignment]
            else:
                index[key] = group
        return {key: group for key, group in index.items() if group is not None}

    async def _students_by_group(
        self, group_ids: list[int]
    ) -> dict[int, list[Profile]]:
        if not group_ids:
            return {}
        result = await self.session.execute(
            select(Profile)
            .options(load_only(Profile.id, Profile.full_name, Profile.study_group_id),
                joinedload(Profile.study_group).load_only(StudyGroup.id, StudyGroup.title), raiseload('*'))
            .where(Profile.study_group_id.in_(group_ids))
            .order_by(Profile.full_name, Profile.id)
        )
        by_group: dict[int, list[Profile]] = {}
        for profile in result.scalars().unique().all():
            by_group.setdefault(profile.study_group_id, []).append(profile)
        return by_group

    async def _all_students(self) -> list[Profile]:
        result = await self.session.execute(
            select(Profile)
            .options(load_only(Profile.id, Profile.full_name, Profile.study_group_id),
                joinedload(Profile.study_group).load_only(StudyGroup.id, StudyGroup.title), raiseload('*'))
            .where(Profile.study_group_id.is_not(None))
            .order_by(Profile.full_name, Profile.id)
        )
        return list(result.scalars().unique().all())
