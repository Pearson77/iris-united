from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fastapi.testclient import TestClient

from config import Settings
from main import create_app


class SecurityTest(unittest.TestCase):
    def test_settings_parse_frontend_origins_and_warnings(self) -> None:
        settings = Settings(
            frontend_origins_raw="http://127.0.0.1:5173, http://localhost:5000 "
        )
        self.assertEqual(
            ["http://127.0.0.1:5173", "http://localhost:5000"],
            settings.frontend_origins(),
        )
        self.assertTrue(settings.is_trusted_origin("http://127.0.0.1:5173"))
        self.assertFalse(settings.is_trusted_origin("https://evil.example"))
        self.assertNotIn("frontend_origins_unconfigured", settings.security_warnings())

    def test_settings_warn_about_missing_frontend_origins(self) -> None:
        settings = Settings(frontend_origins_raw="")
        self.assertIn("frontend_origins_unconfigured", settings.security_warnings())

    def test_production_requires_internal_service_token(self) -> None:
        settings = Settings(app_env="production", internal_service_token="")
        with self.assertRaises(RuntimeError):
            settings.validate_startup_security()
        Settings(
            app_env="production", internal_service_token="long-random-value"
        ).validate_startup_security()

    def test_csrf_middleware_blocks_missing_origin_for_unsafe_method(self) -> None:
        with TestClient(create_app()) as client:
            response = client.post("/sync/run")
        self.assertEqual(403, response.status_code)
        self.assertEqual("cross-site request blocked", response.json()["detail"])

    def test_csrf_middleware_blocks_untrusted_cross_site_post(self) -> None:
        with patch.dict(
            os.environ, {"FRONTEND_ORIGINS": "http://127.0.0.1:5173"}, clear=False
        ):
            with TestClient(create_app()) as client:
                response = client.post(
                    "/sync/run", headers={"Origin": "https://evil.example"}
                )
        self.assertEqual(403, response.status_code)
        self.assertEqual("cross-site request blocked", response.json()["detail"])

    def test_csrf_middleware_allows_trusted_frontend_origin(self) -> None:
        with patch.dict(
            os.environ, {"FRONTEND_ORIGINS": "http://127.0.0.1:5173"}, clear=False
        ):
            with TestClient(create_app()) as client:
                client.headers.update(
                    {
                        "X-User-Name": "admin",
                        "X-User-Roles": "admin",
                        "X-User-Permissions": "system.admin",
                    }
                )
                response = client.post(
                    "/sync/run", headers={"Origin": "http://127.0.0.1:5173"}
                )
        self.assertEqual(409, response.status_code)
        self.assertIn("кампания завершена", response.json()["detail"].lower())

    def test_csrf_middleware_allows_same_host_across_scheme(self) -> None:

        with patch.dict(
            os.environ, {"FRONTEND_ORIGINS": "http://127.0.0.1:5173"}, clear=False
        ):
            with TestClient(create_app()) as client:
                client.headers.update(
                    {
                        "X-User-Name": "admin",
                        "X-User-Roles": "admin",
                        "X-User-Permissions": "system.admin",
                    }
                )
                response = client.post(
                    "/sync/run", headers={"Origin": "https://testserver"}
                )
        self.assertEqual(409, response.status_code)
        self.assertIn("кампания завершена", response.json()["detail"].lower())

    def test_internal_routes_are_exempt_from_csrf(self) -> None:
        with TestClient(create_app()) as client:
            response = client.post("/internal/bot-commands", json={"command": "/help"})

        self.assertEqual(200, response.status_code)
