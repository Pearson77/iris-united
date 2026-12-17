from __future__ import annotations

import re
from datetime import date, datetime
from io import BytesIO
from pathlib import PurePath
from typing import Any
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

IMPORT_MAX_ROWS = 1000
IMPORT_MAX_COLUMNS = 50
IMPORT_MAX_FILE_SIZE = 10 * 1024 * 1024
IMPORT_MAX_UNPACKED_SIZE = 50 * 1024 * 1024
PLACEHOLDER_MAX_KEY_LENGTH = 64
PLACEHOLDER_MAX_VALUE_LENGTH = 2000

_GROUP_HEADERS = {
    "группа",
    "группы",
    "учебная группа",
    "учебные группы",
    "group",
    "groups",
    "study group",
}
_RESERVED_PLACEHOLDERS = {
    "full_name",
    "name",
    "short_name",
    "surname",
    "first_name",
    "patronymic",
    "max_user_id",
    "max_profile_link",
    "my_max_profile",
    "roles",
    "chat_link",
    "curator_chat_links",
    "cloud_folder",
    "teacher_curators",
    "student_curators",
    "group_students",
}
_OUTER_QUOTES = {
    '"': '"',
    "'": "'",
    "«": "»",
    "„": "“",
    "“": "”",
}


def _spreadsheet_value(value: Any, number_format: str = "") -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        if value.time().isoformat() == "00:00:00":
            return value.date().isoformat()
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if re.fullmatch(r"0+", number_format or ""):
            return str(int(value)).zfill(len(number_format))
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
    return str(value).strip()


def normalize_group_title(value: str) -> str:
    """Нормализует только оговорённые безопасные различия названия группы."""
    normalized = str(value or "").replace("\u00a0", " ").strip()
    while len(normalized) >= 2:
        closing = _OUTER_QUOTES.get(normalized[0])
        if closing is None or normalized[-1] != closing:
            break
        normalized = normalized[1:-1].strip()
    return " ".join(normalized.casefold().replace("ё", "е").split())


def _header_key(header: str, used: set[str]) -> str:
    key = re.sub(r"[^\w]+", "_", header.casefold(), flags=re.UNICODE).strip("_")
    if not key:
        key = "column"
    if key[0].isdigit():
        key = f"column_{key}"
    if key in _RESERVED_PLACEHOLDERS:
        key = f"custom_{key}"

    suffix = 1
    while True:
        suffix_text = "" if suffix == 1 else f"_{suffix}"
        candidate = (
            f"{key[: PLACEHOLDER_MAX_KEY_LENGTH - len(suffix_text)]}{suffix_text}"
        )
        if candidate not in used:
            used.add(candidate)
            return candidate
        suffix += 1


def _group_header_index(headers: list[str]) -> int:
    normalized = [normalize_group_title(header) for header in headers]
    indexes = [
        index for index, value in enumerate(normalized) if value in _GROUP_HEADERS
    ]
    if not indexes:
        raise ValueError(
            "В таблице не найден столбец группы. Назовите его «Группа» или «Группы»."
        )
    if len(indexes) > 1:
        raise ValueError("В таблице должен быть ровно один столбец группы")
    return indexes[0]


def _validate_archive(content: bytes) -> None:
    try:
        with ZipFile(BytesIO(content)) as archive:
            unpacked_size = sum(item.file_size for item in archive.infolist())
            if unpacked_size > IMPORT_MAX_UNPACKED_SIZE:
                raise ValueError("Распакованный Excel-файл не должен превышать 50 МБ")
    except ValueError:
        raise
    except (BadZipFile, OSError) as exc:
        raise ValueError("Не удалось прочитать Excel-файл") from exc


def import_chat_audience(
    content: bytes,
    filename: str,
    conversations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Читает XLSX и сопоставляет строки только с доступными беседами."""
    suffix = PurePath(filename or "").suffix.casefold()
    if suffix not in {".xlsx", ".xlsm"}:
        raise ValueError("Поддерживаются файлы Excel в формате .xlsx или .xlsm")
    if not content:
        raise ValueError("Загружен пустой файл")
    if len(content) > IMPORT_MAX_FILE_SIZE:
        raise ValueError("Размер Excel-файла не должен превышать 10 МБ")
    _validate_archive(content)

    try:
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    except (BadZipFile, InvalidFileException, OSError, KeyError, ValueError) as exc:
        raise ValueError("Не удалось прочитать Excel-файл") from exc

    try:
        worksheet = workbook.active
        rows = worksheet.iter_rows()
        header_cells: tuple[Any, ...] | None = None
        header_row_number = 0
        for header_row_number, cells in enumerate(rows, start=1):
            if any(
                _spreadsheet_value(cell.value, cell.number_format) for cell in cells
            ):
                header_cells = cells
                break
        if header_cells is None:
            raise ValueError("В Excel-файле нет табличных данных")

        last_column = max(
            (
                index
                for index, cell in enumerate(header_cells)
                if _spreadsheet_value(cell.value, cell.number_format)
            ),
            default=-1,
        )
        if last_column < 0:
            raise ValueError("В Excel-файле нет заголовков столбцов")
        if last_column + 1 > IMPORT_MAX_COLUMNS:
            raise ValueError(
                f"В таблице должно быть не более {IMPORT_MAX_COLUMNS} столбцов"
            )

        headers = [
            _spreadsheet_value(cell.value, cell.number_format)
            for cell in header_cells[: last_column + 1]
        ]
        group_index = _group_header_index(headers)
        used_keys: set[str] = set()
        keys_by_index: dict[int, str] = {}
        columns: list[dict[str, str]] = []
        for index, header in enumerate(headers):
            if index == group_index or not header:
                continue
            key = _header_key(header, used_keys)
            keys_by_index[index] = key
            columns.append({"header": header, "key": key})

        chats_by_title: dict[str, list[dict[str, Any]]] = {}
        for chat in conversations:
            normalized = normalize_group_title(str(chat.get("study_group_title") or ""))
            if normalized:
                chats_by_title.setdefault(normalized, []).append(chat)

        result_rows: list[dict[str, Any]] = []
        seen_groups: set[str] = set()
        repeated_rows = 0
        for offset, cells in enumerate(rows, start=1):
            row_number = header_row_number + offset
            values = [
                _spreadsheet_value(
                    cells[index].value if index < len(cells) else None,
                    cells[index].number_format if index < len(cells) else "",
                )
                for index in range(len(headers))
            ]
            if not any(values):
                continue
            if len(result_rows) >= IMPORT_MAX_ROWS:
                raise ValueError(
                    f"В таблице должно быть не более {IMPORT_MAX_ROWS} строк данных"
                )

            source_group = values[group_index]
            custom_values = {key: values[index] for index, key in keys_by_index.items()}
            too_long = next(
                (
                    key
                    for key, value in custom_values.items()
                    if len(value) > PLACEHOLDER_MAX_VALUE_LENGTH
                ),
                None,
            )
            if too_long is not None:
                raise ValueError(
                    f"Значение плейсхолдера {too_long!r} в строке {row_number} слишком длинное"
                )

            group_key = normalize_group_title(source_group)
            matches = chats_by_title.get(group_key, [])
            row: dict[str, Any] = {
                "row_number": row_number,
                "source_group": source_group,
                "values": custom_values,
            }
            if not matches:
                row["status"] = "unmatched"
            else:
                available_chats: dict[int, dict[str, Any]] = {}
                unavailable_chats: dict[int, dict[str, Any]] = {}
                for chat in matches:
                    snapshot = {
                        "id": int(chat["id"]),
                        "name": str(chat.get("display_name") or chat.get("name") or ""),
                        "study_group_title": str(chat.get("study_group_title") or ""),
                        "channel": str(chat.get("channel") or "max"),
                    }
                    available = (
                        bool(chat.get("is_active"))
                        and chat.get("bot_status") == "active"
                        and bool(str(chat.get("max_chat_id") or "").strip())
                    )
                    (available_chats if available else unavailable_chats)[snapshot["id"]] = snapshot
                row["conversations"] = list(available_chats.values())
                row["unavailable_conversations"] = list(unavailable_chats.values())
                row["status"] = "matched" if available_chats else "unavailable"
                # Keep the single-chat field for clients using the old contract.
                if available_chats:
                    row["conversation"] = next(iter(available_chats.values()))
                if group_key in seen_groups:
                    repeated_rows += 1
                seen_groups.add(group_key)
            result_rows.append(row)
    finally:
        workbook.close()

    statuses = ("matched", "unmatched", "ambiguous", "unavailable", "duplicate")
    summary = {
        status: sum(row["status"] == status for row in result_rows)
        for status in statuses
    }
    summary["total"] = len(result_rows)
    summary["repeated_rows"] = repeated_rows
    summary["deliveries"] = sum(len(row.get("conversations", [])) for row in result_rows)
    summary["unavailable_chats"] = sum(
        len(row.get("unavailable_conversations", [])) for row in result_rows
    )
    return {
        "filename": filename,
        "group_column": headers[group_index],
        "columns": columns,
        "rows": result_rows,
        "summary": summary,
    }
