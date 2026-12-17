from __future__ import annotations

import base64
import logging
from datetime import date, datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from application.interfaces.repositories import (
    HistoricalRepositoryProtocol,
    SnapshotRepositoryProtocol,
    SourceRepositoryProtocol,
)
from config import get_settings
from core.datetime import utcnow
from domain.models import DailySnapshot
from domain.comparison import (
    METRIC_KEYS,
    METRIC_LABELS,
    PAID_METRIC_KEYS,
    PAID_METRIC_LABELS,
)
from infrastructure.reports.report_render import write_png_table, write_xlsx

if TYPE_CHECKING:
    from application.services.comparison_application_service import (
        ComparisonApplicationService,
    )

logger = logging.getLogger(__name__)


DAILY_BUDGET_HEADERS = [
    "направление подготовки",
    "ВСЕГО с квотами и целевиками",
    "Бюджетных мест",
    "1 приоритет",
    "2 приоритет",
    "Согласие и 1 приоритет",
    "Согласие и 2 приоритет",
    "Целевых мест",
    "Заявлений на целевое",
]
# Платный приём: целевых квот нет, поэтому таблица короче бюджетной. В платке
# согласие заменяется договором — отсюда "Договор и N приоритет".
DAILY_PAID_HEADERS = [
    "направление подготовки",
    "ВСЕГО заявлений на платное",
    "Платных мест",
    "1 приоритет",
    "2 приоритет",
    "Договор и 1 приоритет",
    "Договор и 2 приоритет",
]
COMPARISON_BASELINE_YEARS = (2025, 2024, 2023)
# У платного приёма исторические baseline есть только с 2025 года (эталон изобр. 4:
# колонки «с 2025 / с 2024»), поэтому платка сравнивается с меньшим числом лет, чем
# бюджет (у которого есть и 2023).
PAID_COMPARISON_BASELINE_YEARS = (2025, 2024)

# Порядок программ в выгрузках (по названию источника). Всё, что сюда не попало,
# уезжает в конец, сохраняя прежнюю сортировку (sort_order, name).
PROGRAM_ORDER = [
    "Фуллстек разработка",
    "Компьютерный дизайн",
    "Технологии разработки платформенных бизнес-приложений",
    "Квантовое программирование",
    "Наноэлектроника",
    "Лазерная инженерия",
    "Цифровые и аддитивные технологии в машиностроении",
    "Цифровые измерительные технологии",
    "Управление качеством",
    "Инновационные технологии беспилотных систем",
    "Физика и технологии наносистем",
    "Технология художественной обработки материалов",
    "Дизайн сред смешанной реальности",
    "Оптико-электронные информационно-измерительные приборы и системы",
]

# Порядок программ магистратуры (edu_level=5) — как в запросе/на фото. Отдельный
# список, потому что названия и состав направлений у магистратуры свои; выбор
# списка в _ordered_sources идёт по edu_level источника.
MASTER_PROGRAM_ORDER = [
    "Индустриальное программирование",
    "Компьютерный дизайн",
    "Технологии разработки и качество работы высоконагруженных информационных систем",
    "Технологии и устройства микро- и наноэлектроники",
    "Лазерные оптико-электронные приборы и системы",
    "Цифровые и аддитивные технологии в машиностроении",
    "Метрологическая экспертиза и аккредитация",
    "Физика и технологии наносистем",
    "Дизайн-визуализация промышленных изделий",
    "Графический дизайн",
]


def _normalize_program_name(name: object) -> str:
    # Регистр/дефисы/двойные пробелы не должны мешать сопоставлению названий.
    return " ".join(str(name).lower().replace("-", " ").split())


_PROGRAM_ORDER_INDEX = {
    _normalize_program_name(name): index for index, name in enumerate(PROGRAM_ORDER)
}
_MASTER_PROGRAM_ORDER_INDEX = {
    _normalize_program_name(name): index
    for index, name in enumerate(MASTER_PROGRAM_ORDER)
}


def _program_sort_key(name: object, edu_level: int = 2) -> int:
    if int(edu_level or 2) == 5:
        return _MASTER_PROGRAM_ORDER_INDEX.get(
            _normalize_program_name(name), len(MASTER_PROGRAM_ORDER)
        )
    return _PROGRAM_ORDER_INDEX.get(_normalize_program_name(name), len(PROGRAM_ORDER))


# Подписи групп в PNG-сравнении: метрика указывается ОДИН раз над тройкой годовых
# столбцов ("с 2025 / с 2024 / с 2023"), поэтому берём читаемые полные названия.
# Фолбэк на METRIC_LABELS.
COMPARISON_GROUP_LABELS = {
    "total_applications": "Всего заявлений",
    "priority_1_count": "1 приоритет",
    "priority_2_count": "2 приоритет",
    "consent_count": "С согласием",
    "consent_priority_1_count": "Подлинник и 1 приорит",
    "consent_priority_2_count": "Подлинник и 2 приорит",
}

# Платковое сравнение показывает те же группы, что и бюджетное (эталон изобр. 4).
PAID_COMPARISON_GROUP_LABELS = {
    "total_applications": "Всего заявлений",
    "priority_1_count": "1 приоритет",
    "priority_2_count": "2 приоритет",
    "consent_count": "С согласием",
    "consent_priority_1_count": "Подлинник и 1 приорит",
    "consent_priority_2_count": "Подлинник и 2 приорит",
}


def _comparison_labels(
    scope: str,
) -> tuple[tuple[str, ...], dict[str, str], dict[str, str]]:
    """(metric_keys, полные подписи, короткие подписи групп) для выбранного среза."""
    if scope == "paid":
        return PAID_METRIC_KEYS, PAID_METRIC_LABELS, PAID_COMPARISON_GROUP_LABELS
    return METRIC_KEYS, METRIC_LABELS, COMPARISON_GROUP_LABELS


def _comparison_values(
    result: dict[str, object], direction_id: str | None
) -> dict[str, object]:
    if direction_id is None:
        target = result.get("total")
    else:
        target = next(
            (
                item
                for item in (result.get("directions") or [])
                if isinstance(item, dict)
                and str(item.get("direction_source_id") or "") == direction_id
            ),
            None,
        )
    if not isinstance(target, dict):
        return {}
    values = target.get("values")
    return values if isinstance(values, dict) else {}


def _comparison_delta_cells(
    metrics: list[str],
    resolved_years: list[int],
    results_by_year: dict[int, dict[str, object]],
    direction_id: str | None,
) -> list[dict[str, object]]:
    cells: list[dict[str, object]] = []
    for key in metrics:
        for year in resolved_years:
            values = _comparison_values(results_by_year.get(year) or {}, direction_id)
            cell = values.get(key)
            delta = cell.get("delta", 0) if isinstance(cell, dict) else 0
            cells.append({"delta_only": delta})
    return cells


def _snapshot_budget_row(
    source_name: str, snapshot: DailySnapshot | None
) -> list[object]:
    if snapshot is None:
        return [source_name, 0, 0, 0, 0, 0, 0, 0, 0]
    return [
        source_name,
        snapshot.total_applications,
        snapshot.plan or 0,
        snapshot.priority_1_count,
        snapshot.priority_2_count,
        snapshot.consent_priority_1_count,
        snapshot.consent_priority_2_count,
        snapshot.target_plan or 0,
        snapshot.target_applications,
    ]


def _snapshot_paid_row(
    source_name: str, snapshot: DailySnapshot | None
) -> list[object]:
    if snapshot is None:
        return [source_name, 0, 0, 0, 0, 0, 0]
    return [
        source_name,
        snapshot.total_applications,
        snapshot.plan or 0,
        snapshot.priority_1_count,
        snapshot.priority_2_count,
        snapshot.consent_priority_1_count,
        snapshot.consent_priority_2_count,
    ]


def _snapshot_paid_delta_row(
    source_name: str,
    snapshot: DailySnapshot | None,
    previous: DailySnapshot | None,
) -> list[object]:
    if snapshot is None:
        return [source_name, 0, 0, 0, 0, 0, 0]
    row: list[object] = [source_name]
    metrics = [
        (
            "total_applications",
            snapshot.total_applications,
            None if previous is None else previous.total_applications,
        ),
        ("plan", snapshot.plan or 0, None),
        (
            "priority_1_count",
            snapshot.priority_1_count,
            None if previous is None else previous.priority_1_count,
        ),
        (
            "priority_2_count",
            snapshot.priority_2_count,
            None if previous is None else previous.priority_2_count,
        ),
        (
            "consent_priority_1_count",
            snapshot.consent_priority_1_count,
            None if previous is None else previous.consent_priority_1_count,
        ),
        (
            "consent_priority_2_count",
            snapshot.consent_priority_2_count,
            None if previous is None else previous.consent_priority_2_count,
        ),
    ]
    for key, value, previous_value in metrics:
        if key == "plan":
            row.append(value)
        else:
            row.append(
                {
                    "value": value,
                    "delta": None if previous_value is None else value - previous_value,
                }
            )
    return row


def _snapshot_budget_delta_row(
    source_name: str,
    snapshot: DailySnapshot | None,
    previous: DailySnapshot | None,
) -> list[object]:
    if snapshot is None:
        return [source_name, 0, 0, 0, 0, 0, 0, 0, 0]
    row = [source_name]
    metrics = [
        (
            "total_applications",
            snapshot.total_applications,
            None if previous is None else previous.total_applications,
        ),
        ("plan", snapshot.plan or 0, None),
        (
            "priority_1_count",
            snapshot.priority_1_count,
            None if previous is None else previous.priority_1_count,
        ),
        (
            "priority_2_count",
            snapshot.priority_2_count,
            None if previous is None else previous.priority_2_count,
        ),
        (
            "consent_priority_1_count",
            snapshot.consent_priority_1_count,
            None if previous is None else previous.consent_priority_1_count,
        ),
        (
            "consent_priority_2_count",
            snapshot.consent_priority_2_count,
            None if previous is None else previous.consent_priority_2_count,
        ),
        ("target_plan", snapshot.target_plan or 0, None),
        (
            "target_applications",
            snapshot.target_applications,
            None if previous is None else previous.target_applications,
        ),
    ]
    constant_metric_keys = {"plan", "target_plan", "target_applications"}
    for key, value, previous_value in metrics:
        if key in constant_metric_keys:
            row.append(value)
        else:
            row.append(
                {
                    "value": value,
                    "delta": None if previous_value is None else value - previous_value,
                }
            )
    return row


def _russian_snapshot_subtitle(captured_at: datetime | None) -> str | None:
    if captured_at is None:
        return None
    months = {
        1: "января",
        2: "февраля",
        3: "марта",
        4: "апреля",
        5: "мая",
        6: "июня",
        7: "июля",
        8: "августа",
        9: "сентября",
        10: "октября",
        11: "ноября",
        12: "декабря",
    }
    local = captured_at.astimezone()
    return f"{local.day:02d} {months[local.month]} в {local:%H:%M}"


def _datetime_sort_key(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class ExportApplicationService:

    def __init__(
        self,
        snapshot_repository: SnapshotRepositoryProtocol,
        source_repository: SourceRepositoryProtocol,
        historical_repository: HistoricalRepositoryProtocol,
        storage_dir: str | Path | None = None,
        paid_snapshot_repository: SnapshotRepositoryProtocol | None = None,
    ) -> None:
        self._snapshot_repository = snapshot_repository
        self._source_repository = source_repository
        self._historical_repository = historical_repository
        self._storage_dir = (
            Path(storage_dir)
            if storage_dir is not None
            else Path(get_settings().export_storage_dir)
        )
        if paid_snapshot_repository is None:
            from infrastructure.repositories.snapshot_repository import (
                PaidSnapshotRepository,
            )

            paid_snapshot_repository = PaidSnapshotRepository()
        self._paid_snapshot_repository = paid_snapshot_repository

    def _repo_for_scope(self, scope: str) -> SnapshotRepositoryProtocol:
        if scope == "paid":
            return self._paid_snapshot_repository
        if scope == "budget":
            return self._snapshot_repository
        raise ValueError(f"Unsupported scope: {scope}")

    def _latest_snapshot_date(
        self,
        snapshot_date: date | None = None,
        scope: str = "budget",
        edu_level: int = 2,
    ) -> date:
        if snapshot_date is not None:
            return snapshot_date
        # Последняя дата — среди источников своего уровня: если магистратура не
        # синкнулась в день, когда синкнулся бакалавриат, выгрузка магистратуры
        # берёт свою последнюю дату, а не пустую бакалаврскую.
        allowed = self._source_ids_for_level(edu_level)
        items = [
            item
            for item in self._repo_for_scope(scope).all()
            if item.direction_source_id in allowed
        ]
        if not items:
            return date.today()
        return max(
            items, key=lambda item: (item.snapshot_date, item.captured_at)
        ).snapshot_date

    def _snapshots_by_source(
        self, scope: str = "budget"
    ) -> dict[str, list[DailySnapshot]]:
        grouped: dict[str, list[DailySnapshot]] = {}
        for item in self._repo_for_scope(scope).all():
            grouped.setdefault(item.direction_source_id, []).append(item)
        for items in grouped.values():
            items.sort(key=lambda item: (item.snapshot_date, item.captured_at))
        return grouped

    def _source_ids_for_level(self, edu_level: int = 2) -> set[str]:
        # id источников выбранного уровня образования. Срезы обоих уровней лежат в
        # одних таблицах, поэтому по этому множеству фильтруем и строки, и дату/время.
        level = int(edu_level or 2)
        return {
            source.id
            for source in self._source_repository.list()
            if int(source.edu_level or 2) == level
        }

    def _ordered_sources(self, edu_level: int = 2):
        # Порядок программ в выгрузках задаётся PROGRAM_ORDER/MASTER_PROGRAM_ORDER;
        # несопоставленные источники сохраняют исходную сортировку (sort_order, name).
        # Фильтр по edu_level разделяет бакалавриат (2) и магистратуру (5).
        level = int(edu_level or 2)
        sources = [
            source
            for source in self._source_repository.list()
            if int(source.edu_level or 2) == level
        ]
        return sorted(
            sources,
            key=lambda source: (
                _program_sort_key(source.name, level),
                source.sort_order,
                source.name,
            ),
        )

    def _daily_rows(
        self, snapshot_date: date, scope: str = "budget", edu_level: int = 2
    ) -> list[list[object]]:
        grouped = self._snapshots_by_source(scope)
        row_builder = _snapshot_paid_row if scope == "paid" else _snapshot_budget_row
        rows: list[list[object]] = []
        for source in self._ordered_sources(edu_level):
            on_day = [
                item
                for item in grouped.get(source.id, [])
                if item.snapshot_date == snapshot_date
            ]
            snapshot = on_day[-1] if on_day else None
            rows.append(row_builder(source.name, snapshot))
        return rows

    def _latest_snapshots_for_date(
        self, snapshot_date: date, scope: str = "budget", edu_level: int = 2
    ) -> list[DailySnapshot]:
        allowed = self._source_ids_for_level(edu_level)
        latest_by_source: dict[str, DailySnapshot] = {}
        for item in self._repo_for_scope(scope).latest_for_day(snapshot_date):
            if item.direction_source_id not in allowed:
                continue
            current = latest_by_source.get(item.direction_source_id)
            if current is None or item.captured_at > current.captured_at:
                latest_by_source[item.direction_source_id] = item
        return list(latest_by_source.values())

    def _latest_captured_at_for_date(
        self, snapshot_date: date, scope: str = "budget", edu_level: int = 2
    ) -> datetime | None:
        items = self._latest_snapshots_for_date(snapshot_date, scope, edu_level)
        if not items:
            return None
        return max(item.captured_at for item in items)

    def _latest_source_updated_at_for_date(
        self, snapshot_date: date, scope: str = "budget", edu_level: int = 2
    ) -> datetime | None:
        items = [
            item.source_updated_at
            for item in self._latest_snapshots_for_date(snapshot_date, scope, edu_level)
            if item.source_updated_at is not None
        ]
        if not items:
            return self._latest_captured_at_for_date(snapshot_date, scope, edu_level)
        return max(items, key=_datetime_sort_key)

    def _daily_png_rows(
        self, snapshot_date: date, scope: str = "budget", edu_level: int = 2
    ) -> list[list[object]]:
        grouped = self._snapshots_by_source(scope)
        row_builder = (
            _snapshot_paid_delta_row if scope == "paid" else _snapshot_budget_delta_row
        )
        rows: list[list[object]] = []
        for source in self._ordered_sources(edu_level):
            items = grouped.get(source.id, [])
            on_or_before = [
                item for item in items if item.snapshot_date <= snapshot_date
            ]
            before = [item for item in items if item.snapshot_date < snapshot_date]
            snapshot = on_or_before[-1] if on_or_before else None
            previous = before[-1] if before else None
            rows.append(row_builder(source.name, snapshot, previous))
        return rows

    def _comparison_service(
        self, scope: str = "budget"
    ) -> ComparisonApplicationService:
        """Создаёт сервис сравнения для выбранного типа приёма."""
        # Локальный импорт предотвращает циклическую зависимость модулей.
        from application.services.comparison_application_service import (
            ComparisonApplicationService,
        )

        if scope == "paid":
            return ComparisonApplicationService(
                snapshot_repository=self._paid_snapshot_repository,
                historical_repository=self._historical_repository,
                source_repository=self._source_repository,
                metric_keys=PAID_METRIC_KEYS,
                admission_type="paid",
            )
        return ComparisonApplicationService(
            snapshot_repository=self._snapshot_repository,
            historical_repository=self._historical_repository,
            source_repository=self._source_repository,
        )

    def _comparison_rows(
        self, snapshot_date: date, baseline_year: int | None, scope: str = "budget"
    ) -> tuple[list[str], list[list[object]], int]:
        result = self._comparison_service(scope).compare_snapshot(
            snapshot_date, baseline_year
        )
        snapshot = result.get("snapshot") or {}
        resolved_year = int(
            snapshot.get("baseline_year")
            or ((snapshot_date.year - 1) if baseline_year is None else baseline_year)
        )
        headers = [
            "Метрика",
            "Текущее значение",
            str(resolved_year),
            f"Δ {resolved_year}",
        ]

        metric_keys, labels, _ = _comparison_labels(scope)
        total_values = (
            (result.get("total") or {}).get("values", {}) if result.get("total") else {}
        )
        rows: list[list[object]] = []
        for key in metric_keys:
            cell = total_values.get(key, {})
            rows.append(
                [
                    labels[key],
                    cell.get("current", 0),
                    cell.get("baseline", 0),
                    cell.get("delta", 0),
                ]
            )
        return headers, rows, resolved_year

    def _comparison_table_rows(
        self, snapshot_date: date, baseline_year: int | None, scope: str = "budget"
    ) -> tuple[list[str], list[list[object]], list[int], list[tuple[str, int]]]:
        """Rows/columns for PNG comparison, matching the comparison page delta matrix.

        Возвращает и column_groups: по одной группе на метрику, каждая шапка
        накрывает свою тройку годовых столбцов ("с 2025 / с 2024 / с 2023").
        """
        default_years = (
            PAID_COMPARISON_BASELINE_YEARS
            if scope == "paid"
            else COMPARISON_BASELINE_YEARS
        )
        requested_years = (
            (baseline_year,) if baseline_year is not None else default_years
        )
        results_by_year: dict[int, dict[str, object]] = {}
        resolved_years: list[int] = []
        comparison_service = self._comparison_service(scope)
        default_metric_keys, labels, group_labels = _comparison_labels(scope)
        for requested_year in requested_years:
            result = comparison_service.compare_snapshot(snapshot_date, requested_year)
            snapshot = result.get("snapshot") or {}
            resolved_year = int(snapshot.get("baseline_year") or requested_year)
            results_by_year[resolved_year] = result
            resolved_years.append(resolved_year)

        primary = (
            results_by_year[resolved_years[0]]
            if resolved_years
            else comparison_service.compare_snapshot(snapshot_date, None)
        )
        metrics = list(primary.get("metrics") or default_metric_keys)
        headers = ["Направление"]
        column_groups: list[tuple[str, int]] = []
        for key in metrics:
            label = group_labels.get(key, labels.get(key, key))
            column_groups.append((label, len(resolved_years)))
            headers.extend(str(year) for year in resolved_years)

        # Порядок направлений — как в бюджете/платке (PROGRAM_ORDER).
        directions = [
            item for item in (primary.get("directions") or []) if isinstance(item, dict)
        ]
        directions.sort(
            key=lambda item: (
                _program_sort_key(item.get("direction_name")),
                str(item.get("direction_name") or ""),
            )
        )

        rows: list[list[object]] = []
        for direction in directions:
            direction_id = str(direction.get("direction_source_id") or "")
            rows.append(
                [
                    direction.get("direction_name") or "",
                    *_comparison_delta_cells(
                        metrics, resolved_years, results_by_year, direction_id
                    ),
                ]
            )

        total = primary.get("total")
        if isinstance(total, dict):
            rows.append(
                [
                    total.get("direction_name") or "Итого",
                    *_comparison_delta_cells(
                        metrics, resolved_years, results_by_year, None
                    ),
                ]
            )

        return headers, rows, resolved_years, column_groups

    def file_payload(self, record: dict[str, object]) -> dict[str, object]:
        """Возвращает содержимое и метаданные файла."""
        file_path = Path(str(record["file_path"]))
        return {
            "file_name": file_path.name,
            "format": record.get("format"),
            "content_base64": base64.b64encode(file_path.read_bytes()).decode("ascii"),
        }

    def create_daily_export(
        self,
        format_name: str,
        snapshot_date: date | None = None,
        scope: str = "budget",
        edu_level: int = 2,
    ) -> dict[str, object]:
        logger.info(
            "creating daily export format=%s snapshot_date=%s scope=%s edu_level=%s",
            format_name,
            snapshot_date,
            scope,
            edu_level,
        )
        paid = self._repo_for_scope(scope) is self._paid_snapshot_repository
        master = int(edu_level or 2) == 5
        snapshot_date = self._latest_snapshot_date(snapshot_date, scope, edu_level)
        source_updated_at = self._latest_source_updated_at_for_date(
            snapshot_date, scope, edu_level
        )
        headers = DAILY_PAID_HEADERS if paid else DAILY_BUDGET_HEADERS
        if master:
            title = "Магистратура на ПЛАТНОЕ" if paid else "Магистратура на БЮДЖЕТ"
        else:
            title = "Статистика на ПЛАТНОЕ" if paid else "Статистика на БЮДЖЕТ"
        stamp = utcnow().strftime("%Y%m%d_%H%M%S")
        prefix = "mag" if master else "daily"
        filename = (
            f"{prefix}_paid_{snapshot_date.isoformat()}_{stamp}"
            if paid
            else f"{prefix}_{snapshot_date.isoformat()}_{stamp}"
        )
        if format_name == "xlsx":
            rows = self._daily_rows(snapshot_date, scope, edu_level)
            path = write_xlsx(
                self._storage_dir / f"{filename}.xlsx", title, headers, rows
            )
        elif format_name == "png":
            rows = self._daily_png_rows(snapshot_date, scope, edu_level)
            subtitle = _russian_snapshot_subtitle(source_updated_at)
            path = write_png_table(
                self._storage_dir / f"{filename}.png",
                title,
                headers,
                rows,
                subtitle=subtitle,
                green_columns={2} if paid else {2, 7},
                red_zero_columns={5, 6} if paid else {5, 6, 8},
                # Бюджет: "Заявлений на целевое" (кол. 8) краснеет при нуле, только
                # если "Целевых мест" (кол. 7) > 0 — иначе ноль ожидаем.
                red_zero_guards=None if paid else {8: 7},
            )
        else:
            raise ValueError(f"Unsupported format: {format_name}")
        return {
            "report_type": "daily_paid_stats" if paid else "daily_stats",
            "scope": "paid" if paid else "budget",
            "edu_level": int(edu_level or 2),
            "snapshot_date": snapshot_date.isoformat(),
            "source_updated_at": source_updated_at.isoformat()
            if source_updated_at is not None
            else None,
            "format": format_name,
            "file_path": str(path),
            "created_at": utcnow().isoformat(),
            "metadata_json": {"row_count": len(rows)},
        }

    def create_comparison_export(
        self,
        format_name: str,
        snapshot_date: date | None = None,
        baseline_year: int | None = None,
        scope: str = "budget",
    ) -> dict[str, object]:
        logger.info(
            "creating comparison export format=%s snapshot_date=%s baseline_year=%s scope=%s",
            format_name,
            snapshot_date,
            baseline_year,
            scope,
        )
        paid = scope == "paid"
        snapshot_date = self._latest_snapshot_date(snapshot_date, scope)
        source_updated_at = self._latest_source_updated_at_for_date(
            snapshot_date, scope
        )
        headers, rows, resolved_year = self._comparison_rows(
            snapshot_date, baseline_year, scope
        )
        stamp = utcnow().strftime("%Y%m%d_%H%M%S")
        prefix = "comparison_paid" if paid else "comparison"
        title_kind = "платки" if paid else "бюджета"
        filename = f"{prefix}_{snapshot_date.isoformat()}_{stamp}"
        if format_name == "xlsx":
            path = write_xlsx(
                self._storage_dir / f"{filename}.xlsx",
                f"Сравнение {title_kind} {snapshot_date.isoformat()}",
                headers,
                rows,
            )
        elif format_name == "png":
            headers, rows, resolved_years, column_groups = self._comparison_table_rows(
                snapshot_date, baseline_year, scope
            )
            year_label = ", ".join(str(year) for year in resolved_years)
            path = write_png_table(
                self._storage_dir / f"{filename}.png",
                f"Сравнение {title_kind} с {year_label}",
                headers,
                rows,
                subtitle=snapshot_date.strftime("%d.%m.%Y"),
                compact=True,
                column_groups=column_groups,
            )
        else:
            raise ValueError(f"Unsupported format: {format_name}")
        return {
            "report_type": "historical_comparison_paid"
            if paid
            else "historical_comparison",
            "scope": "paid" if paid else "budget",
            "snapshot_date": snapshot_date.isoformat(),
            "source_updated_at": source_updated_at.isoformat()
            if source_updated_at is not None
            else None,
            "format": format_name,
            "file_path": str(path),
            "created_at": utcnow().isoformat(),
            "metadata_json": {
                "baseline_year": resolved_year
                if format_name == "xlsx"
                else (resolved_years[0] if len(resolved_years) == 1 else None),
                "baseline_years": resolved_years
                if format_name == "png"
                else [resolved_year],
                "row_count": len(rows),
            },
        }
