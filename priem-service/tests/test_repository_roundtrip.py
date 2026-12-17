from __future__ import annotations

import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core.database import reset_database
from domain.models import DailySnapshot, DirectionSource
from infrastructure.repositories.snapshot_repository import SnapshotRepository
from infrastructure.repositories.source_repository import SourceRepository


class RepositoryRoundtripTest(unittest.TestCase):
    def setUp(self) -> None:
        reset_database()

    def test_source_and_snapshot_roundtrip_through_repository(self) -> None:
        """Проверяет сохранение источника и снимка через рабочий слой данных."""
        source = DirectionSource(
            id="src-rt",
            name="Roundtrip",
            slug="roundtrip",
            source_url="https://example.test",
            source_type="entrants_api",
            sort_order=2,
        )
        persisted_source = SourceRepository().upsert(source)
        self.assertEqual("src-rt", persisted_source.id)
        self.assertEqual("Roundtrip", SourceRepository().get("src-rt").name)

        snapshot = DailySnapshot(
            direction_source_id="src-rt",
            snapshot_date=date(2026, 6, 27),
            captured_at=datetime(2026, 6, 27, 10, 0, tzinfo=timezone.utc),
            source_updated_at=None,
            total_applications=7,
            priority_1_count=3,
            priority_2_count=2,
            consent_count=4,
            original_priority_1_count=1,
            original_priority_2_count=1,
        )
        persisted_snapshot = SnapshotRepository().add(snapshot)
        self.assertEqual(7, persisted_snapshot.total_applications)
        self.assertEqual(1, SnapshotRepository().count())
        self.assertEqual(1, len(SnapshotRepository().list_by_source("src-rt")))
        self.assertEqual(1, len(SnapshotRepository().list_by_date(date(2026, 6, 27))))
        self.assertEqual(snapshot, SnapshotRepository().latest())
