from __future__ import annotations

import sys
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core.database import reset_database
from domain.bot_settings import BotSettings
from domain.models import DailySnapshot, DirectionSource, HistoricalBaseline
from application.services.bot_application_service import BotApplicationService
from application.services.export_application_service import ExportApplicationService
from application.services.report_recipients import ReportRecipients
from infrastructure.repositories.action_log_repository import ActionLogRepository
from infrastructure.repositories.bot_settings_repository import BotSettingsRepository
from infrastructure.repositories.historical_repository import HistoricalRepository
from infrastructure.repositories.snapshot_repository import (
    PaidSnapshotRepository,
    SnapshotRepository,
)
from infrastructure.repositories.source_repository import SourceRepository


class _StubRoleDirectory:
    """Каталог ролей вместо users-service."""

    def __init__(
        self,
        user_ids_by_role: dict[int, list[str]] | None = None,
        roles: list[dict[str, object]] | None = None,
    ) -> None:
        self._user_ids_by_role = user_ids_by_role or {}
        self._roles = roles or []
        self.requested_role_ids: list[list[int]] = []

    def list_roles(self) -> list[dict[str, object]]:
        return list(self._roles)

    def max_user_ids_for_roles(self, role_ids: list[int]) -> list[str]:
        self.requested_role_ids.append(list(role_ids))
        user_ids: list[str] = []
        for role_id in role_ids:
            for user_id in self._user_ids_by_role.get(role_id, []):
                if user_id not in user_ids:
                    user_ids.append(user_id)
        return user_ids


class _StubMaxClient:

    def send_file(
        self, user_id: str, file_path: str, caption: str
    ) -> dict[str, object]:
        return {
            "user_id": user_id,
            "file_path": file_path,
            "caption": caption,
            "sent": True,
        }

    def send_text(self, user_id: str, text: str) -> dict[str, object]:
        return {"user_id": user_id, "text": text, "sent": True}


class BotServiceTest(unittest.TestCase):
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
        )
        HistoricalRepository().add_many(
            [
                HistoricalBaseline(
                    id=None,
                    year=2024,
                    snapshot_date=date(2024, 6, 27),
                    direction_name="Fullstack",
                    direction_source_id="src-1",
                    metric_key="total_applications",
                    metric_value=5,
                )
            ]
        )

    def _export_service(self, tmpdir: str | None = None) -> ExportApplicationService:
        return ExportApplicationService(
            snapshot_repository=SnapshotRepository(),
            source_repository=SourceRepository(),
            historical_repository=HistoricalRepository(),
            storage_dir=tmpdir,
        )

    def _bot_service(
        self,
        tmpdir: str | None = None,
        role_directory: _StubRoleDirectory | None = None,
    ) -> BotApplicationService:
        return BotApplicationService(
            export_service=self._export_service(tmpdir),
            action_log_repository=ActionLogRepository(),
            bot_settings_repository=BotSettingsRepository(),
            max_client=_StubMaxClient(),
            report_recipients=ReportRecipients(
                role_directory=role_directory or _StubRoleDirectory()
            ),
        )

    def test_help_and_stats_commands(self) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            service = self._bot_service(tmpdir)
            service.update_settings_model(
                BotSettings(report_user_ids=["100200300"], allowed_chat_ids=[])
            )
            help_result = service.handle_webhook("/help")
            stats_result = service.handle_webhook("/stats")
            compare_result = service.handle_webhook("/compare")
            xlsx_result = service.handle_webhook("/xlsx")
            self.assertIn("/stats", help_result["text"])
            self.assertEqual(1, len(stats_result["responses"]))
            self.assertEqual("100200300", stats_result["responses"][0]["user_id"])
            self.assertEqual(True, stats_result["responses"][0]["response"]["sent"])
            self.assertTrue(Path(stats_result["export"]["file_path"]).exists())
            self.assertEqual(True, compare_result["responses"][0]["response"]["sent"])
            self.assertTrue(Path(compare_result["export"]["file_path"]).exists())
            self.assertEqual(True, xlsx_result["responses"][0]["response"]["sent"])
            self.assertTrue(Path(xlsx_result["export"]["file_path"]).exists())

    def test_bak_plat_last_commands(self) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            service = self._bot_service(tmpdir)
            service.update_settings_model(
                BotSettings(report_user_ids=["100200300"], allowed_chat_ids=[])
            )

            bak = service.handle_webhook("/bak")
            plat = service.handle_webhook("/plat")
            last = service.handle_webhook("/last")

            # /bak — бюджетная выгрузка с человекочитаемым заголовком "Выгрузка".
            self.assertEqual("budget", bak["export"]["scope"])
            self.assertTrue(Path(bak["export"]["file_path"]).exists())
            self.assertEqual("100200300", bak["responses"][0]["user_id"])
            self.assertTrue(
                bak["responses"][0]["response"]["caption"].startswith("Выгрузка")
            )
            self.assertIn(
                "irip24.ru/stats/daily", bak["responses"][0]["response"]["caption"]
            )

            # /plat — платная выгрузка, ссылка ведёт на страницу платного приёма.
            self.assertEqual("paid", plat["export"]["scope"])
            self.assertTrue(Path(plat["export"]["file_path"]).exists())
            self.assertIn(
                "irip24.ru/stats/paid", plat["responses"][0]["response"]["caption"]
            )

            # /last — сравнение с прошлыми годами.
            self.assertTrue(Path(last["export"]["file_path"]).exists())
            self.assertEqual(True, last["responses"][0]["response"]["sent"])
            self.assertTrue(
                last["responses"][0]["response"]["caption"].startswith("Сравнение")
            )

    def test_full_command_sends_all_four_png(self) -> None:
        self._seed()
        # Платковые снапшот и baseline — чтобы платка за день и платковое сравнение тоже
        # построились (иначе send_full их best-effort пропустит).
        PaidSnapshotRepository().add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 6, 27),
                captured_at=datetime(2026, 6, 27, 10, 0, tzinfo=timezone.utc),
                source_updated_at=None,
                total_applications=90,
                priority_1_count=1,
                priority_2_count=1,
                consent_count=1,
                original_priority_1_count=0,
                original_priority_2_count=0,
                consent_priority_1_count=1,
                consent_priority_2_count=0,
                plan=50,
            )
        )
        HistoricalRepository().add_many(
            [
                HistoricalBaseline(
                    id=None,
                    year=2025,
                    snapshot_date=date(2025, 6, 27),
                    direction_name="Fullstack",
                    direction_source_id="src-1",
                    metric_key="total_applications",
                    metric_value=70,
                    admission_type="paid",
                )
            ]
        )
        with TemporaryDirectory() as tmpdir:
            service = self._bot_service(tmpdir)
            service.update_settings_model(
                BotSettings(report_user_ids=["100200300"], allowed_chat_ids=[])
            )
            result = service.handle_webhook("/full")

            # 4 PNG в фиксированном порядке: бюджет/платка за день + бюджет/платка сравнение.
            self.assertEqual(4, len(result["exports"]))
            self.assertEqual(
                ["budget", "paid", "budget", "paid"],
                [e["scope"] for e in result["exports"]],
            )
            self.assertTrue(
                all(str(e["file_path"]).endswith(".png") for e in result["exports"])
            )
            self.assertTrue(
                all(Path(str(e["file_path"])).exists() for e in result["exports"])
            )
            self.assertEqual(4, len(result["responses"]))
            self.assertTrue(
                all(item["response"]["sent"] for item in result["responses"])
            )
            # Под каждой выгрузкой — перечень доступных команд.
            captions = [item["response"]["caption"] for item in result["responses"]]
            self.assertTrue(all("Команды:" in caption for caption in captions))
            self.assertTrue(
                all(
                    "/lastp — Сравнение с прошлыми годами НА ПЛАТНОЕ" in caption
                    for caption in captions
                )
            )
            self.assertTrue(
                all(
                    "/full — Все выгрузки сразу (4 PNG)" in caption
                    for caption in captions
                )
            )

    def test_compare_plat_command_sends_paid_comparison(self) -> None:
        self._seed()
        # Платковый срез и платковый baseline того же дня прошлого года.
        PaidSnapshotRepository().add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 6, 27),
                captured_at=datetime(2026, 6, 27, 10, 0, tzinfo=timezone.utc),
                source_updated_at=None,
                total_applications=90,
                priority_1_count=1,
                priority_2_count=1,
                consent_count=1,
                original_priority_1_count=0,
                original_priority_2_count=0,
                consent_priority_1_count=1,
                consent_priority_2_count=0,
                plan=50,
            )
        )
        HistoricalRepository().add_many(
            [
                HistoricalBaseline(
                    id=None,
                    year=2025,
                    snapshot_date=date(2025, 6, 27),
                    direction_name="Fullstack",
                    direction_source_id="src-1",
                    metric_key="total_applications",
                    metric_value=70,
                    admission_type="paid",
                )
            ]
        )
        with TemporaryDirectory() as tmpdir:
            service = self._bot_service(tmpdir)
            service.update_settings_model(
                BotSettings(report_user_ids=["100200300"], allowed_chat_ids=[])
            )
            result = service.handle_webhook("/compare_plat")
            # "/lastp" — короткий алиас платкового сравнения (эталон изобр. 2).
            lastp = service.handle_webhook("/lastp")

        self.assertEqual("paid", result["export"]["scope"])
        self.assertTrue(
            Path(result["export"]["file_path"]).name.startswith("comparison_paid_")
        )
        caption = result["responses"][0]["response"]["caption"]
        self.assertTrue(caption.startswith("Сравнение платки"))
        self.assertIn("stats/comparison?scope=paid", caption)

        # "/lastp" должен вести к тому же платковому сравнению, а не быть перехвачен
        # префиксом "/last" (бюджет).
        self.assertEqual("paid", lastp["export"]["scope"])
        self.assertTrue(
            Path(lastp["export"]["file_path"]).name.startswith("comparison_paid_")
        )
        lastp_caption = lastp["responses"][0]["response"]["caption"]
        self.assertTrue(lastp_caption.startswith("Сравнение платки"))

    def test_manual_send_uses_export_path(self) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            service = self._bot_service(tmpdir)
            result = service.send_daily(user_id="12345")
            self.assertEqual(["12345"], result["user_ids"])
            # Форсированная выгрузка шлёт ДВА отчёта: бюджет + платное.
            self.assertEqual(2, len(result["exports"]))
            self.assertTrue(
                all(
                    Path(str(export["file_path"])).exists()
                    for export in result["exports"]
                )
            )
            self.assertEqual(2, len(result["responses"]))
            captions = [item["response"]["caption"] for item in result["responses"]]
            self.assertTrue(all(caption.startswith("Выгрузка") for caption in captions))
            self.assertTrue(
                any("irip24.ru/stats/daily" in caption for caption in captions)
            )
            self.assertTrue(
                any("irip24.ru/stats/paid" in caption for caption in captions)
            )

    def test_manual_send_fans_out_to_all_configured_user_ids(self) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            service = self._bot_service(tmpdir)
            service.update_settings_model(BotSettings(report_user_ids=["111", "222"]))
            result = service.send_daily()
            self.assertEqual(["111", "222"], result["user_ids"])
            # 2 пользователя × (бюджет + платное) = 4 сообщения.
            self.assertEqual(4, len(result["responses"]))
            self.assertTrue(
                all(item["response"]["sent"] for item in result["responses"])
            )

    def test_report_roles_define_recipients(self) -> None:
        self._seed()
        directory = _StubRoleDirectory({3: ["111", "222"], 4: ["222", "333"]})
        with TemporaryDirectory() as tmpdir:
            service = self._bot_service(tmpdir, role_directory=directory)
            service.update_settings_model(BotSettings(report_role_ids=[3, 4]))
            result = service.send_daily()
        self.assertEqual([[3, 4]], directory.requested_role_ids)
        # Один и тот же человек в двух ролях получает отчёт один раз.
        self.assertEqual(["111", "222", "333"], result["user_ids"])

    def test_report_roles_take_precedence_over_stored_user_ids(self) -> None:
        self._seed()
        directory = _StubRoleDirectory({3: ["111"]})
        with TemporaryDirectory() as tmpdir:
            service = self._bot_service(tmpdir, role_directory=directory)
            service.update_settings_model(
                BotSettings(report_role_ids=[3], report_user_ids=["999"])
            )
            result = service.send_daily()
        self.assertEqual(["111"], result["user_ids"])

    def test_unresolvable_roles_fall_back_to_stored_user_ids(self) -> None:
        # users-service недоступен или в ролях никого нет с привязкой к MAX —
        # отчёт уходит по запасному списку, а не пропадает молча.
        self._seed()

        class _BrokenDirectory(_StubRoleDirectory):
            def max_user_ids_for_roles(self, role_ids: list[int]) -> list[str]:
                raise RuntimeError("users-service is down")

        with TemporaryDirectory() as tmpdir:
            service = self._bot_service(tmpdir, role_directory=_BrokenDirectory())
            service.update_settings_model(
                BotSettings(report_role_ids=[3], report_user_ids=["999"])
            )
            result = service.send_daily()
        self.assertEqual(["999"], result["user_ids"])

    def test_update_settings_payload_accepts_roles_and_site_update_flag(self) -> None:
        service = self._bot_service()
        saved = service.update_settings(
            {"report_role_ids": ["3", 4, "не число", 4], "report_on_site_update": False}
        )["settings"]
        self.assertEqual([3, 4], saved["report_role_ids"])
        self.assertFalse(saved["report_on_site_update"])

        cleared = service.update_settings({"report_role_ids": []})["settings"]
        self.assertEqual([], cleared["report_role_ids"])
        # Ключ не передан — прежнее значение сохраняется.
        self.assertFalse(cleared["report_on_site_update"])

    def test_partial_update_keeps_untouched_settings(self) -> None:
        service = self._bot_service()
        service.update_settings_model(
            BotSettings(sync_interval_seconds=1200, allowed_chat_ids=["chat-a"])
        )

        saved = service.update_settings({"report_role_ids": [3]})["settings"]

        self.assertEqual(1200, saved["sync_interval_seconds"])
        self.assertEqual(["chat-a"], saved["allowed_chat_ids"])
        # Явный сброс интервала на значение по умолчанию из настроек сервера.
        reset = service.update_settings({"sync_interval_seconds": ""})["settings"]
        self.assertIsNone(reset["sync_interval_seconds"])

    def test_settings_roundtrip(self) -> None:
        service = self._bot_service()
        settings = BotSettings(
            enabled=False,
            schedule_enabled=True,
            schedule_time="08:30",
            sync_interval_seconds=1200,
            report_format="xlsx",
            report_role_ids=[3, 7],
            report_on_site_update=False,
            report_user_ids=["12345"],
            allowed_chat_ids=["chat-a", "chat-b"],
            send_on_failed_sync=True,
        )
        service.update_settings_model(settings)
        loaded = service.get_settings_model()
        self.assertFalse(loaded.enabled)
        self.assertTrue(loaded.schedule_enabled)
        self.assertEqual("08:30", loaded.schedule_time)
        self.assertEqual(1200, loaded.sync_interval_seconds)
        self.assertEqual("xlsx", loaded.report_format)
        self.assertEqual([3, 7], loaded.report_role_ids)
        self.assertFalse(loaded.report_on_site_update)
        self.assertEqual(["12345"], loaded.report_user_ids)
        self.assertEqual(["chat-a", "chat-b"], loaded.allowed_chat_ids)
        self.assertTrue(loaded.send_on_failed_sync)

    def test_chat_allowlist_blocks_unknown_chat(self) -> None:
        service = self._bot_service()
        service.update_settings_model(
            BotSettings(
                enabled=True,
                schedule_enabled=False,
                schedule_time="23:55",
                sync_interval_seconds=900,
                report_format="png",
                report_user_ids=[],
                allowed_chat_ids=["chat-a"],
                send_on_failed_sync=False,
                last_report_snapshot_date=None,
            )
        )
        denied = service.handle_webhook("/stats", chat_id="chat-b")
        allowed = service.handle_webhook("/help", chat_id="chat-a")
        self.assertEqual("chat not allowed", denied["text"])
        self.assertIn("/stats", allowed["text"])

    def test_allowlist_matches_sender_user_id_in_direct_message(self) -> None:
        # В личке апдейт несёт только user_id (chat_id=None); белый список из
        # user_id админов должен пропускать команду по отправителю.
        self._seed()
        with TemporaryDirectory() as tmpdir:
            service = self._bot_service(tmpdir)
            service.update_settings_model(
                BotSettings(
                    report_user_ids=["191354054"], allowed_chat_ids=["191354054"]
                )
            )
            allowed = service.handle_webhook("/bak", chat_id=None, user_id=191354054)
            denied = service.handle_webhook("/bak", chat_id=None, user_id=999999)
            self.assertEqual("budget", allowed["export"]["scope"])
            self.assertEqual(True, allowed["responses"][0]["response"]["sent"])
            self.assertEqual("chat not allowed", denied["text"])
