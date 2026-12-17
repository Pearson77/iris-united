from __future__ import annotations

import sys
from pathlib import Path
from datetime import date, datetime, timezone
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from domain.metrics import calculate_daily_metrics, map_entrant_row, snapshot_delta


class DailyMetricsTest(unittest.TestCase):
    def test_calculates_expected_counts(self) -> None:
        entrants = [
            map_entrant_row({"id": "1", "priority": 1, "accepted": 1, "iHP": 1}),
            map_entrant_row({"id": "2", "priority": 2, "accepted": 0, "iHPO": 1}),
            map_entrant_row(
                {"id": "3", "priority": 1, "accepted": 1, "iHP": 0, "iHPO": 0, "pc": 1}
            ),
        ]
        snapshot = calculate_daily_metrics(
            "source-1",
            date(2026, 6, 27),
            datetime(2026, 6, 27, 12, 0, tzinfo=timezone.utc),
            entrants,
            plan=25,
            target_plan=4,
            target_applications=1,
            app_original_count=2,
        )
        self.assertEqual(3, snapshot.total_applications)
        self.assertEqual(25, snapshot.plan)
        self.assertEqual(2, snapshot.priority_1_count)
        self.assertEqual(1, snapshot.priority_2_count)
        self.assertEqual(2, snapshot.consent_count)
        self.assertEqual(2, snapshot.consent_priority_1_count)
        self.assertEqual(0, snapshot.consent_priority_2_count)
        self.assertEqual(1, snapshot.original_priority_1_count)
        self.assertEqual(1, snapshot.original_priority_2_count)
        self.assertEqual(4, snapshot.target_plan)
        self.assertEqual(1, snapshot.target_applications)
        self.assertEqual("verified", snapshot.verification_status)

    def test_delta_against_previous_day(self) -> None:
        current = calculate_daily_metrics(
            "source-1",
            date(2026, 6, 27),
            datetime(2026, 6, 27, 12, 0, tzinfo=timezone.utc),
            [map_entrant_row({"id": "1", "priority": 1, "accepted": 1, "iHP": 1})],
        )
        previous = calculate_daily_metrics(
            "source-1",
            date(2026, 6, 26),
            datetime(2026, 6, 26, 12, 0, tzinfo=timezone.utc),
            [],
        )
        self.assertEqual(1, snapshot_delta(current, previous, "total_applications"))
        self.assertEqual(1, snapshot_delta(current, previous, "priority_1_count"))

    def test_target_applications_are_not_derived_from_entrant_flags(self) -> None:
        entrants = [
            map_entrant_row({"id": "1", "priority": 1, "accepted": 1, "pc": 1}),
            map_entrant_row({"id": "2", "priority": 2, "accepted": 0, "ioi": 1}),
        ]
        snapshot = calculate_daily_metrics(
            "source-1",
            date(2026, 6, 27),
            datetime(2026, 6, 27, 12, 0, tzinfo=timezone.utc),
            entrants,
            target_plan=0,
        )
        self.assertEqual(0, snapshot.target_plan)
        self.assertEqual(0, snapshot.target_applications)

    def test_zero_target_plan_overrides_explicit_target_applications(self) -> None:
        snapshot = calculate_daily_metrics(
            "source-1",
            date(2026, 6, 27),
            datetime(2026, 6, 27, 12, 0, tzinfo=timezone.utc),
            [],
            target_plan=0,
            target_applications=5,
        )
        self.assertEqual(0, snapshot.target_plan)
        self.assertEqual(0, snapshot.target_applications)

    def test_missing_target_plan_does_not_invent_target_applications(self) -> None:
        entrants = [map_entrant_row({"id": "1", "priority": 1, "pc": 1})]
        snapshot = calculate_daily_metrics(
            "source-1",
            date(2026, 6, 27),
            datetime(2026, 6, 27, 12, 0, tzinfo=timezone.utc),
            entrants,
        )
        self.assertIsNone(snapshot.target_plan)
        self.assertEqual(0, snapshot.target_applications)
