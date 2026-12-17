"""Импорт плана мероприятий из XLSX.

Файл плана — живая таблица, которую ведут люди: колонки переставляют, шапку
переносят на третью строку, месяц пишут как придётся. Поэтому колонки ищутся по
названиям, а не по позициям, а всё, что не разобралось, возвращается человеку
списком, а не молча пропадает.

Импорт двухходовой: `dry-run` показывает, что получится, и ничего не пишет;
`apply` пишет. Разрушительную операцию над сотней строк нельзя делать вслепую.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any, Iterable

from openpyxl import load_workbook

from src.db.models import (
    DIRECTION_TITLES,
    DIRECTIONS,
    LEVEL_TITLES,
    LEVELS,
    Event,
)
from src.services.academic_year import academic_year_for, parse_period

# Как названы колонки в плане. Сопоставление по вхождению подстроки в
# нормализованный заголовок: «Целевая численность СТУДЕНТОВ, чел.» и «Целевая
# численность студентов» должны попасть в одну колонку.
COLUMN_HINTS: dict[str, tuple[str, ...]] = {
    "subdivision": ("кафедра", "подразделение", "организатор"),
    "title": ("название", "наименование", "мероприятие", "программа"),
    "direction": ("направленность",),
    "level": ("уровень",),
    "period": ("месяц", "период", "срок", "дата проведения"),
    "headcount": ("численность", "количество студентов", "охват"),
    "partner": ("партнер", "партнёр"),
    "venue": ("место",),
    "responsible": ("ответственн", "фио"),
}

# Порядок важен: «ответственный» ищется последним, иначе «ФИО ответственного»
# перехватило бы колонку «ФИО» участников, если она вдруг окажется в файле.
COLUMN_ORDER: tuple[str, ...] = (
    "subdivision",
    "title",
    "direction",
    "level",
    "period",
    "headcount",
    "partner",
    "venue",
    "responsible",
)

# Шапка редко бывает ниже: если её нет и здесь, файл не похож на план вовсе.
HEADER_SEARCH_ROWS = 10

_WS_RE = re.compile(r"\s+")


def _normalize(value: Any) -> str:
    if value is None:
        return ""
    return _WS_RE.sub(" ", str(value)).strip()


def _key(value: Any) -> str:
    return _normalize(value).casefold().replace("ё", "е")


def _match_code(raw: str, titles: dict[str, str], codes: tuple[str, ...]) -> str:
    """Русскую подпись — в код справочника, иначе пустая строка."""
    needle = _key(raw)
    if not needle:
        return ""
    if needle in {code.casefold() for code in codes}:
        return needle
    for code, title in titles.items():
        if needle == _key(title) or needle.startswith(_key(title)):
            return code
    return ""


def _parse_headcount(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    digits = re.sub(r"[^\d]", "", str(value))
    return int(digits) if digits else 0


@dataclass(slots=True)
class PlanRow:
    """Разобранная строка файла плана."""

    row_number: int
    title: str = ""
    subdivision_name: str = ""
    subdivision_id: int | None = None
    direction: str = ""
    level: str = ""
    period_text: str = ""
    planned_from: Any = None
    planned_to: Any = None
    target_headcount: int = 0
    industrial_partner: str = ""
    venue: str = ""
    responsible_name: str = ""
    academic_year: str = ""
    issues: list[str] = field(default_factory=list)

    @property
    def is_importable(self) -> bool:
        """Название — единственное, без чего строка не строка."""
        return bool(self.title)


@dataclass(slots=True)
class PlanImportResult:
    rows: list[PlanRow] = field(default_factory=list)
    created: int = 0
    updated: int = 0
    skipped: int = 0

    @property
    def total(self) -> int:
        return len(self.rows)

    @property
    def issues(self) -> list[dict[str, Any]]:
        """Строки, к которым есть вопросы, — в том же порядке, что и в файле."""
        return [
            {"row_number": row.row_number, "title": row.title, "issues": row.issues}
            for row in self.rows
            if row.issues
        ]


class PlanParseError(ValueError):
    pass


def _find_header(sheet) -> tuple[int, dict[str, int]]:
    """Находит строку шапки и раскладку колонок.

    Возвращает номер строки и отображение «поле → индекс колонки». Колонка,
    которой в файле нет, в отображение не попадает — значит, поле останется
    пустым, а не сдвинет соседние.
    """
    for row_index, row in enumerate(
        sheet.iter_rows(min_row=1, max_row=HEADER_SEARCH_ROWS, values_only=True), start=1
    ):
        headers = [_key(cell) for cell in row]
        if not any(headers):
            continue
        mapping: dict[str, int] = {}
        taken: set[int] = set()
        for field_name in COLUMN_ORDER:
            for column_index, header in enumerate(headers):
                if column_index in taken or not header:
                    continue
                if any(hint in header for hint in COLUMN_HINTS[field_name]):
                    mapping[field_name] = column_index
                    taken.add(column_index)
                    break
        # Название и кафедра — минимум, по которому шапку вообще можно опознать.
        if "title" in mapping and "subdivision" in mapping:
            return row_index, mapping
    raise PlanParseError(
        "Не удалось найти строку заголовков. Нужны как минимум колонки "
        "«Кафедра организатор» и «Название мероприятия»."
    )


def parse_plan(
    content: bytes,
    *,
    subdivisions: Iterable[dict[str, Any]] = (),
    default_academic_year: str = "",
) -> list[PlanRow]:
    """Разбирает файл плана, не заглядывая в базу мероприятий."""
    try:
        workbook = load_workbook(BytesIO(content), data_only=True, read_only=True)
    except Exception as exc:  # noqa: BLE001 — любой сбой openpyxl это «не тот файл»
        raise PlanParseError(f"Не удалось прочитать файл: {exc}") from exc

    sheet = workbook[workbook.sheetnames[0]]
    header_row, mapping = _find_header(sheet)

    # Кафедры сопоставляем по полному названию и по короткому коду.
    by_name: dict[str, int] = {}
    for item in subdivisions:
        subdivision_id = item.get("id")
        if subdivision_id is None:
            continue
        for candidate in (item.get("name"), item.get("short_name"), item.get("slug")):
            key = _key(candidate)
            if key:
                by_name.setdefault(key, int(subdivision_id))

    rows: list[PlanRow] = []
    for row_number, values in enumerate(
        sheet.iter_rows(min_row=header_row + 1, values_only=True), start=header_row + 1
    ):
        if not any(_normalize(value) for value in values):
            continue

        def cell(name: str) -> Any:
            index = mapping.get(name)
            if index is None or index >= len(values):
                return None
            return values[index]

        row = PlanRow(row_number=row_number)
        row.title = _normalize(cell("title"))
        row.subdivision_name = _normalize(cell("subdivision"))
        row.period_text = _normalize(cell("period"))
        row.industrial_partner = _normalize(cell("partner"))
        row.venue = _normalize(cell("venue"))
        row.responsible_name = _normalize(cell("responsible"))
        row.target_headcount = _parse_headcount(cell("headcount"))

        if not row.title:
            row.issues.append("нет названия мероприятия")
            rows.append(row)
            continue

        # Кафедра. Имя сохраняем всегда — даже когда идентификатор не нашёлся:
        # потерять написанное хуже, чем остаться без связи.
        if row.subdivision_name:
            row.subdivision_id = by_name.get(_key(row.subdivision_name))
            if row.subdivision_id is None:
                row.issues.append(
                    f"кафедра «{row.subdivision_name}» не найдена в справочнике"
                )
        else:
            row.issues.append("не указана кафедра-организатор")

        raw_direction = _normalize(cell("direction"))
        row.direction = _match_code(raw_direction, DIRECTION_TITLES, DIRECTIONS)
        if raw_direction and not row.direction:
            row.issues.append(f"неизвестная направленность «{raw_direction}»")

        raw_level = _normalize(cell("level"))
        row.level = _match_code(raw_level, LEVEL_TITLES, LEVELS)
        if raw_level and not row.level:
            row.issues.append(f"неизвестный уровень «{raw_level}»")

        row.planned_from, row.planned_to = parse_period(row.period_text)
        if row.period_text and row.planned_from is None:
            # Не ошибка: текст сохранится дословно. Но мониторинг просроченного
            # плана такую строку не увидит, и человек должен об этом знать.
            row.issues.append(
                f"период «{row.period_text}» не разобран в даты — "
                "мероприятие не попадёт в мониторинг просрочки"
            )

        if row.planned_from is not None:
            row.academic_year = academic_year_for(row.planned_from)
        else:
            row.academic_year = default_academic_year

        rows.append(row)

    workbook.close()
    return rows


def apply_row(event: Event, row: PlanRow) -> None:
    """Переносит плановые поля строки в мероприятие.

    Фактические поля — дата проведения, документы, ссылка на новость, приёмка —
    не трогаются: повторный импорт плана правит план, а не стирает работу
    кафедры.
    """
    event.title = row.title
    event.subdivision_id = row.subdivision_id
    event.subdivision_name = row.subdivision_name
    event.direction = row.direction
    event.level = row.level
    event.period_text = row.period_text
    event.planned_from = row.planned_from
    event.planned_to = row.planned_to
    event.target_headcount = row.target_headcount
    event.industrial_partner = row.industrial_partner
    event.venue = row.venue
    # Другой человек в плане -- другая привязка: профиль ищется заново.
    if " ".join(row.responsible_name.split()) != " ".join(
        (event.responsible_name or "").split()
    ):
        event.responsible_profile_id = None
    event.responsible_name = row.responsible_name
    # Учебный год у проведённого мероприятия считается по факту, а не по плану.
    if event.held_on is None and row.academic_year:
        event.academic_year = row.academic_year
