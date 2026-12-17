from __future__ import annotations

import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from application.services.export_application_service import ExportApplicationService
from application.services.report_recipients import ReportRecipients
from application.services.site_update_application_service import (
    SiteUpdateApplicationService,
)
from core.database import reset_database
from domain.bot_settings import BotSettings
from domain.models import DailySnapshot, DirectionSource
from infrastructure.repositories.action_log_repository import ActionLogRepository
from infrastructure.repositories.bot_settings_repository import BotSettingsRepository
from infrastructure.repositories.historical_repository import HistoricalRepository
from infrastructure.repositories.site_update_repository import SiteUpdateRepository
from infrastructure.repositories.snapshot_repository import SnapshotRepository
from infrastructure.repositories.source_repository import SourceRepository


def _sync_result(
    source_id: str, checksum: str, source_updated_at: str | None = None
) -> dict[str, object]:
    return {
        "fetch": {"checksum": checksum},
        "snapshot": {
            "direction_source_id": source_id,
            "source_updated_at": source_updated_at,
        }
    }


class _StubMaxClient:
    def __init__(self) -> None:
        self.sent_files: list[dict[str, str]] = []

    def send_file(
        self, user_id: str, file_path: str, caption: str
    ) -> dict[str, object]:
        self.sent_files.append(
            {"user_id": user_id, "file_path": file_path, "caption": caption}
        )
        return {
            "user_id": user_id,
            "file_path": file_path,
            "caption": caption,
            "sent": True,
        }


class _StubRoleDirectory:
    """Каталог ролей вместо users-service."""

    def __init__(self, user_ids_by_role: dict[int, list[str]]) -> None:
        self._user_ids_by_role = user_ids_by_role

    def list_roles(self) -> list[dict[str, object]]:
        return [{"id": role_id} for role_id in sorted(self._user_ids_by_role)]

    def max_user_ids_for_roles(self, role_ids: list[int]) -> list[str]:
        user_ids: list[str] = []
        for role_id in role_ids:
            for user_id in self._user_ids_by_role.get(role_id, []):
                if user_id not in user_ids:
                    user_ids.append(user_id)
        return user_ids


class _BarrierSiteUpdateRepository(SiteUpdateRepository):
    def __init__(self, barrier: threading.Barrier) -> None:
        self._barrier = barrier

    def add_if_absent(
        self, payload: dict[str, object], state_key: str
    ) -> dict[str, object] | None:
        self._barrier.wait(timeout=5)
        return super().add_if_absent(payload, state_key)


class SiteUpdateServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        reset_database()

    def _seed(self) -> None:
        SourceRepository().upsert(
            DirectionSource(
                id="src-1",
                name="Fullstack",
                slug="fullstack",
                source_url="https://example.test",
                source_type="entrants_api",
                sort_order=1,
            )
        )
        SnapshotRepository().add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 7, 2),
                captured_at=datetime(2026, 7, 2, 10, 0, tzinfo=timezone.utc),
                source_updated_at=datetime(2026, 7, 2, 9, 55, tzinfo=timezone.utc),
                total_applications=7,
                priority_1_count=3,
                priority_2_count=2,
                consent_count=4,
                original_priority_1_count=1,
                original_priority_2_count=1,
            )
        )

    def _service(
        self,
        tmpdir: str,
        max_client: _StubMaxClient | None = None,
        site_update_repository: SiteUpdateRepository | None = None,
        user_ids_by_role: dict[int, list[str]] | None = None,
    ) -> SiteUpdateApplicationService:
        export_service = ExportApplicationService(
            snapshot_repository=SnapshotRepository(),
            source_repository=SourceRepository(),
            historical_repository=HistoricalRepository(),
            storage_dir=tmpdir,
        )
        return SiteUpdateApplicationService(
            site_update_repository=site_update_repository or SiteUpdateRepository(),
            source_repository=SourceRepository(),
            export_service=export_service,
            action_log_repository=ActionLogRepository(),
            bot_settings_repository=BotSettingsRepository(),
            max_client=max_client or _StubMaxClient(),
            storage_dir=tmpdir,
            report_recipients=ReportRecipients(
                role_directory=_StubRoleDirectory(user_ids_by_role or {})
            ),
        )

    def test_first_sync_records_baseline_update_with_png_and_dm_notification(
        self,
    ) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            max_client = _StubMaxClient()
            BotSettingsRepository().save(
                BotSettings(report_user_ids=["100200300", "400500600"])
            )
            service = self._service(tmpdir, max_client=max_client)
            result = service.record_update_if_changed(
                [_sync_result("src-1", "checksum-a", "2026-07-02T09:55:00+00:00")]
            )
            self.assertTrue(result["updated"])
            record = result["record"]
            self.assertEqual(
                [{"id": "src-1", "name": "Fullstack"}], record["changed_sources"]
            )
            self.assertEqual("2026-07-02T09:55:00+00:00", record["source_updated_at"])
            self.assertTrue(Path(str(record["file_path"])).exists())
            self.assertTrue(str(record["file_name"]).endswith(".png"))
            notification = record["max_notification"]
            self.assertTrue(notification["sent"])
            self.assertEqual(["100200300", "400500600"], notification["user_ids"])
            # Каждый пользователь получает ДВА отчёта: бюджет и платное.
            self.assertEqual(
                ["100200300", "100200300", "400500600", "400500600"],
                [item["user_id"] for item in max_client.sent_files],
            )
            self.assertTrue(
                all(
                    str(item["file_path"]).endswith(".png")
                    for item in max_client.sent_files
                )
            )
            captions = [str(item["caption"]) for item in max_client.sent_files]
            self.assertTrue(
                all(
                    caption.startswith("Обновление сайта ПК от ")
                    for caption in captions
                )
            )
            self.assertTrue(
                any("irip24.ru/stats/daily" in caption for caption in captions)
            )
            self.assertTrue(
                any("irip24.ru/stats/paid" in caption for caption in captions)
            )
            self.assertTrue(
                all(
                    "priem.mirea.ru/accepted-entrants-list" in caption
                    for caption in captions
                )
            )
            self.assertNotIn("source_state", record)

    def test_report_roles_receive_the_site_update_notification(self) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            max_client = _StubMaxClient()
            BotSettingsRepository().save(BotSettings(report_role_ids=[3]))
            service = self._service(
                tmpdir,
                max_client=max_client,
                user_ids_by_role={3: ["100200300"]},
            )
            result = service.record_update_if_changed(
                [_sync_result("src-1", "checksum-a")]
            )
            notification = result["record"]["max_notification"]
            self.assertTrue(notification["sent"])
            self.assertEqual(["100200300"], notification["user_ids"])
            self.assertEqual(2, len(max_client.sent_files))

    def test_disabled_site_update_reports_record_update_without_sending(self) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            max_client = _StubMaxClient()
            BotSettingsRepository().save(
                BotSettings(
                    report_user_ids=["100200300"], report_on_site_update=False
                )
            )
            service = self._service(tmpdir, max_client=max_client)
            result = service.record_update_if_changed(
                [_sync_result("src-1", "checksum-a")]
            )
            # Событие в истории обновлений остаётся, рассылки в ЛС нет.
            self.assertTrue(result["updated"])
            notification = result["record"]["max_notification"]
            self.assertFalse(notification["sent"])
            self.assertEqual("site_update_reports_disabled", notification["reason"])
            self.assertEqual([], max_client.sent_files)
            self.assertEqual(1, len(service.list_updates()))

    def test_same_checksum_does_not_record_second_update(self) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)
            first = service.record_update_if_changed(
                [_sync_result("src-1", "checksum-a")]
            )
            second = service.record_update_if_changed(
                [_sync_result("src-1", "checksum-a")]
            )
            self.assertTrue(first["updated"])
            self.assertFalse(second["updated"])
            self.assertEqual("no_changes", second["reason"])
            self.assertEqual(1, len(service.list_updates()))

    def test_concurrent_same_update_sends_only_one_notification(self) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            max_client = _StubMaxClient()
            BotSettingsRepository().save(BotSettings(report_user_ids=["100200300"]))
            barrier = threading.Barrier(2)
            services = [
                self._service(
                    tmpdir,
                    max_client=max_client,
                    site_update_repository=_BarrierSiteUpdateRepository(barrier),
                )
                for _ in range(2)
            ]

            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(
                    executor.map(
                        lambda service: service.record_update_if_changed(
                            [_sync_result("src-1", "checksum-a")]
                        ),
                        services,
                    )
                )

            self.assertEqual(1, sum(bool(result["updated"]) for result in results))
            self.assertEqual(1, SiteUpdateRepository().count())
            self.assertEqual(2, len(max_client.sent_files))

    def test_changed_checksum_records_new_update(self) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)
            service.record_update_if_changed([_sync_result("src-1", "checksum-a")])
            result = service.record_update_if_changed(
                [_sync_result("src-1", "checksum-b")]
            )
            self.assertTrue(result["updated"])
            updates = service.list_updates()
            self.assertEqual(2, len(updates))

            self.assertEqual(updates[0]["id"], result["record"]["id"])

    def test_return_to_earlier_state_records_a_new_update(self) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)
            service.record_update_if_changed([_sync_result("src-1", "checksum-a")])
            service.record_update_if_changed([_sync_result("src-1", "checksum-b")])
            result = service.record_update_if_changed(
                [_sync_result("src-1", "checksum-a")]
            )

            self.assertTrue(result["updated"])
            self.assertEqual(3, len(service.list_updates()))

    def test_empty_sync_results_do_nothing(self) -> None:
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)
            result = service.record_update_if_changed([])
            self.assertFalse(result["updated"])
            self.assertEqual("no_fetches", result["reason"])
            self.assertEqual(0, len(service.list_updates()))

    def test_download_png_returns_content(self) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)
            created = service.record_update_if_changed(
                [_sync_result("src-1", "checksum-a")]
            )
            update_id = int(created["record"]["id"])
            payload = service.download_png(update_id)
            self.assertEqual(update_id, payload["id"])
            self.assertEqual("png", payload["format"])
            self.assertGreater(len(str(payload["content_base64"])), 100)

    def test_download_png_rejects_unknown_id(self) -> None:
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)
            payload = service.download_png(999)
            self.assertEqual({"error": "Обновление сайта не найдено"}, payload)
