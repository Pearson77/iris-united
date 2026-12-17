from __future__ import annotations

import json
import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

ORIGIN_HEADERS = {"Origin": "http://127.0.0.1:5173"}

from fastapi.testclient import TestClient

from application.services.sync_application_service import SyncApplicationService
from core.database import reset_database
from domain.models import DailySnapshot, DirectionSource, HistoricalBaseline
from infrastructure.clients.mirea_client import MireaClient
from infrastructure.clients.users_client import UsersApiError
from infrastructure.repositories.action_log_repository import ActionLogRepository
from infrastructure.repositories.historical_repository import HistoricalRepository
from infrastructure.repositories.snapshot_repository import (
    PaidSnapshotRepository,
    SnapshotRepository,
)
from infrastructure.repositories.source_repository import SourceRepository
from main import create_app
from presentation.api.dependencies import (
    get_site_update_application_service,
    get_source_application_service,
    get_sync_application_service,
)


class _FakeResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._payload = payload
        self.status = 200

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")


class ApiRoutesTest(unittest.TestCase):
    def setUp(self) -> None:
        reset_database()

    def _create_client(self) -> TestClient:
        return TestClient(create_app())

    def _login(self, client: TestClient) -> None:
        # Gateway передаёт проверенную учётную запись в заголовках X-User-*.
        client.headers.update(
            {
                "X-User-Name": "admin",
                "X-User-Roles": "admin",
                "X-User-Permissions": "system.admin",
            }
        )

    def test_health_payload_reports_sqlite_and_counts(self) -> None:
        SourceRepository().upsert(
            DirectionSource(
                id="src-1",
                name="Test",
                slug="test",
                source_url="https://example.test",
                source_type="entrants_api",
            )
        )
        SnapshotRepository().add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 6, 27),
                captured_at=datetime(2026, 6, 27, 10, 0, tzinfo=timezone.utc),
                source_updated_at=None,
                total_applications=1,
                priority_1_count=1,
                priority_2_count=0,
                consent_count=1,
                original_priority_1_count=1,
                original_priority_2_count=0,
            )
        )
        with self._create_client() as client:
            response = client.get("/health")
        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual("ok", payload["status"])
        self.assertEqual("sqlite", payload["database"]["kind"])
        self.assertEqual(1, payload["database"]["snapshot_count"])

    def test_latest_and_comparison_routes_use_seeded_data(self) -> None:
        SourceRepository().upsert(
            DirectionSource(
                id="src-1",
                name="Test",
                slug="test",
                source_url="https://example.test",
                source_type="entrants_api",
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
                consent_priority_1_count=2,
                consent_priority_2_count=1,
                plan=20,
                target_plan=4,
                target_applications=3,
            )
        )
        HistoricalRepository().add_many(
            [
                main_baseline(2025, "total_applications", 5),
                main_baseline(2024, "total_applications", 4),
            ]
        )
        with self._create_client() as client:
            self._login(client)
            latest = client.get("/stats/daily/latest")
            comparison = client.get(
                "/stats/comparison",
                params={"date_value": "2026-06-27"},
            )
        self.assertEqual(200, latest.status_code)
        self.assertEqual(7, latest.json()["snapshot"]["total_applications"])
        self.assertEqual(20, latest.json()["snapshot"]["plan"])
        self.assertEqual(2, latest.json()["snapshot"]["consent_priority_1_count"])
        self.assertEqual(1, latest.json()["snapshot"]["consent_priority_2_count"])
        self.assertEqual(4, latest.json()["snapshot"]["target_plan"])
        self.assertEqual(3, latest.json()["snapshot"]["target_applications"])
        self.assertEqual(200, comparison.status_code)
        comparison_payload = comparison.json()
        # По умолчанию сравниваем с тем же днём предыдущего года.
        self.assertEqual(2025, comparison_payload["snapshot"]["baseline_year"])
        self.assertEqual("2025-06-27", comparison_payload["snapshot"]["baseline_date"])
        direction = comparison_payload["directions"][0]
        self.assertEqual("Test", direction["direction_name"])
        total_applications = direction["values"]["total_applications"]
        self.assertEqual(7, total_applications["current"])
        self.assertEqual(5, total_applications["baseline"])
        self.assertEqual(2, total_applications["delta"])
        total = comparison_payload["total"]["values"]["total_applications"]
        self.assertEqual(7, total["current"])
        self.assertEqual(5, total["baseline"])
        self.assertEqual(2, total["delta"])

    def test_paid_comparison_route_uses_paid_snapshots_and_baseline(self) -> None:
        SourceRepository().upsert(
            DirectionSource(
                id="src-1",
                name="Test",
                slug="test",
                source_url="https://example.test",
                source_type="entrants_api",
            )
        )
        PaidSnapshotRepository().add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 6, 27),
                captured_at=datetime(2026, 6, 27, 10, 0, tzinfo=timezone.utc),
                source_updated_at=None,
                total_applications=90,
                priority_1_count=3,
                priority_2_count=2,
                consent_count=2,
                original_priority_1_count=0,
                original_priority_2_count=0,
                consent_priority_1_count=1,
                consent_priority_2_count=1,
                plan=50,
            )
        )
        HistoricalRepository().add_many(
            [
                HistoricalBaseline(
                    id=None,
                    year=2025,
                    snapshot_date=date(2025, 6, 27),
                    direction_name="Test",
                    direction_source_id="src-1",
                    metric_key="total_applications",
                    metric_value=70,
                    admission_type="paid",
                ),
                # Бюджетный baseline того же дня платкой игнорируется.
                HistoricalBaseline(
                    id=None,
                    year=2025,
                    snapshot_date=date(2025, 6, 27),
                    direction_name="Test",
                    direction_source_id="src-1",
                    metric_key="total_applications",
                    metric_value=999,
                    admission_type="budget",
                ),
            ]
        )
        with self._create_client() as client:
            self._login(client)
            response = client.get(
                "/stats/paid/comparison", params={"date_value": "2026-06-27"}
            )
        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual(2025, payload["snapshot"]["baseline_year"])
        self.assertEqual(
            [
                "total_applications",
                "priority_1_count",
                "priority_2_count",
                "consent_count",
                "consent_priority_1_count",
                "consent_priority_2_count",
            ],
            payload["metrics"],
        )
        total_applications = payload["directions"][0]["values"]["total_applications"]
        self.assertEqual(90, total_applications["current"])
        self.assertEqual(70, total_applications["baseline"])
        self.assertEqual(20, total_applications["delta"])

    def test_manual_sync_route_uses_fake_client(self) -> None:
        source = DirectionSource(
            id="src-1",
            name="Test",
            slug="test",
            source_url="https://example.test",
            source_type="entrants_api",
        )
        SourceRepository().upsert(source)
        service = SyncApplicationService(
            source_repository=SourceRepository(),
            snapshot_repository=SnapshotRepository(),
            action_log_repository=ActionLogRepository(),
            client=MireaClient(
                opener=lambda request, timeout: _FakeResponse(
                    {"data": [{"entrants": []}]}
                )
            ),
        )
        app = create_app()
        mock_application_service = type(
            "SyncAppService",
            (),
            {
                "run_source": lambda self, _, *, actor=None: service.run_source(
                    "src-1", actor=actor
                )
            },
        )()
        app.dependency_overrides[get_sync_application_service] = lambda: (
            mock_application_service
        )
        try:
            with patch(
                "presentation.api.routes.sync.get_settings",
                return_value=type("Settings", (), {"admission_sync_enabled": True})(),
            ):
                with TestClient(app) as client:
                    self._login(client)
                    response = client.post("/sync/run/src-1", headers=ORIGIN_HEADERS)
        finally:
            app.dependency_overrides.clear()
        self.assertEqual(200, response.status_code)
        result = response.json()["result"]
        self.assertEqual("src-1", result["snapshot"]["direction_source_id"])
        self.assertEqual(0, result["snapshot"]["total_applications"])

    def test_manual_sync_all_route_dispatches_background_task(self) -> None:
        app = create_app()

        def fail_sync_service():
            raise AssertionError(
                "sync all route must not resolve SyncApplicationService"
            )

        app.dependency_overrides[get_sync_application_service] = fail_sync_service
        try:
            with (
                patch(
                    "presentation.api.routes.sync.get_settings",
                    return_value=type("Settings", (), {"admission_sync_enabled": True})(),
                ),
                patch(
                    "presentation.api.routes.sync.sync_all_sources_task"
                ) as mocked_task,
            ):
                mocked_task.kiq = AsyncMock(
                    return_value=type("TaskiqTask", (), {"task_id": "task-123"})()
                )
                with TestClient(app) as client:
                    self._login(client)
                    response = client.post("/sync/run", headers=ORIGIN_HEADERS)
        finally:
            app.dependency_overrides.clear()

        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertTrue(payload["queued"])
        self.assertEqual("task-123", payload["task_id"])
        self.assertIn("requested_at", payload)
        # Без edu_level синкаются все уровни — задача ставится с None.
        mocked_task.kiq.assert_awaited_once_with(
            None,
            {"actor_type": "admin", "actor_id": None, "actor_name": "admin"},
        )

    def test_manual_sync_all_route_forwards_edu_level_for_master(self) -> None:
        app = create_app()

        def fail_sync_service():
            raise AssertionError(
                "sync all route must not resolve SyncApplicationService"
            )

        app.dependency_overrides[get_sync_application_service] = fail_sync_service
        try:
            with (
                patch(
                    "presentation.api.routes.sync.get_settings",
                    return_value=type("Settings", (), {"admission_sync_enabled": True})(),
                ),
                patch(
                    "presentation.api.routes.sync.sync_all_sources_task"
                ) as mocked_task,
            ):
                mocked_task.kiq = AsyncMock(
                    return_value=type("TaskiqTask", (), {"task_id": "task-mag"})()
                )
                with TestClient(app) as client:
                    self._login(client)
                    response = client.post(
                        "/sync/run?edu_level=5", headers=ORIGIN_HEADERS
                    )
        finally:
            app.dependency_overrides.clear()

        self.assertEqual(200, response.status_code)
        self.assertTrue(response.json()["queued"])
        # Вкладка «Магистратура» синкает только источники edu_level=5.
        mocked_task.kiq.assert_awaited_once_with(
            5,
            {"actor_type": "admin", "actor_id": None, "actor_name": "admin"},
        )

    def test_closed_campaign_rejects_manual_sync(self) -> None:
        app = create_app()
        with patch(
            "presentation.api.routes.sync.sync_all_sources_task"
        ) as mocked_task:
            with TestClient(app) as client:
                self._login(client)
                response = client.post("/sync/run", headers=ORIGIN_HEADERS)

        self.assertEqual(409, response.status_code)
        self.assertIn("кампания завершена", response.json()["detail"].lower())
        mocked_task.kiq.assert_not_called()

    def test_bot_settings_route_roundtrip(self) -> None:
        payload = {
            "enabled": False,
            "schedule_enabled": True,
            "schedule_time": "07:15",
            "sync_interval_seconds": 1800,
            "report_format": "xlsx",
            "report_user_ids": ["12345"],
            "allowed_chat_ids": ["chat-1", "chat-2"],
            "send_on_failed_sync": True,
        }
        with self._create_client() as client:
            self._login(client)
            current = client.get("/bot/settings")
            updated = client.put("/bot/settings", json=payload, headers=ORIGIN_HEADERS)
        self.assertEqual(200, current.status_code)
        self.assertIn("schedule_time", current.json()["settings"])
        self.assertEqual(200, updated.status_code)
        updated_payload = updated.json()["settings"]
        self.assertFalse(updated_payload["enabled"])
        self.assertEqual("07:15", updated_payload["schedule_time"])
        self.assertEqual(1800, updated_payload["sync_interval_seconds"])
        self.assertEqual("xlsx", updated_payload["report_format"])
        self.assertEqual(["12345"], updated_payload["report_user_ids"])
        self.assertEqual(["chat-1", "chat-2"], updated_payload["allowed_chat_ids"])

    def test_bot_settings_route_stores_report_roles(self) -> None:
        with self._create_client() as client:
            self._login(client)
            updated = client.put(
                "/bot/settings",
                json={"report_role_ids": [3, 5], "report_on_site_update": False},
                headers=ORIGIN_HEADERS,
            )
            reloaded = client.get("/bot/settings")
        self.assertEqual(200, updated.status_code)
        self.assertEqual([3, 5], updated.json()["settings"]["report_role_ids"])
        settings = reloaded.json()["settings"]
        self.assertEqual([3, 5], settings["report_role_ids"])
        self.assertFalse(settings["report_on_site_update"])

    def test_report_roles_route_returns_users_service_catalog(self) -> None:
        roles = [{"id": 3, "code": "manager", "name": "Менеджер", "description": ""}]
        with patch(
            "infrastructure.clients.users_client.UsersClient.list_roles",
            return_value=roles,
        ):
            with self._create_client() as client:
                self._login(client)
                response = client.get("/bot/report-roles")
        self.assertEqual(200, response.status_code)
        self.assertEqual(roles, response.json()["items"])

    def test_report_roles_route_reports_unavailable_users_service(self) -> None:
        with patch(
            "infrastructure.clients.users_client.UsersClient.list_roles",
            side_effect=UsersApiError("users-service is down"),
        ):
            with self._create_client() as client:
                self._login(client)
                response = client.get("/bot/report-roles")
        self.assertEqual(502, response.status_code)

    def test_bot_command_rejects_unauthorized_chat(self) -> None:

        with self._create_client() as client:
            self._login(client)
            client.put(
                "/bot/settings",
                json={
                    "enabled": True,
                    "schedule_enabled": False,
                    "schedule_time": "23:55",
                    "sync_interval_seconds": 900,
                    "report_format": "png",
                    "report_user_ids": [],
                    "allowed_chat_ids": ["chat-1"],
                    "send_on_failed_sync": False,
                },
                headers=ORIGIN_HEADERS,
            )
            response = client.post(
                "/internal/bot-commands",
                json={"command": "/stats", "target": {"chat_id": "chat-2"}},
            )
        self.assertEqual(200, response.status_code)
        self.assertEqual("chat not allowed", response.json()["text"])

    def test_bot_command_internal_token_is_enforced(self) -> None:

        settings = type("Settings", (), {"internal_service_token": "super-secret"})()
        with patch("presentation.api.dependencies.get_settings", return_value=settings):
            with TestClient(create_app()) as client:
                denied = client.post(
                    "/internal/bot-commands",
                    json={"command": "/help"},
                    headers={"X-Internal-Token": "wrong"},
                )
                self.assertEqual(403, denied.status_code)

                allowed = client.post(
                    "/internal/bot-commands",
                    json={"command": "/help"},
                    headers={"X-Internal-Token": "super-secret"},
                )
                self.assertEqual(200, allowed.status_code)
                self.assertIn("text", allowed.json())

    def test_bot_command_without_configured_internal_token_is_open(self) -> None:
        settings = type("Settings", (), {"internal_service_token": ""})()
        with patch("presentation.api.dependencies.get_settings", return_value=settings):
            with TestClient(create_app()) as client:
                response = client.post(
                    "/internal/bot-commands", json={"command": "/help"}
                )
        self.assertEqual(200, response.status_code)
        self.assertIn("text", response.json())

    def test_bot_command_without_internal_token_fails_closed_in_production(self) -> None:
        settings = type(
            "Settings",
            (),
            {"internal_service_token": "   ", "app_env": " Production "},
        )()
        with patch("presentation.api.dependencies.get_settings", return_value=settings):
            with TestClient(create_app()) as client:
                response = client.post(
                    "/internal/bot-commands", json={"command": "/help"}
                )
        self.assertEqual(503, response.status_code)

    def test_sources_list_exposes_source_metadata(self) -> None:
        SourceRepository().upsert(
            DirectionSource(
                id="source-1",
                name="Прикладная информатика",
                slug="applied-informatics",
                source_url="https://priem.mirea.ru/competitions_api/entrants?competitions[]=1&edu_level=2",
                source_type="entrants_api",
                competition_id="1",
                edu_level=2,
            )
        )
        with self._create_client() as client:
            self._login(client)
            sources = client.get("/sources")
        self.assertEqual(200, sources.status_code)
        sources_payload = sources.json()
        self.assertEqual(1, len(sources_payload))
        self.assertEqual("entrants_api", sources_payload[0]["source_type"])
        self.assertEqual("1", sources_payload[0]["competition_id"])

    def test_sources_test_fetch_returns_entrant_count_for_api_source(self) -> None:
        source = DirectionSource(
            id="src-api",
            name="API Test",
            slug="api-test",
            source_url="https://example.test/api",
            source_type="entrants_api",
        )
        SourceRepository().upsert(source)
        app = create_app()
        mock_application_service = type(
            "SourceAppService",
            (),
            {
                "test_fetch_source": lambda self, _: {
                    "http_status": 200,
                    "checksum": "dummy",
                    "entrant_count": 1,
                    "sample": [
                        {
                            "external_entrant_id": "1",
                            "priority": 1,
                            "has_consent": True,
                            "has_original": True,
                            "final_mark": None,
                        }
                    ],
                    "error": None,
                }
            },
        )()
        app.dependency_overrides[get_source_application_service] = lambda: (
            mock_application_service
        )
        try:
            with TestClient(app) as client:
                self._login(client)
                response = client.post(
                    "/sources/src-api/test-fetch", headers=ORIGIN_HEADERS
                )
        finally:
            app.dependency_overrides.clear()
        self.assertEqual(200, response.status_code)
        result = response.json()
        self.assertEqual(200, result["http_status"])
        self.assertEqual(1, result["entrant_count"])
        self.assertIsNone(result["error"])

    def test_sources_test_fetch_returns_entrant_count_for_html_source(self) -> None:
        source = DirectionSource(
            id="src-html",
            name="HTML Test",
            slug="html-test",
            source_url="https://example.test/html",
            source_type="html_fallback",
        )
        SourceRepository().upsert(source)
        html = """
        <html>
          <body>
            <table>
              <tr>
                <th>id</th><th>priority</th><th>accepted</th><th>iHP</th><th>iHPO</th>
              </tr>
              <tr>
                <td>1</td><td>1</td><td>1</td><td>1</td><td>0</td>
              </tr>
            </table>
          </body>
        </html>
        """
        client = MireaClient()
        with patch.object(
            client,
            "fetch_text",
            return_value=type(
                "FetchTextResponse",
                (),
                {
                    "status_code": 200,
                    "raw_text": html,
                    "raw_json": html,
                    "checksum": "abc",
                },
            )(),
        ):
            app = create_app()
            mock_application_service = type(
                "SourceAppService",
                (),
                {
                    "test_fetch_source": lambda self, _: {
                        "http_status": 200,
                        "checksum": "abc",
                        "entrant_count": 1,
                        "sample": [
                            {
                                "external_entrant_id": "1",
                                "priority": 1,
                                "has_consent": True,
                                "has_original": True,
                                "final_mark": None,
                            }
                        ],
                        "error": None,
                    }
                },
            )()
            app.dependency_overrides[get_source_application_service] = lambda: (
                mock_application_service
            )
            try:
                with TestClient(app) as client:
                    self._login(client)
                    response = client.post(
                        "/sources/src-html/test-fetch", headers=ORIGIN_HEADERS
                    )
            finally:
                app.dependency_overrides.clear()
        self.assertEqual(200, response.status_code)
        result = response.json()
        self.assertEqual(200, result["http_status"])
        self.assertEqual(1, result["entrant_count"])
        self.assertIsNone(result["error"])

    def test_site_updates_list_and_download_routes_work(self) -> None:
        app = create_app()
        mock_application_service = type(
            "SiteUpdateAppService",
            (),
            {
                "list_updates": lambda self: [
                    {
                        "id": 1,
                        "detected_at": "2026-07-02T10:00:00+00:00",
                        "source_updated_at": "2026-07-02T09:55:00+00:00",
                        "changed_sources": [{"id": "src-1", "name": "Test"}],
                        "file_name": "daily_2026-07-02.png",
                    }
                ],
                "download_png": lambda self, update_id: {
                    "id": update_id,
                    "file_name": "daily_2026-07-02.png",
                    "format": "png",
                    "content_base64": "ZmFrZQ==",
                },
            },
        )()
        app.dependency_overrides[get_site_update_application_service] = lambda: (
            mock_application_service
        )
        try:
            with TestClient(app) as client:
                self._login(client)
                listing = client.get("/site-updates")
                download = client.get("/site-updates/1/download")
        finally:
            app.dependency_overrides.clear()
        self.assertEqual(200, listing.status_code)
        items = listing.json()
        self.assertEqual(1, len(items))
        self.assertEqual([{"id": "src-1", "name": "Test"}], items[0]["changed_sources"])
        self.assertEqual(200, download.status_code)
        download_payload = download.json()
        self.assertEqual(1, download_payload["id"])
        self.assertIn("content_base64", download_payload)

    def test_daily_export_create_route_returns_download_payload_for_selected_date(
        self,
    ) -> None:
        SourceRepository().upsert(
            DirectionSource(
                id="src-1",
                name="Test",
                slug="test",
                source_url="https://example.test",
                source_type="entrants_api",
            )
        )
        SnapshotRepository().add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 6, 30),
                captured_at=datetime(2026, 6, 30, 10, 0, tzinfo=timezone.utc),
                source_updated_at=datetime(2026, 6, 30, 9, 30, tzinfo=timezone.utc),
                total_applications=1,
                priority_1_count=1,
                priority_2_count=0,
                consent_count=1,
                original_priority_1_count=1,
                original_priority_2_count=0,
            )
        )
        with self._create_client() as client:
            self._login(client)
            response = client.post(
                "/exports/daily",
                params={"format": "xlsx", "date": "2026-06-30"},
                headers=ORIGIN_HEADERS,
            )
        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual("2026-06-30", payload["snapshot_date"])
        self.assertEqual("xlsx", payload["format"])
        self.assertTrue(payload["file_name"].endswith(".xlsx"))
        self.assertGreater(len(payload["content_base64"]), 100)


def main_baseline(year: int, metric_key: str, value: float):
    return HistoricalBaseline(
        id=None,
        year=year,
        snapshot_date=date(year, 6, 27),
        direction_name="Test",
        direction_source_id="src-1",
        metric_key=metric_key,
        metric_value=value,
    )
