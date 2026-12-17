"""Тест на профориентацию для абитуриентов — тот же, что на стенде приёмной комиссии.

Три шага: форма обучения, направления (несколько), экзамены (несколько, только для
бакалавриата и специалитета). Отбор программ повторяет `store.js` стенда, программы —
его же данные (`src/resources/entrant_programs.json`, выгружает
`v408-stand/scripts/export_bot_programs.py`).

Ответы целиком лежат в payload кнопок, а не в состоянии разговора: выбор направлений —
битовая маска, экзаменов — тоже. Поэтому тест переживает перезапуск сервиса и истечение
кэша, а кнопки старого сообщения продолжают работать.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

LEVEL_BACHELOR = "b"
LEVEL_MASTER = "m"

LEVEL_LABELS = {
    LEVEL_BACHELOR: "Бакалавриат и специалитет",
    LEVEL_MASTER: "Магистратура",
}
_LEVEL_TYPES = {
    LEVEL_BACHELOR: {"Бакалавриат", "Специалитет"},
    LEVEL_MASTER: {"Магистратура"},
}

DIRECTIONS = (
    "IT-направление",
    "Радиоэлектроника",
    "Инженерное направление",
    "Творческое направление",
)

_PROGRAMS_PATH = Path(__file__).resolve().parents[1] / "resources" / "entrant_programs.json"


@lru_cache(maxsize=1)
def programs() -> tuple[dict[str, Any], ...]:
    with _PROGRAMS_PATH.open(encoding="utf-8") as file:
        return tuple(json.load(file))


def _bits(mask: int, size: int) -> list[int]:
    return [index for index in range(size) if mask & (1 << index)]


@dataclass(frozen=True)
class CareerAnswers:
    level: str
    direction_mask: int = 0
    exam_mask: int = 0

    @property
    def directions(self) -> list[str]:
        return [DIRECTIONS[i] for i in _bits(self.direction_mask, len(DIRECTIONS))]

    def _by_level_and_direction(self) -> list[dict[str, Any]]:
        types = _LEVEL_TYPES.get(self.level, set())
        result = [p for p in programs() if p["type"] in types]
        chosen = set(self.directions)
        if chosen:
            result = [p for p in result if chosen.intersection(p["directions"])]
        return result

    def exam_options(self) -> list[str]:
        """Экзамены третьего шага: из программ, подходящих по первым двум ответам."""
        names: list[str] = []
        for program in self._by_level_and_direction():
            for group in program["exams"]:
                for exam in group:
                    if exam not in names:
                        names.append(exam)
        return names

    @property
    def exams(self) -> list[str]:
        options = self.exam_options()
        return [options[i] for i in _bits(self.exam_mask, len(options))]

    def results(self) -> list[dict[str, Any]]:
        """Подходит программа, среди экзаменов которой есть хотя бы один выбранный."""
        result = self._by_level_and_direction()
        exams = set(self.exams)
        if exams and self.level == LEVEL_BACHELOR:
            result = [
                p for p in result if any(exams.intersection(g) for g in p["exams"])
            ]
        return result
