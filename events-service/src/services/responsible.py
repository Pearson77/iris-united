"""Ответственный за мероприятие: строка из плана -> профиль сотрудника.

В плане ответственный записан текстом («Иванов И.И.»), а в таблице он должен
быть ссылкой на профиль. Сопоставление делает users-service -- профили живут
там; здесь только решается, кого и когда спрашивать.

Спрашиваем лениво: при импорте плана, при правке ФИО и при показе списка тех
строк, у которых профиля ещё нет. Так подтягиваются и мероприятия, заведённые
до появления сопоставления, и сотрудники, которых завели в системе позже
плана. Найденный профиль сохраняется, и второй раз эту строку не спрашивают.
"""

from __future__ import annotations

import logging
import time
from typing import Iterable

from src.db.models import Event
from src.services.users_client import UsersServiceError

logger = logging.getLogger(__name__)

MATCH_MATCHED = "matched"

# Сколько не спрашивать повторно строку, которую не нашли. Без паузы каждая
# страница списка ходила бы в users-service за одними и теми же «Петров И.И.,
# Сидоров С.С.», которых в системе нет; с ней новый сотрудник подтянется в
# пределах этого окна.
MISS_TTL_SECONDS = 600

_misses: dict[tuple[str, int | None], float] = {}


def clear_miss_cache() -> None:
    _misses.clear()


def _key(event: Event) -> tuple[str, int | None]:
    return (" ".join(event.responsible_name.split()).casefold(), event.subdivision_id)


def forget_profile_if_renamed(event: Event, new_name: str) -> None:
    """Новое ФИО -- новый человек: старую привязку к профилю снимаем.

    Иначе после правки «Иванов» -> «Петров» ссылка и право вести мероприятие
    остались бы у Иванова.
    """
    if " ".join((new_name or "").split()) != " ".join((event.responsible_name or "").split()):
        event.responsible_profile_id = None


async def resolve_responsibles(
    events: Iterable[Event], users_client, *, force: bool = False
) -> dict[int, str]:
    """Привязывает ответственных без профиля к сотрудникам.

    Возвращает статус сопоставления по `id(event)` для тех, кого спрашивали:
    импорту плана он нужен, чтобы показать строку с вопросом. Недоступный
    users-service не ошибка: ФИО остаётся текстом, спросим в следующий раз.
    `force` -- спросить и тех, кого недавно не нашли (импорт плана).
    """
    if users_client is None:
        return {}
    now = time.monotonic()
    pending: list[Event] = []
    for event in events:
        if event.responsible_profile_id is not None or not event.responsible_name.strip():
            continue
        if not force and _misses.get(_key(event), 0.0) > now:
            continue
        pending.append(event)
    if not pending:
        return {}

    items = [
        {
            "full_name": event.responsible_name,
            "subdivision_id": event.subdivision_id,
            "key": str(index),
        }
        for index, event in enumerate(pending)
    ]
    try:
        matches = await users_client.match_staff(items)
    except UsersServiceError as exc:
        logger.warning("responsible matching is unavailable: %s", exc)
        return {}

    by_key = {str(match.get("key", "")): match for match in matches}
    statuses: dict[int, str] = {}
    for index, event in enumerate(pending):
        match = by_key.get(str(index)) or {}
        status = str(match.get("match_status") or "not_found")
        statuses[id(event)] = status
        profile_id = match.get("profile_id")
        if status == MATCH_MATCHED and profile_id:
            _misses.pop(_key(event), None)
            event.responsible_profile_id = int(profile_id)
            # ФИО из профиля, а не из плана: «доц. Иванов И.И.» становится
            # «Иванов Иван Иванович», и таблица сокращает его единообразно.
            canonical = str(match.get("full_name") or "").strip()
            if canonical:
                event.responsible_name = canonical[:255]
        else:
            _misses[_key(event)] = now + MISS_TTL_SECONDS
    return statuses
