from __future__ import annotations

import csv
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from defusedxml import ElementTree as ET

from domain.models import HistoricalBaseline


@dataclass(slots=True)
class ImportedHistoricalFile:
    file_name: str
    rows: list[HistoricalBaseline]


def import_historical_file(path: str | Path) -> ImportedHistoricalFile:
    file_path = Path(path)
    suffix = file_path.suffix.lower()
    if suffix == ".csv":
        rows = _import_csv(file_path)
    elif suffix in {".xlsx", ".xlsm"}:
        rows = _import_xlsx(file_path)
    else:
        raise ValueError(f"unsupported historical file format: {suffix}")
    return ImportedHistoricalFile(file_name=file_path.name, rows=rows)


def _import_csv(path: Path) -> list[HistoricalBaseline]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return [_row_to_baseline(row, path.name) for row in reader]


def _import_xlsx(path: Path) -> list[HistoricalBaseline]:
    with zipfile.ZipFile(path) as archive:
        shared_strings = _load_shared_strings(archive)
        sheet_xml = archive.read("xl/worksheets/sheet1.xml")
        rows = _parse_sheet_rows(sheet_xml, shared_strings)
    if not rows:
        return []
    header = [cell.lower().strip() for cell in rows[0]]
    data_rows = rows[1:]
    result: list[HistoricalBaseline] = []
    for row in data_rows:
        row_map = {
            header[index]: value
            for index, value in enumerate(row)
            if index < len(header)
        }
        result.append(_row_to_baseline(row_map, path.name))
    return result


def _load_shared_strings(archive: zipfile.ZipFile) -> list[str]:
    try:
        xml = archive.read("xl/sharedStrings.xml")
    except KeyError:
        return []
    root = ET.fromstring(xml)
    namespaces = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    values: list[str] = []
    for item in root.findall("a:si", namespaces):
        parts = [node.text or "" for node in item.findall(".//a:t", namespaces)]
        values.append("".join(parts))
    return values


def _parse_sheet_rows(xml_bytes: bytes, shared_strings: list[str]) -> list[list[str]]:
    root = ET.fromstring(xml_bytes)
    namespaces = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    rows: list[list[str]] = []
    for row in root.findall(".//a:row", namespaces):
        cells: list[str] = []
        for cell in row.findall("a:c", namespaces):
            cell_type = cell.attrib.get("t")
            value = cell.findtext("a:v", default="", namespaces=namespaces)
            if cell_type == "s" and value.isdigit():
                index = int(value)
                cells.append(
                    shared_strings[index] if index < len(shared_strings) else ""
                )
            else:
                cells.append(value)
        rows.append(cells)
    return rows


def _row_to_baseline(row: dict[str, str], file_name: str) -> HistoricalBaseline:
    year = int(row["year"])
    snapshot_date = date.fromisoformat(row["snapshot_date"])
    direction_name = row["direction_name"]
    metric_key = row["metric_key"]
    metric_value = float(row["metric_value"])
    source_direction_id = row.get("direction_source_id") or None
    # Необязательная колонка: файлы платного приёма помечаются admission_type=paid,
    # бюджетные файлы (без колонки) остаются budget.
    admission_type = (row.get("admission_type") or "budget").strip() or "budget"
    return HistoricalBaseline(
        id=None,
        year=year,
        snapshot_date=snapshot_date,
        direction_name=direction_name,
        direction_source_id=source_direction_id,
        metric_key=metric_key,
        metric_value=metric_value,
        admission_type=admission_type,
        source_file_name=file_name,
        source_row_json=row,
        imported_at=datetime.now(),
    )
