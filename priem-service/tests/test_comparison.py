from __future__ import annotations

import sys
from pathlib import Path
from datetime import date
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from datetime import datetime, timezone

from domain.models import DailySnapshot, DirectionSource, HistoricalBaseline
from domain.comparison import PAID_METRIC_KEYS, build_historical_comparison
from core.database import reset_database
from application.services.comparison_application_service import (
    ComparisonApplicationService,
)
from infrastructure.repositories.historical_repository import HistoricalRepository
from infrastructure.repositories.snapshot_repository import (
    PaidSnapshotRepository,
    SnapshotRepository,
)
from infrastructure.repositories.source_repository import SourceRepository

# Метрики, которые НЕ участвуют в сравнении по годам (эталон изобр. 2/4): число мест
# (plan), целевые и «оригиналы» (в сравнении «Подлинник и 1/2» = consent_priority_*,
# т.е. согласие по приоритетам, а не original_priority_*).
REMOVED_COMPARISON_METRICS = {
    "plan",
    "original_priority_1_count",
    "original_priority_2_count",
    "target_plan",
    "target_applications",
}


class ComparisonTest(unittest.TestCase):
    def test_builds_deltas_for_2024_and_2023(self) -> None:
        baselines = [
            HistoricalBaseline(
                None,
                2024,
                date(2024, 6, 27),
                "Fullstack",
                None,
                "total_applications",
                10,
            ),
            HistoricalBaseline(
                None,
                2023,
                date(2023, 6, 27),
                "Fullstack",
                None,
                "total_applications",
                8,
            ),
        ]
        comparison = build_historical_comparison({"total_applications": 13}, baselines)
        self.assertEqual(3, comparison["total_applications"].delta_to_2024)
        self.assertEqual(5, comparison["total_applications"].delta_to_2023)


class SameDayComparisonServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        reset_database()

    def _source(self, source_id: str, name: str) -> None:
        SourceRepository().upsert(
            DirectionSource(
                id=source_id,
                name=name,
                slug=source_id,
                source_url="https://x",
                source_type="entrants_api",
            )
        )

    def _snapshot(
        self,
        source_id: str,
        hour: int,
        total: int,
        *,
        target_plan: int = 0,
        target_applications: int = 0,
    ) -> DailySnapshot:
        return DailySnapshot(
            direction_source_id=source_id,
            snapshot_date=date(2026, 7, 20),
            captured_at=datetime(2026, 7, 20, hour, 0, tzinfo=timezone.utc),
            source_updated_at=None,
            total_applications=total,
            priority_1_count=0,
            priority_2_count=0,
            consent_count=0,
            original_priority_1_count=0,
            original_priority_2_count=0,
            target_plan=target_plan,
            target_applications=target_applications,
        )

    def test_per_direction_same_day_last_year_with_dedup_and_total(self) -> None:
        self._source("a", "Фуллстек разработка")
        self._source("b", "Наноэлектроника")

        SnapshotRepository().add(self._snapshot("a", 9, 100))
        SnapshotRepository().add(
            self._snapshot("a", 15, 130, target_plan=4, target_applications=2)
        )
        SnapshotRepository().add(
            self._snapshot("b", 12, 40, target_plan=20, target_applications=3)
        )
        HistoricalRepository().add_many(
            [
                HistoricalBaseline(
                    None,
                    2025,
                    date(2025, 7, 20),
                    "Фуллстек разработка",
                    None,
                    "total_applications",
                    90,
                ),
                HistoricalBaseline(
                    None,
                    2025,
                    date(2025, 7, 20),
                    "Наноэлектроника",
                    None,
                    "total_applications",
                    55,
                ),
                HistoricalBaseline(
                    None,
                    2025,
                    date(2025, 7, 20),
                    "Фуллстек разработка",
                    None,
                    "target_plan",
                    1,
                ),
                HistoricalBaseline(
                    None,
                    2025,
                    date(2025, 7, 20),
                    "Фуллстек разработка",
                    None,
                    "target_applications",
                    9,
                ),
                HistoricalBaseline(
                    None,
                    2025,
                    date(2025, 7, 20),
                    "Наноэлектроника",
                    None,
                    "target_plan",
                    2,
                ),
                HistoricalBaseline(
                    None,
                    2025,
                    date(2025, 7, 20),
                    "Наноэлектроника",
                    None,
                    "target_applications",
                    8,
                ),
                HistoricalBaseline(
                    None,
                    2025,
                    date(2025, 7, 19),
                    "Фуллстек разработка",
                    None,
                    "total_applications",
                    1,
                ),
            ]
        )
        service = ComparisonApplicationService(
            snapshot_repository=SnapshotRepository(),
            historical_repository=HistoricalRepository(),
            source_repository=SourceRepository(),
        )
        result = service.compare_snapshot(date(2026, 7, 20))

        self.assertEqual(2025, result["snapshot"]["baseline_year"])
        self.assertEqual("2025-07-20", result["snapshot"]["baseline_date"])
        self.assertTrue(REMOVED_COMPARISON_METRICS.isdisjoint(result["metrics"]))
        by_name = {d["direction_name"]: d for d in result["directions"]}
        fs = by_name["Фуллстек разработка"]["values"]["total_applications"]
        self.assertEqual(130, fs["current"])
        self.assertEqual(90, fs["baseline"])
        self.assertEqual(40, fs["delta"])
        self.assertTrue(
            all(isinstance(fs[key], int) for key in ("current", "baseline", "delta"))
        )
        total = result["total"]["values"]["total_applications"]
        self.assertEqual(170, total["current"])  # 130 + 40
        self.assertEqual(145, total["baseline"])  # 90 + 55
        self.assertEqual(25, total["delta"])
        # Целевые метрики (target_plan/target_applications) исключены из сравнения.
        self.assertNotIn("target_plan", by_name["Фуллстек разработка"]["values"])
        self.assertNotIn(
            "target_applications", by_name["Фуллстек разработка"]["values"]
        )
        # Историю в этом тесте задали только по total_applications; у остальных
        # сравниваемых метрик данных за год нет -> baseline/delta = None (прочерк).
        metrics_with_baseline = {"total_applications"}
        for direction in result["directions"]:
            for metric_key, values in direction["values"].items():
                self.assertIsNotNone(values["current"])
                self.assertIsInstance(values["current"], int)
                if metric_key in metrics_with_baseline:
                    self.assertIsNotNone(values["baseline"])
                    self.assertIsNotNone(values["delta"])
                    self.assertTrue(
                        all(
                            isinstance(values[key], int)
                            for key in ("baseline", "delta")
                        )
                    )
                else:
                    self.assertIsNone(values["baseline"])
                    self.assertIsNone(values["delta"])


class PaidComparisonServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        reset_database()

    def _source(self, source_id: str, name: str) -> None:
        SourceRepository().upsert(
            DirectionSource(
                id=source_id,
                name=name,
                slug=source_id,
                source_url="https://x",
                source_type="entrants_api",
            )
        )

    def _paid_snapshot(self, source_id: str, total: int, plan: int) -> DailySnapshot:
        return DailySnapshot(
            direction_source_id=source_id,
            snapshot_date=date(2026, 7, 20),
            captured_at=datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc),
            source_updated_at=None,
            total_applications=total,
            priority_1_count=0,
            priority_2_count=0,
            consent_count=0,
            original_priority_1_count=0,
            original_priority_2_count=0,
            plan=plan,
        )

    def test_paid_comparison_uses_paid_snapshots_and_paid_baseline(self) -> None:
        self._source("a", "Фуллстек разработка")
        # Платковый срез живёт в отдельной таблице; бюджетный срез не должен влиять.
        PaidSnapshotRepository().add(self._paid_snapshot("a", total=120, plan=50))
        SnapshotRepository().add(self._paid_snapshot("a", total=999, plan=999))
        HistoricalRepository().add_many(
            [
                # Платковый baseline того же дня прошлого года.
                HistoricalBaseline(
                    None,
                    2025,
                    date(2025, 7, 20),
                    "Фуллстек разработка",
                    None,
                    "total_applications",
                    100,
                    admission_type="paid",
                ),
                HistoricalBaseline(
                    None,
                    2025,
                    date(2025, 7, 20),
                    "Фуллстек разработка",
                    None,
                    "plan",
                    45,
                    admission_type="paid",
                ),
                # Бюджетный baseline того же дня — платка его игнорирует.
                HistoricalBaseline(
                    None,
                    2025,
                    date(2025, 7, 20),
                    "Фуллстек разработка",
                    None,
                    "total_applications",
                    5,
                    admission_type="budget",
                ),
            ]
        )
        service = ComparisonApplicationService(
            snapshot_repository=PaidSnapshotRepository(),
            historical_repository=HistoricalRepository(),
            source_repository=SourceRepository(),
            metric_keys=PAID_METRIC_KEYS,
            admission_type="paid",
        )
        result = service.compare_snapshot(date(2026, 7, 20))

        self.assertEqual(list(PAID_METRIC_KEYS), result["metrics"])
        values = result["directions"][0]["values"]
        # Текущее платковое значение против платкового baseline (100), не бюджетного (5).
        self.assertEqual(120, values["total_applications"]["current"])
        self.assertEqual(100, values["total_applications"]["baseline"])
        self.assertEqual(20, values["total_applications"]["delta"])
        # «Число мест» (plan) исключено из сравнения; вместо него сравниваются
        # «подлинники» по приоритетам = consent_priority_* (эталон изобр. 4).
        self.assertNotIn("plan", values)
        self.assertIn("consent_priority_1_count", values)
        self.assertIn("consent_priority_2_count", values)
