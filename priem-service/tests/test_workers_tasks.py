from __future__ import annotations

import asyncio
import json
import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from domain.bot_settings import BotSettings
from domain.models import DailySnapshot, DirectionSource
from workers.tasks import (
    scheduled_cycle_task,
    scheduled_daily_report_task,
    sync_all_sources_task,
)


class WorkerTasksTest(unittest.TestCase):
    def test_sync_all_sources_task_returns_json_safe_results(self) -> None:
        snapshot = DailySnapshot(
            direction_source_id="src-1",
            snapshot_date=date(2026, 7, 2),
            captured_at=datetime(2026, 7, 2, 10, 0, tzinfo=timezone.utc),
            source_updated_at=datetime(2026, 7, 2, 9, 30, tzinfo=timezone.utc),
            total_applications=1,
            priority_1_count=1,
            priority_2_count=0,
            consent_count=1,
            original_priority_1_count=1,
            original_priority_2_count=0,
        )
        with (
            patch("workers.tasks.get_sync_application_service") as mocked_service,
            patch(
                "workers.tasks.get_settings",
                return_value=SimpleNamespace(admission_sync_enabled=True),
            ),
            patch("workers.tasks._invalidate_sync_cache") as mocked_invalidate,
            patch("workers.tasks._record_site_update", return_value={"updated": False}),
        ):
            mocked_service.return_value.run_all.return_value = {
                "results": [
                    {
                        "snapshot": snapshot,
                        "fetch": {
                            "url": "https://example.test",
                            "status_code": 200,
                            "checksum": "abc",
                        },
                    }
                ],
                "requested_at": "2026-06-27T00:00:00+00:00",
            }
            result = asyncio.run(sync_all_sources_task())
        json.dumps(result)
        self.assertEqual(1, len(result["results"]))
        self.assertEqual(
            "2026-07-02", result["results"][0]["snapshot"]["snapshot_date"]
        )
        self.assertEqual("abc", result["results"][0]["fetch"]["checksum"])
        mocked_invalidate.assert_called_once_with()

    def test_scheduled_daily_report_skips_when_sync_fails(self) -> None:
        DirectionSource(
            id="src-1",
            name="Test",
            slug="test",
            source_url="https://example.test",
            source_type="entrants_api",
        )
        sync_service = SimpleNamespace(
            run_all=lambda: {
                "results": [],
                "requested_at": "2026-06-27T00:00:00+00:00",
            },
            enabled_sources_count=lambda: 1,
        )
        bot_service = SimpleNamespace(
            get_settings_model=lambda: BotSettings(
                enabled=True,
                schedule_enabled=True,
                schedule_time="23:55",
                report_format="png",
                report_user_ids=["12345"],
                allowed_chat_ids=[],
                send_on_failed_sync=True,
            ),
            send_alert=lambda *args, **kwargs: {"sent": True},
            send_daily=lambda *args, **kwargs: {"sent": True},
        )
        with (
            patch(
                "workers.tasks.get_settings",
                return_value=SimpleNamespace(admission_sync_enabled=True),
            ),
            patch(
                "workers.tasks.get_sync_application_service", return_value=sync_service
            ),
            patch(
                "workers.tasks.get_bot_application_service", return_value=bot_service
            ),
        ):
            result = asyncio.run(scheduled_daily_report_task())
        self.assertFalse(result["sent"])
        self.assertEqual("sync_failed", result["reason"])

    def test_scheduled_cycle_task_sends_once_per_day(self) -> None:
        DirectionSource(
            id="src-1",
            name="Test",
            slug="test",
            source_url="https://example.test",
            source_type="entrants_api",
        )
        sync_service = SimpleNamespace(
            run_all=lambda: {
                "results": [{"snapshot": {"id": 1}}],
                "requested_at": "2026-06-27T00:00:00+00:00",
            },
            latest_snapshot_captured_at=lambda: None,
            enabled_sources_count=lambda: 1,
        )
        bot_settings = BotSettings(
            enabled=True,
            schedule_enabled=True,
            schedule_time="23:55",
            report_format="png",
            report_user_ids=["12345"],
            allowed_chat_ids=[],
            send_on_failed_sync=False,
            last_report_snapshot_date=None,
        )
        bot_service = SimpleNamespace(
            get_settings_model=lambda: bot_settings,
            send_daily=lambda *args, **kwargs: {"sent": True, "user_ids": ["12345"]},
            update_settings_model=lambda settings: settings,
        )
        settings = SimpleNamespace(
            admission_sync_enabled=True,
            sync_interval_seconds=900,
            final_snapshot_time="23:55",
            app_timezone="Europe/Moscow",
        )
        with (
            patch(
                "workers.tasks.get_sync_application_service", return_value=sync_service
            ),
            patch(
                "workers.tasks.get_bot_application_service", return_value=bot_service
            ),
            patch("workers.tasks.get_settings", return_value=settings),
            patch(
                "workers.tasks.utcnow",
                return_value=datetime(2026, 6, 27, 20, 56, tzinfo=timezone.utc),
            ),
        ):
            result = asyncio.run(scheduled_cycle_task())
        self.assertTrue(result["schedule"]["should_sync"])
        self.assertTrue(result["schedule"]["should_send_report"])
        self.assertIn("report", result)

    def test_closed_campaign_skips_queued_sync_without_resolving_service(self) -> None:
        with (
            patch(
                "workers.tasks.get_settings",
                return_value=SimpleNamespace(admission_sync_enabled=False),
            ),
            patch("workers.tasks.get_sync_application_service") as mocked_service,
        ):
            result = asyncio.run(sync_all_sources_task())

        self.assertTrue(result["disabled"])
        self.assertEqual("admission_campaign_closed", result["reason"])
        mocked_service.assert_not_called()
