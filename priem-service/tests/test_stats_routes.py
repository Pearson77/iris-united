from __future__ import annotations

import sys
from datetime import date, datetime, timezone
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core.database import reset_database
from domain.models import DailySnapshot, DirectionSource
from application.services.stats_application_service import StatsApplicationService
from infrastructure.repositories.snapshot_repository import SnapshotRepository
from infrastructure.repositories.source_repository import SourceRepository


class StatsRoutesTest(unittest.TestCase):
    def setUp(self) -> None:
        reset_database()

    def test_daily_range_returns_only_latest_snapshot_per_source_and_day(self) -> None:
        repository = SnapshotRepository()
        repository.add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 6, 28),
                captured_at=datetime(2026, 6, 28, 9, 0, tzinfo=timezone.utc),
                source_updated_at=None,
                total_applications=5,
                priority_1_count=2,
                priority_2_count=1,
                consent_count=3,
                original_priority_1_count=1,
                original_priority_2_count=1,
            )
        )
        repository.add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 6, 28),
                captured_at=datetime(2026, 6, 28, 12, 0, tzinfo=timezone.utc),
                source_updated_at=None,
                total_applications=8,
                priority_1_count=3,
                priority_2_count=2,
                consent_count=4,
                original_priority_1_count=2,
                original_priority_2_count=1,
                consent_priority_1_count=2,
                consent_priority_2_count=1,
                plan=20,
                target_plan=4,
                target_applications=3,
            )
        )
        repository.add(
            DailySnapshot(
                direction_source_id="src-2",
                snapshot_date=date(2026, 6, 28),
                captured_at=datetime(2026, 6, 28, 10, 0, tzinfo=timezone.utc),
                source_updated_at=None,
                total_applications=6,
                priority_1_count=2,
                priority_2_count=2,
                consent_count=3,
                original_priority_1_count=1,
                original_priority_2_count=1,
            )
        )
        SourceRepository().replace_all(
            [
                DirectionSource(
                    id="src-1",
                    name="Source 1",
                    slug="src-1",
                    source_url="https://example.test/1",
                    source_type="entrants_api",
                ),
                DirectionSource(
                    id="src-2",
                    name="Source 2",
                    slug="src-2",
                    source_url="https://example.test/2",
                    source_type="entrants_api",
                ),
            ]
        )

        result = StatsApplicationService(repository, SourceRepository()).daily_range(
            date(2026, 6, 28), date(2026, 6, 28)
        )["items"]

        self.assertEqual(2, len(result))
        self.assertEqual(
            ["src-1", "src-2"], [item["direction_source_id"] for item in result]
        )
        self.assertEqual(8, result[0]["total_applications"])
        self.assertEqual(20, result[0]["plan"])
        self.assertEqual(2, result[0]["consent_priority_1_count"])
        self.assertEqual(1, result[0]["consent_priority_2_count"])
        self.assertEqual(4, result[0]["target_plan"])
        self.assertEqual(3, result[0]["target_applications"])
        self.assertEqual("2026-06-28T12:00:00+00:00", result[0]["captured_at"])

    def test_direction_detail_uses_latest_snapshot(self) -> None:
        SnapshotRepository().add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 6, 27),
                captured_at=datetime(2026, 6, 27, 9, 0, tzinfo=timezone.utc),
                source_updated_at=None,
                total_applications=5,
                priority_1_count=2,
                priority_2_count=1,
                consent_count=3,
                original_priority_1_count=1,
                original_priority_2_count=1,
                consent_priority_1_count=1,
                consent_priority_2_count=1,
                plan=12,
                target_plan=2,
                target_applications=1,
            )
        )
        detail = StatsApplicationService(
            SnapshotRepository(), SourceRepository()
        ).direction_detail("src-1")
        self.assertEqual("src-1", detail["source_id"])
        self.assertEqual(1, len(detail["items"]))
        self.assertEqual(5, detail["latest"]["total_applications"])
        self.assertEqual(12, detail["latest"]["plan"])
        self.assertEqual(1, detail["latest"]["consent_priority_1_count"])
        self.assertEqual(1, detail["latest"]["target_applications"])

    def test_final_period_uses_fixed_inclusive_dates(self) -> None:
        SourceRepository().upsert(
            DirectionSource(
                id="src-1",
                name="Source 1",
                slug="src-1",
                source_url="https://example.test/1",
                source_type="entrants_api",
            )
        )
        repository = SnapshotRepository()
        for snapshot_date, total in (
            (date(2026, 7, 11), 4),
            (date(2026, 7, 12), 5),
            (date(2026, 8, 12), 0),
            (date(2026, 8, 13), 9),
        ):
            repository.add(
                DailySnapshot(
                    direction_source_id="src-1",
                    snapshot_date=snapshot_date,
                    captured_at=datetime(
                        snapshot_date.year,
                        snapshot_date.month,
                        snapshot_date.day,
                        12,
                        tzinfo=timezone.utc,
                    ),
                    source_updated_at=None,
                    total_applications=total,
                    priority_1_count=total,
                    priority_2_count=0,
                    consent_count=0,
                    original_priority_1_count=0,
                    original_priority_2_count=0,
                )
            )

        result = StatsApplicationService(
            repository, SourceRepository()
        ).final_period()

        self.assertEqual("2026-07-12", result["from"])
        self.assertEqual("2026-08-12", result["to"])
        self.assertEqual(
            ["2026-07-12", "2026-08-12"],
            [item["snapshot_date"] for item in result["items"]],
        )
