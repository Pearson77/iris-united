from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from workers.scheduler import decide_schedule, is_after_cutoff, should_sync


class SchedulerTest(unittest.TestCase):
    def test_should_sync_uses_interval(self) -> None:
        now = datetime(2026, 6, 27, 10, 0, tzinfo=timezone.utc)
        self.assertFalse(should_sync(now - timedelta(seconds=30), now, 900))
        self.assertTrue(should_sync(now - timedelta(seconds=901), now, 900))

    def test_cutoff_is_timezone_aware(self) -> None:
        now = datetime(2026, 6, 27, 20, 56, tzinfo=timezone.utc)
        self.assertTrue(is_after_cutoff(now, "23:55", "Europe/Moscow"))

    def test_decide_schedule_reports_both_flags(self) -> None:
        now = datetime(2026, 6, 27, 20, 56, tzinfo=timezone.utc)
        decision = decide_schedule(
            last_sync_at=None,
            now=now,
            interval_seconds=900,
            final_snapshot_time="23:55",
            timezone_name="Europe/Moscow",
        )
        self.assertTrue(decision.should_sync)
        self.assertTrue(decision.should_send_report)
