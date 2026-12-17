from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fastapi.testclient import TestClient

from core.database import reset_database
from main import create_app


class RuntimeHttpTest(unittest.TestCase):
    def setUp(self) -> None:
        reset_database()

    def test_http_preview_serves_routes(self) -> None:
        origin_headers = {"Origin": "http://127.0.0.1:5173"}
        with TestClient(create_app()) as client:
            health = client.get("/health")
            self.assertEqual(200, health.status_code)
            self.assertEqual("ok", health.json()["status"])

            settings = client.get("/bot/settings")
            self.assertEqual(401, settings.status_code)
            self.assertEqual("Требуется авторизация", settings.json()["detail"])

            # Имитируем заголовки проверенной учётной записи от gateway.
            client.headers.update(
                {
                    "X-User-Name": "admin",
                    "X-User-Roles": "admin",
                    "X-User-Permissions": "system.admin",
                }
            )

            authed_settings = client.get("/bot/settings")
            self.assertEqual(200, authed_settings.status_code)
            self.assertIn("settings", authed_settings.json())

            sync_result = client.post("/sync/run", headers=origin_headers)
            self.assertEqual(409, sync_result.status_code)
            self.assertIn("кампания завершена", sync_result.json()["detail"].lower())
