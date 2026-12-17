
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path

import openpyxl

DEFAULT_YEAR = 2025
DEFAULT_SOURCE_START = date(2025, 7, 1)
HEADER_ROW = 2
PROFILE_COL = 2


HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "total_applications": (
        "всего заявлений",
        "всего заяв",
        "всего по отдельности",
        "всего",
    ),
    "priority_1_count": ("1 приоритет", "1 приор"),
    "priority_2_count": ("2 приоритет", "2 приор"),
    "consent_count": ("с подлинником", "с подлин", "с подлин отдельно"),
    "consent_priority_1_count": (
        "подлинник и 1 приоритет",
        "подлин и 1 приор",
        "подлин и 1 приоритет",
        "подлинники с 1 приор",
    ),
    "consent_priority_2_count": (
        "подлинник и 2 приоритет",
        "подлин и 2 приор",
        "подлин и 2 приоритет",
        "подлинники с 2 приор",
    ),
    "plan": ("бюджетных мест",),
    "target_applications": ("целевиков", "заявлений на целевое"),
}


MIRRORED_METRICS: dict[str, str] = {
    "original_priority_1_count": "consent_priority_1_count",
    "original_priority_2_count": "consent_priority_2_count",
}


INTERLEAVED_2025_COLUMN_MAP: dict[str, int] = {
    "total_applications": 4,
    "priority_1_count": 10,
    "priority_2_count": 16,
    "consent_count": 23,
    "consent_priority_1_count": 29,
    "consent_priority_2_count": 35,
    "original_priority_1_count": 29,
    "original_priority_2_count": 35,
    "plan": 49,
    "target_applications": 53,
}

SHEET_RE = re.compile(r"^(\d{1,2})_(\d{1,2})$")


def _sheet_date(name: str, year: int) -> date | None:
    match = SHEET_RE.match(name.strip())
    if not match:
        return None
    day, month = int(match.group(1)), int(match.group(2))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _num(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(" ", "").replace(" ", "").replace(",", ".")
    if text in {"", "-", "—", "#NUM!", "#DIV/0!", "#REF!", "#VALUE!", "н/д"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _norm_header(value: object) -> str:
    return " ".join(str(value or "").replace("\n", " ").lower().split())


# Столбцы «…из общего» — подлинники ТОЛЬКО внутри общего конкурса (подмножество),
# тогда как нужен полный подсчёт «…отдельно» (напр. 2025-й лист имеет обе колонки:
# «С подлин из общего»=2 и «С подлин отдельно»=171 — брать надо вторую). Такие
# столбцы пропускаем при сопоставлении, чтобы «с подлин» не цеплялся за подмножество.
_HEADER_EXCLUDE_SUBSTRINGS = ("из общего",)


def _header_indexes(header: list[object]) -> dict[str, int]:
    normalized = [_norm_header(value) for value in header]
    indexes: dict[str, int] = {}
    for metric_key, aliases in HEADER_ALIASES.items():
        for index, value in enumerate(normalized, start=1):
            if not value:
                continue
            if any(excluded in value for excluded in _HEADER_EXCLUDE_SUBSTRINGS):
                continue
            if any(alias in value for alias in aliases):
                indexes[metric_key] = index
                break
    for target_key, source_key in MIRRORED_METRICS.items():
        if source_key in indexes:
            indexes[target_key] = indexes[source_key]
    return indexes


def _column_map(header: list[object]) -> dict[str, int]:
    indexes = _header_indexes(header)

    if len(header) >= 49:
        indexes.update(
            {
                key: col
                for key, col in INTERLEAVED_2025_COLUMN_MAP.items()
                if col <= len(header)
            }
        )
    return indexes


def _direction_name(row: list[object], header: list[object]) -> str | None:
    header_norm = [_norm_header(value) for value in header]
    if (
        len(row) >= PROFILE_COL
        and PROFILE_COL <= len(header_norm)
        and "профиль" in header_norm[PROFILE_COL - 1]
    ):
        profile = row[PROFILE_COL - 1]
        if isinstance(profile, str) and profile.strip():
            return profile.strip()
    first = row[0] if row else None
    if isinstance(first, str) and first.strip():
        return first.strip()
    return None


# Внутри дневного листа под бюджетным блоком идёт блок платного приёма,
# размеченный строкой-маркером "ПЛАТКА" в колонке A. Ещё ниже — блок
# "Уникальных заявлений на платное", который для baseline не используем.
PAID_SECTION_MARKERS = {"платка"}
# В платковом блоке нет бюджетных/целевых мест: колонки те же, что в бюджете,
# но эти метрики для платки не выгружаем (col49/53 пустые либо неприменимы).
PAID_EXCLUDE_METRICS = {"plan", "target_plan", "target_applications"}
BLOCK_HEADER_LABELS = {"Профиль", "Направления подготовки", "Направление"}


def _emit_block(
    block_rows: list[list[object]],
    header: list[object],
    column_map: dict[str, int],
    *,
    year: int,
    snapshot_date: date,
    sheet_name: str,
    file_name: str,
    imported_at: str,
    admission_type: str,
    exclude: frozenset[str] = frozenset(),
) -> list[dict[str, object]]:
    """Один блок направлений (бюджет или платка) -> строки baseline.

    Идём по строкам, пока не встретим пустой профиль или повторную шапку —
    это граница блока (ниже начинаются копии/другой раздел)."""
    out: list[dict[str, object]] = []
    for row in block_rows:
        direction_name = _direction_name(row, header)
        if not direction_name:
            break
        if direction_name in BLOCK_HEADER_LABELS:
            break
        for metric_key, col in column_map.items():
            if metric_key in exclude:
                continue
            value = _num(row[col - 1]) if len(row) >= col else None
            if value is None:
                continue
            out.append(
                {
                    "id": None,
                    "year": year,
                    "snapshot_date": snapshot_date.isoformat(),
                    "direction_name": direction_name,
                    "direction_source_id": None,
                    "metric_key": metric_key,
                    "metric_value": value,
                    "admission_type": admission_type,
                    "source_file_name": file_name,
                    "source_row_json": {"sheet": sheet_name},
                    "imported_at": imported_at,
                }
            )
    return out


def _paid_data_start_index(grid: list[list[object]]) -> int | None:
    """0-based индекс первой строки данных блока ПЛАТКА, либо None.

    Маркер "ПЛАТКА" стоит в колонке A; следующая строка — шапка блока, данные
    идут через одну."""
    for idx, row in enumerate(grid):
        cell = row[0] if row else None
        if cell is not None and str(cell).strip().lower() in PAID_SECTION_MARKERS:
            return idx + 2  # +1 шапка, +1 первая строка данных
    return None


def _baseline_rows(
    workbook_path: Path,
    year: int,
    source_start: date | None = None,
    sections: str = "budget",
) -> list[dict[str, object]]:
    wb = openpyxl.load_workbook(workbook_path, read_only=True, data_only=True)
    file_name = workbook_path.name
    imported_at = datetime.now(timezone.utc).isoformat()
    rows: list[dict[str, object]] = []
    for sheet_name in wb.sheetnames:
        snapshot_date = _sheet_date(sheet_name, year)
        if snapshot_date is None or (
            source_start is not None and snapshot_date < source_start
        ):
            continue
        ws = wb[sheet_name]
        grid = [list(r) for r in ws.iter_rows(values_only=True)]
        if len(grid) <= HEADER_ROW:
            continue
        header = grid[HEADER_ROW - 1]
        # Колонки платкового блока совпадают с бюджетными позиционно, поэтому
        # используем одну и ту же карту столбцов для обоих блоков.
        column_map = _column_map(header)
        if not column_map:
            continue
        common = dict(
            year=year,
            snapshot_date=snapshot_date,
            sheet_name=sheet_name,
            file_name=file_name,
            imported_at=imported_at,
        )
        if sections in ("budget", "both"):
            rows += _emit_block(
                grid[HEADER_ROW:], header, column_map, admission_type="budget", **common
            )
        if sections in ("paid", "both"):
            start = _paid_data_start_index(grid)
            if start is not None:
                rows += _emit_block(
                    grid[start:],
                    header,
                    column_map,
                    admission_type="paid",
                    exclude=frozenset(PAID_EXCLUDE_METRICS),
                    **common,
                )
    wb.close()
    return rows


def _write_preview(rows: list[dict[str, object]], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "snapshot_date",
                "direction_name",
                "metric_key",
                "metric_value",
                "admission_type",
                "sheet",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row["snapshot_date"],
                    row["direction_name"],
                    row["metric_key"],
                    row["metric_value"],
                    row.get("admission_type", "budget"),
                    row["source_row_json"]["sheet"],
                ]
            )


def _summary(rows: list[dict[str, object]]) -> str:
    dates = sorted({row["snapshot_date"] for row in rows})
    directions = sorted({row["direction_name"] for row in rows})
    metrics = sorted({row["metric_key"] for row in rows})
    by_type: dict[str, int] = {}
    for row in rows:
        key = str(row.get("admission_type", "budget"))
        by_type[key] = by_type.get(key, 0) + 1
    type_summary = ", ".join(f"{k}={v}" for k, v in sorted(by_type.items()))
    lines = [
        f"parsed {len(rows)} baseline rows",
        f"  days:        {len(dates)} ({dates[0]} .. {dates[-1]})"
        if dates
        else "  days: 0",
        f"  directions:  {len(directions)}",
        f"  admission:   {type_summary}",
        f"  metrics:     {', '.join(metrics)}",
    ]
    return "\n".join(lines)


def _imported_admission_types(rows: list[dict[str, object]]) -> list[str]:
    return sorted({str(row.get("admission_type", "budget")) for row in rows})


def _asyncpg_dsn(url: str) -> str:
    scheme, _, rest = url.partition("://")
    if "+" in scheme:
        return "postgresql://" + rest
    return url


async def _apply(
    rows: list[dict[str, object]], database_url: str, replace: bool, file_name: str
) -> None:
    import asyncpg

    admission_types = _imported_admission_types(rows)
    conn = await asyncpg.connect(_asyncpg_dsn(database_url))
    try:
        await conn.execute("SET search_path TO stats, public")
        if replace:
            # Удаляем только строки этого файла И только тех типов приёма, что
            # импортируем сейчас — иначе переимпорт платки снёс бы бюджетные строки
            # того же файла (у старых строк admission_type отсутствует -> budget).
            status = await conn.execute(
                """
                DELETE FROM historical_baselines
                WHERE payload_json::jsonb->>'source_file_name' = $1
                  AND COALESCE(payload_json::jsonb->>'admission_type', 'budget') = ANY($2::text[])
                """,
                file_name,
                admission_types,
            )
            print(
                f"  {status} (removed prior {'/'.join(admission_types)} rows for {file_name})"
            )
        async with conn.transaction():
            await conn.executemany(
                "INSERT INTO historical_baselines(payload_json) VALUES ($1)",
                [(json.dumps(row, ensure_ascii=False),) for row in rows],
            )
        total = await conn.fetchval("SELECT COUNT(*) FROM historical_baselines")
        print(f"  inserted {len(rows)} rows; historical_baselines now holds {total}")
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Import daily admission figures as historical baselines"
    )
    parser.add_argument(
        "--workbook",
        default="Приемка 2025 (бак).xlsx",
        help="path to the .xlsx workbook",
    )
    parser.add_argument(
        "--year",
        type=int,
        default=DEFAULT_YEAR,
        help="historical year represented by date-sheet names",
    )
    parser.add_argument(
        "--start-date",
        default="",
        help="optional inclusive YYYY-MM-DD lower bound; defaults to 2025-07-01 only for year 2025",
    )
    parser.add_argument(
        "--sections",
        choices=("budget", "paid", "both"),
        default="budget",
        help=(
            "какие разделы дневного листа импортировать: budget (верхний блок), "
            "paid (блок 'ПЛАТКА' -> admission_type=paid) или both"
        ),
    )
    parser.add_argument(
        "--database-url", default="", help="target DB DSN (required with --apply)"
    )
    parser.add_argument(
        "--apply", action="store_true", help="insert into the DB (default: dry run)"
    )
    parser.add_argument(
        "--replace",
        action="store_true",
        help="with --apply: delete previously imported rows for this workbook first",
    )
    parser.add_argument(
        "--preview",
        default="",
        help="where to write the dry-run preview CSV",
    )
    args = parser.parse_args()

    workbook_path = Path(args.workbook)
    if not workbook_path.exists():
        parser.error(f"workbook not found: {workbook_path}")

    source_start = date.fromisoformat(args.start_date) if args.start_date else None
    if source_start is None and args.year == 2025:
        source_start = DEFAULT_SOURCE_START
    rows = _baseline_rows(workbook_path, args.year, source_start, args.sections)
    print(_summary(rows))

    default_preview_suffix = "" if args.sections == "budget" else f"_{args.sections}"
    preview_path = Path(
        args.preview
        or f"../priem-service/data/historical_{args.year}{default_preview_suffix}_preview.csv"
    )
    _write_preview(rows, preview_path)
    print(f"  preview written to {preview_path}")

    if not args.apply:
        print(
            "dry run: nothing written to the database (pass --apply with --database-url to insert)"
        )
        return
    if not args.database_url:
        parser.error("--apply requires --database-url")
    asyncio.run(_apply(rows, args.database_url, args.replace, workbook_path.name))


if __name__ == "__main__":
    main()
