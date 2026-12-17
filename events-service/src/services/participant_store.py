"""Список участников мероприятия из служебной записки.

Строки приходят из окна подтверждения: нейросеть прочитала таблицу, матчинг
users-service предложил профили, человек поправил. Здесь строки превращаются
в участников мероприятия — с теми же правилами, что были у импорта XLSX:
один профиль не числится дважды, а несопоставленные строки сохраняются
снимком ФИО и группы, чтобы их разобрали позже.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from src.db.models import (
    MATCH_MANUAL,
    MATCH_MATCHED,
    MATCH_NOT_FOUND,
    MATCH_STATUSES,
    EventParticipant,
)
from src.services.users_client import UsersServiceError

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ParticipantRow:
    """Строка списка: что видно в окне подтверждения."""

    row_number: int
    full_name: str
    group_title: str = ""
    # Профиль, выбранный человеком или найденный матчингом. Пусто — строку
    # нужно (пере)сопоставить.
    profile_id: int | None = None
    study_group_id: int | None = None
    # `matched` — профиль нашёл матчинг и человек его не менял; иначе —
    # `manual`.
    match_status: str = ""


def to_match_items(rows: list[ParticipantRow]) -> list[dict[str, Any]]:
    return [
        {
            "row_number": row.row_number,
            "full_name": row.full_name,
            "group_title": row.group_title,
        }
        for row in rows
    ]


async def match_rows(users_client, rows: list[ParticipantRow]) -> tuple[list[dict], bool]:
    """Матчинг строк пачкой. Возвращает ответы и признак, что сосед ответил.

    Без матчинга список всё равно сохраняется: ФИО и группа — факт из
    записки, и терять его из-за недоступного users-service нельзя.
    """
    if users_client is None or not rows:
        return [], False
    try:
        return await users_client.match_participants(to_match_items(rows)), True
    except UsersServiceError as exc:
        logger.warning("participant matching is unavailable: %s", exc)
        return [], False


def build_participants(
    rows: list[ParticipantRow], matches: list[dict[str, Any]], *, source: str
) -> tuple[list[EventParticipant], int]:
    """Участники из строк и ответов матчинга. Второе значение — отброшенные дубли."""
    by_row = {int(item.get("row_number", 0)): item for item in matches}

    participants: list[EventParticipant] = []
    seen_profiles: set[int] = set()
    duplicates = 0
    for row in rows:
        if row.profile_id is not None:
            # Профиль уже выбран в окне — повторно не сопоставляем.
            profile_id: int | None = int(row.profile_id)
            status = row.match_status if row.match_status in (MATCH_MATCHED, MATCH_MANUAL) else MATCH_MANUAL
            full_name = row.full_name
            group_id = row.study_group_id
            group_title = row.group_title
        else:
            match = by_row.get(row.row_number, {})
            profile_id = match.get("profile_id")
            status = str(match.get("match_status") or MATCH_NOT_FOUND)
            if status not in MATCH_STATUSES:
                status = MATCH_NOT_FOUND
            full_name = str(match.get("full_name") or row.full_name)
            group_id = match.get("study_group_id")
            group_title = str(match.get("study_group_title") or row.group_title)

        # В списках встречаются повторы, и без этого «уникальные студенты»
        # считались бы по строкам.
        if profile_id is not None:
            if profile_id in seen_profiles:
                duplicates += 1
                continue
            seen_profiles.add(profile_id)

        participants.append(
            EventParticipant(
                profile_id=profile_id,
                full_name=full_name.strip()[:512],
                study_group_id=group_id,
                study_group_title=group_title.strip()[:255],
                match_status=status,
                source=source,
                row_number=row.row_number,
            )
        )
    return participants, duplicates
