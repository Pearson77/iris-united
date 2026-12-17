"""Выгрузки отчётов в XLSX.

Тот же приём, что и в users-service (`profile_export.py`): книга собирается в
памяти и отдаётся полем base64 в JSON. Отдельный бинарный ответ здесь не нужен —
фронтенд и так показывает результат отчёта на экране, а кнопка «выгрузить» лишь
сохраняет то же самое файлом.
"""

from __future__ import annotations

from base64 import b64encode
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from typing import Any, Iterable, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HEADER_FILL = PatternFill("solid", fgColor="5D4BD8")
HEADER_FONT = Font(bold=True, color="FFFFFF")

# Ширина колонок подобрана под содержимое: ФИО и названия мероприятий длинные,
# даты и номера короткие. Без этого выгрузку приходится вручную растягивать.
DEFAULT_WIDTH = 18
MAX_WIDTH = 60


@dataclass(frozen=True, slots=True)
class Column:
    key: str
    label: str
    width: int = DEFAULT_WIDTH


PARTICIPATION_COLUMNS: tuple[Column, ...] = (
    Column("display_number", "№", 8),
    Column("full_name", "ФИО", 34),
    Column("study_group_title", "Группа", 16),
    Column("event_title", "Мероприятие", 52),
    Column("held_on", "Дата", 12),
    Column("news_url", "Новость", 40),
    Column("memo_url", "Ссылка на СЗ", 40),
    Column("order_type_title", "Распорядительный документ", 18),
    Column("order_number", "№ распоряжения/приказа", 18),
    Column("order_date", "Дата распоряжения/приказа", 18),
)

STUDENT_COLUMNS: tuple[Column, ...] = (
    Column("full_name", "ФИО", 34),
    Column("study_group_title", "Группа", 16),
    Column("events_count", "Мероприятий", 14),
)

SUBDIVISION_COLUMNS: tuple[Column, ...] = (
    Column("subdivision_name", "Кафедра", 46),
    Column("events_total", "Мероприятий", 14),
    Column("events_held", "Проведено", 12),
    Column("events_closed", "Закрыто", 12),
    Column("events_accepted", "Принято", 12),
    Column("participations", "Участий", 12),
    Column("unique_students", "Уникальных студентов", 22),
    Column("target_headcount", "План, чел.", 12),
    Column("plan_ratio", "Факт/план", 12),
)

# Участники одного мероприятия — в том же порядке, что и в карточке.
PARTICIPANT_COLUMNS: tuple[Column, ...] = (
    Column("display_number", "№", 8),
    Column("full_name", "ФИО", 40),
    Column("study_group_title", "Группа", 16),
    Column("match_title", "Сопоставление", 18),
)

EVENT_COLUMNS: tuple[Column, ...] = (
    Column("subdivision_name", "Кафедра", 40),
    Column("title", "Мероприятие", 52),
    Column("direction_title", "Направленность", 18),
    Column("level_title", "Уровень", 18),
    Column("is_fundamental", "Фундаментальная дисциплина", 16),
    Column("period_text", "Период по плану", 22),
    Column("held_on", "Дата проведения", 16),
    Column("target_headcount", "План, чел.", 12),
    Column("participations", "Участников", 12),
    Column("unique_students", "Уникальных", 12),
    Column("industrial_partner", "Индустриальный партнёр", 30),
    Column("venue", "Место проведения", 30),
    Column("responsible_name", "Ответственный", 30),
    Column("status_title", "Статус", 16),
    Column("review_title", "Приёмка", 16),
    Column("news_url", "Новость", 40),
    Column("order_type_title", "Распорядительный документ", 18),
    Column("order_number", "№ распоряжения/приказа", 18),
    Column("order_date", "Дата распоряжения/приказа", 18),
    Column("cloud_folder_url", "Папка в облаке", 40),
)


def build_sheet(
    workbook: Workbook, title: str, columns: Sequence[Column], rows: Iterable[dict]
) -> None:
    sheet = workbook.create_sheet(title=title[:31])
    sheet.append([column.label for column in columns])
    for index, column in enumerate(columns, start=1):
        cell = sheet.cell(row=1, column=index)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        sheet.column_dimensions[get_column_letter(index)].width = min(
            column.width, MAX_WIDTH
        )
    # Display numbering follows the exported rows; source row numbers stay intact.
    for display_number, row in enumerate(rows, start=1):
        sheet.append([
            display_number if column.key == "display_number" else _cell_value(row.get(column.key))
            for column in columns
        ])
    # Шапка закреплена: отчёт на несколько сотен строк без этого нечитаем.
    sheet.freeze_panes = "A2"


def _cell_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "да" if value else "нет"
    return value


def build_workbook(sheets: Sequence[tuple[str, Sequence[Column], Iterable[dict]]]) -> bytes:
    workbook = Workbook()
    # Лист, который openpyxl создаёт сам, всегда лишний: имя у него служебное.
    workbook.remove(workbook.active)
    for title, columns, rows in sheets:
        build_sheet(workbook, title, columns, rows)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def export_payload(
    *, report: str, file_name: str, content: bytes, academic_year: str = ""
) -> dict[str, Any]:
    return {
        "report_type": report,
        "format": "xlsx",
        "academic_year": academic_year,
        "file_name": file_name,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "content_base64": b64encode(content).decode("ascii"),
    }
