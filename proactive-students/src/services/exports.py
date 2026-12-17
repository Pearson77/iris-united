"""Выгрузка итогов семестра в XLSX.

Тот же приём, что в events-service (`services/exports.py`): книга собирается в
памяти и отдаётся полем base64 в JSON — фронтенд и так показывает отчёт на
экране, а кнопка «выгрузить» лишь сохраняет то же самое файлом.
"""

from __future__ import annotations

from base64 import b64encode
from datetime import datetime, timezone
from io import BytesIO
from typing import Any, Iterable

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HEADER_FILL = PatternFill("solid", fgColor="5D4BD8")
HEADER_FONT = Font(bold=True, color="FFFFFF")

RESULT_COLUMNS: tuple[tuple[str, str, int], ...] = (
    ("place", "Место", 8),
    ("full_name", "ФИО", 36),
    ("study_group_title", "Группа", 16),
    ("earned", "Баллов за семестр", 18),
    ("level_title", "Категория активности", 26),
)


def build_results_workbook(title: str, rows: Iterable[dict[str, Any]]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = title[:31] or "Итоги"
    sheet.append([label for _key, label, _width in RESULT_COLUMNS])
    for index, (_key, _label, width) in enumerate(RESULT_COLUMNS, start=1):
        cell = sheet.cell(row=1, column=index)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row in rows:
        sheet.append([row.get(key) if row.get(key) is not None else "" for key, *_ in RESULT_COLUMNS])
    sheet.freeze_panes = "A2"
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def export_payload(*, file_name: str, content: bytes) -> dict[str, Any]:
    return {
        "format": "xlsx",
        "file_name": file_name,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "content_base64": b64encode(content).decode("ascii"),
    }
