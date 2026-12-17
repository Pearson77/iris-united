"""Учебный год и разбор периода из плана.

Учебный год — главная ось всех отчётов, поэтому его граница названа в одном
месте, а не вычисляется по месту каждый раз.
"""

from __future__ import annotations

import re
from datetime import date

from src.config import get_settings

# Месяцы так, как их пишут в плане: именительный и родительный падежи вперемешку
# («Сентябрь 2026», «Март - мая 2027»), иногда сокращённо.
_MONTHS: dict[str, int] = {
    "январ": 1,
    "феврал": 2,
    "март": 3,
    "апрел": 4,
    "мая": 5,
    "май": 5,
    "июн": 6,
    "июл": 7,
    "август": 8,
    "сентябр": 9,
    "октябр": 10,
    "ноябр": 11,
    "декабр": 12,
}

_DAYS_IN_MONTH = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def academic_year_for(day: date, *, start_month: int | None = None) -> str:
    """Учебный год в виде «2026/2027».

    Граница — 1 сентября: август относится к уходящему году, сентябрь
    открывает новый.
    """
    if start_month is None:
        start_month = get_settings().academic_year_start_month
    first = day.year if day.month >= start_month else day.year - 1
    return f"{first}/{first + 1}"


def current_academic_year(*, today: date | None = None) -> str:
    return academic_year_for(today or date.today())


def academic_year_bounds(academic_year: str, *, start_month: int | None = None) -> tuple[date, date]:
    """Границы учебного года включительно: с 1 сентября по 31 августа."""
    if start_month is None:
        start_month = get_settings().academic_year_start_month
    first = int(academic_year.split("/", 1)[0])
    begin = date(first, start_month, 1)
    end_month = start_month - 1 or 12
    end_year = first + 1 if start_month > 1 else first
    end_day = _last_day(end_year, end_month)
    return begin, date(end_year, end_month, end_day)


def _last_day(year: int, month: int) -> int:
    if month == 2:
        leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
        return 29 if leap else 28
    return _DAYS_IN_MONTH[month - 1]


def _month_number(word: str) -> int | None:
    lowered = word.strip().lower()
    for stem, number in _MONTHS.items():
        if lowered.startswith(stem):
            return number
    return None


def parse_period(text: str) -> tuple[date | None, date | None]:
    """Разбирает «Сентябрь 2026» или «Март - мая 2027» в границы периода.

    Возвращает (None, None), когда разобрать не удалось. Это не ошибка: текст
    периода всё равно хранится дословно, а неразобранное мероприятие просто не
    попадает в мониторинг просроченного плана. Угадывать тут хуже, чем
    промолчать: выдуманная дата увела бы мероприятие не в тот учебный год.
    """
    if not text or not text.strip():
        return None, None

    years = [int(value) for value in re.findall(r"\b(20\d{2})\b", text)]
    if not years:
        return None, None

    months = [
        number
        for number in (_month_number(word) for word in re.split(r"[^А-Яа-яЁё]+", text))
        if number is not None
    ]
    if not months:
        return None, None

    first_month = months[0]
    last_month = months[-1]

    # «Март - мая 2027»: год указан один и относится к обеим границам.
    # «Сентябрь 2026 - январь 2027»: год свой у каждой границы.
    first_year = years[0]
    last_year = years[-1] if len(years) > 1 else first_year

    # Один год на диапазон с переходом через декабрь: «Ноябрь - февраль 2027».
    if len(years) == 1 and last_month < first_month:
        last_year = first_year + 1

    try:
        begin = date(first_year, first_month, 1)
        end = date(last_year, last_month, _last_day(last_year, last_month))
    except ValueError:
        return None, None
    if end < begin:
        return None, None
    return begin, end
