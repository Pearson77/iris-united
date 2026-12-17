"""Разбор списка участников мероприятия.

Списки приносят в своём виде: где-то первый столбец — порядковый номер, где-то
его нет; ФИО одной колонкой или тремя; заголовок на третьей строке. Поэтому
колонки ищутся по названиям, а номер строки берётся из файла, чтобы человек
потом узнал свою строку при разборе нераспознанных.

Принимаются XLSX и CSV: половина списков приходит выгрузкой из чего-нибудь.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from openpyxl import Workbook, load_workbook

_WS_RE = re.compile(r"\s+")

# Как названы колонки. Порядковый номер распознаём тоже — не чтобы его
# использовать, а чтобы не принять его за ФИО.
COLUMN_HINTS: dict[str, tuple[str, ...]] = {
    "number": ("№", "n п/п", "п/п", "номер"),
    "full_name": ("фио", "ф.и.о", "фамилия имя отчество", "участник", "студент"),
    "surname": ("фамилия",),
    "first_name": ("имя",),
    "patronymic": ("отчество",),
    "group": ("группа", "учебная группа", "шифр группы"),
}

COLUMN_ORDER: tuple[str, ...] = (
    "number",
    "group",
    "full_name",
    "surname",
    "patronymic",
    # «Имя» ищется последним: подстрока «имя» встречается и в «Фамилия Имя
    # Отчество», и в «Название», и перехватила бы чужую колонку.
    "first_name",
)

HEADER_SEARCH_ROWS = 10

TEMPLATE_HEADERS: tuple[str, ...] = ("№", "ФИО", "Группа")


class ParticipantParseError(ValueError):
    pass


def _normalize(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return _WS_RE.sub(" ", str(value)).strip()


def _key(value: Any) -> str:
    return _normalize(value).casefold().replace("ё", "е")


@dataclass(slots=True)
class ParsedParticipant:
    row_number: int
    full_name: str = ""
    group_title: str = ""
    issues: list[str] = field(default_factory=list)


def _map_columns(headers: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    taken: set[int] = set()
    for field_name in COLUMN_ORDER:
        for index, header in enumerate(headers):
            if index in taken or not header:
                continue
            if any(hint in header for hint in COLUMN_HINTS[field_name]):
                mapping[field_name] = index
                taken.add(index)
                break
    return mapping


def _has_name_columns(mapping: dict[str, int]) -> bool:
    return "full_name" in mapping or "surname" in mapping


def _rows_from_xlsx(content: bytes) -> list[list[Any]]:
    try:
        workbook = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    except Exception as exc:  # noqa: BLE001 — любой сбой openpyxl это «не тот файл»
        raise ParticipantParseError(f"Не удалось прочитать файл: {exc}") from exc
    sheet = workbook[workbook.sheetnames[0]]
    rows = [list(values) for values in sheet.iter_rows(values_only=True)]
    workbook.close()
    return rows


def _rows_from_csv(content: bytes) -> list[list[Any]]:
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ParticipantParseError("Не удалось определить кодировку файла")
    # Разделитель угадываем: выгрузки из Excel в русской локали дают точку с
    # запятой, а всё остальное — запятую.
    sample = text[:4096]
    delimiter = ";" if sample.count(";") > sample.count(",") else ","
    return [row for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def parse_participants(content: bytes, filename: str = "") -> list[ParsedParticipant]:
    """Разбирает список участников из XLSX или CSV."""
    if not content:
        raise ParticipantParseError("Файл пуст")

    rows = (
        _rows_from_csv(content)
        if filename.lower().endswith(".csv")
        else _rows_from_xlsx(content)
    )
    if not rows:
        raise ParticipantParseError("В файле нет ни одной строки")

    header_index: int | None = None
    mapping: dict[str, int] = {}
    for index, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        headers = [_key(cell) for cell in row]
        if not any(headers):
            continue
        candidate = _map_columns(headers)
        if _has_name_columns(candidate) and "group" in candidate:
            header_index, mapping = index, candidate
            break

    if header_index is None:
        raise ParticipantParseError(
            "Не удалось найти заголовки. Нужны колонки «ФИО» и «Группа» "
            "(порядковый номер в первом столбце — не помеха)."
        )

    result: list[ParsedParticipant] = []
    for offset, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
        values = list(row)
        if not any(_normalize(cell) for cell in values):
            continue

        def cell(name: str) -> str:
            index = mapping.get(name)
            if index is None or index >= len(values):
                return ""
            return _normalize(values[index])

        full_name = cell("full_name")
        if not full_name:
            # ФИО тремя колонками — тоже обычное дело.
            parts = [cell("surname"), cell("first_name"), cell("patronymic")]
            full_name = " ".join(part for part in parts if part)

        participant = ParsedParticipant(
            row_number=offset, full_name=full_name, group_title=cell("group")
        )
        if not full_name:
            participant.issues.append("не указано ФИО")
        if not participant.group_title:
            # Не отказ: без группы человека всё равно попробуем найти, просто
            # строго — однофамильцев без группы различить нечем.
            participant.issues.append("не указана группа")
        result.append(participant)

    if not result:
        raise ParticipantParseError("После заголовков в файле нет ни одной строки")
    return result


def build_template() -> bytes:
    """Шаблон списка участников: №, ФИО, Группа.

    Шаблон скачивают из карточки мероприятия. Он не столько экономит время,
    сколько задаёт формат: разбирать произвольные файлы можно бесконечно, а
    договориться о трёх колонках — один раз.
    """
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Участники"
    sheet.append(list(TEMPLATE_HEADERS))
    sheet.append([1, "Иванов Иван Иванович", "ИКБО-01-24"])
    sheet.append([2, "Петрова Анна Сергеевна", "ИКБО-04-24"])

    for column, width in zip("ABC", (6, 40, 18)):
        sheet.column_dimensions[column].width = width

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def to_match_items(participants: Iterable[ParsedParticipant]) -> list[dict[str, Any]]:
    return [
        {
            "full_name": participant.full_name,
            "group_title": participant.group_title,
            "row_number": participant.row_number,
        }
        for participant in participants
    ]
