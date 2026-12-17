from __future__ import annotations

import logging
from datetime import date
from typing import Sequence

from application.interfaces.repositories import (
    HistoricalRepositoryProtocol,
    SnapshotRepositoryProtocol,
    SourceRepositoryProtocol,
)
from domain.comparison import METRIC_KEYS, same_day_baseline_index
from domain.models import DailySnapshot

logger = logging.getLogger(__name__)

ZERO_DELTA_METRIC_KEYS = {"target_plan", "target_applications"}


def _metric_value(snapshot: DailySnapshot, metric_key: str) -> int:
    value = getattr(snapshot, metric_key, None)
    return 0 if value is None else int(value)


def _delta(metric_key: str, current: int, baseline: int) -> int:
    if metric_key in ZERO_DELTA_METRIC_KEYS:
        return 0
    return current - baseline


class ComparisonApplicationService:
    def __init__(
        self,
        snapshot_repository: SnapshotRepositoryProtocol,
        historical_repository: HistoricalRepositoryProtocol,
        source_repository: SourceRepositoryProtocol,
        metric_keys: Sequence[str] = METRIC_KEYS,
        admission_type: str = "budget",
    ) -> None:
        self._snapshot_repository = snapshot_repository
        self._historical_repository = historical_repository
        self._source_repository = source_repository
        # Бюджет по умолчанию; платковый инстанс задаёт свой набор метрик и
        # admission_type, чтобы читать платковые baseline и срезы платного приёма.
        self._metric_keys: tuple[str, ...] = tuple(metric_keys)
        self._admission_type = admission_type

    def _latest_snapshot_per_direction(
        self, snapshot_date: date
    ) -> dict[str, DailySnapshot]:
        latest: dict[str, DailySnapshot] = {}
        for item in self._snapshot_repository.list_by_date(snapshot_date):
            current = latest.get(item.direction_source_id)
            if current is None or item.captured_at > current.captured_at:
                latest[item.direction_source_id] = item
        return latest

    def _direction_names(self) -> dict[str, str]:
        return {source.id: source.name for source in self._source_repository.list()}

    def _master_source_ids(self) -> set[str]:
        """Источники магистратуры (edu_level == 5) — их исключаем из сравнения по
        годам: таблица показывает только направления бакалавриата."""
        return {
            source.id
            for source in self._source_repository.list()
            if getattr(source, "edu_level", None) == 5
        }

    def compare_snapshot(
        self,
        snapshot_date: date | None = None,
        baseline_year: int | None = None,
    ) -> dict[str, object]:
        logger.info(
            "building comparison snapshot_date=%s baseline_year=%s",
            snapshot_date,
            baseline_year,
        )
        if snapshot_date is None:
            latest = self._snapshot_repository.latest()
            if latest is None:
                return {
                    "snapshot": None,
                    "metrics": list(self._metric_keys),
                    "directions": [],
                    "total": None,
                }
            snapshot_date = latest.snapshot_date

        if baseline_year is None:
            baseline_year = snapshot_date.year - 1

        latest_per_direction = self._latest_snapshot_per_direction(snapshot_date)
        names = self._direction_names()
        master_source_ids = self._master_source_ids()
        baseline_index = same_day_baseline_index(
            self._historical_repository.list_for_day(
                snapshot_date, baseline_year, self._admission_type
            ),
            snapshot_date,
            baseline_year,
            self._admission_type,
        )

        directions: list[dict[str, object]] = []
        totals_current: dict[str, int] = dict.fromkeys(self._metric_keys, 0)
        totals_baseline: dict[str, int] = dict.fromkeys(self._metric_keys, 0)
        # Есть ли за выбранный год хоть какие-то исторические данные по метрике —
        # если нет, в тоталах ставим прочерк (None), а не 0.
        totals_has_baseline: dict[str, bool] = dict.fromkeys(self._metric_keys, False)

        for source_id, snapshot in sorted(
            latest_per_direction.items(), key=lambda kv: names.get(kv[0], kv[0])
        ):
            if source_id in master_source_ids:
                continue
            direction_name = names.get(source_id, source_id)
            values: dict[str, dict[str, int | None]] = {}
            for metric_key in self._metric_keys:
                current = _metric_value(snapshot, metric_key)
                # Отсутствие записи в baseline_index означает «данных за этот год
                # нет» — тогда baseline/delta = None (на фронте это прочерк),
                # чтобы не показывать ложную дельту относительно нуля.
                if (direction_name, metric_key) in baseline_index:
                    baseline: int | None = int(
                        baseline_index[(direction_name, metric_key)]
                    )
                    delta: int | None = _delta(metric_key, current, baseline)
                    totals_baseline[metric_key] += baseline
                    totals_has_baseline[metric_key] = True
                else:
                    baseline = None
                    delta = None
                values[metric_key] = {
                    "current": current,
                    "baseline": baseline,
                    "delta": delta,
                }
                totals_current[metric_key] += current
            directions.append(
                {
                    "direction_source_id": source_id,
                    "direction_name": direction_name,
                    "values": values,
                }
            )

        total_values: dict[str, dict[str, int | None]] = {}
        for metric_key in self._metric_keys:
            if totals_has_baseline[metric_key]:
                total_baseline: int | None = totals_baseline[metric_key]
                total_delta: int | None = _delta(
                    metric_key, totals_current[metric_key], totals_baseline[metric_key]
                )
            else:
                total_baseline = None
                total_delta = None
            total_values[metric_key] = {
                "current": totals_current[metric_key],
                "baseline": total_baseline,
                "delta": total_delta,
            }

        return {
            "snapshot": {
                "snapshot_date": snapshot_date.isoformat(),
                "source_count": len(directions),
                "baseline_year": baseline_year,
                "baseline_date": date(
                    baseline_year, snapshot_date.month, snapshot_date.day
                ).isoformat(),
            },
            "metrics": list(self._metric_keys),
            "directions": directions,
            "total": {"direction_name": "Итого", "values": total_values},
        }
