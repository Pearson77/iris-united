"""Проверяет границы двух прав на работу с приёмной кампанией."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fastapi import HTTPException
from starlette.requests import Request

from presentation.api.dependencies import (
    PERM_ADMISSION_DATA_MANAGE,
    PERM_ADMISSION_VIEW,
    PERM_BOTS_MANAGE,
    PERM_BOTS_VIEW,
    PERM_INTEGRATIONS_MANAGE,
    require_admission_data,
    require_admission_view,
    require_bots_manage,
    require_bots_view,
    require_integrations_manage,
)


def request_with(*permissions: str, username: str = "admin") -> Request:
    headers = [(b"x-user-permissions", ",".join(permissions).encode())]
    if username:
        headers.append((b"x-user-name", username.encode()))
    return Request({"type": "http", "headers": headers})


def allows(guard, *permissions: str) -> bool:
    try:
        guard(request_with(*permissions))
    except HTTPException:
        return False
    return True


class AdmissionPermissionsTest(unittest.TestCase):
    def test_admission_view_opens_statistics_and_downloads(self) -> None:
        self.assertTrue(allows(require_admission_view, PERM_ADMISSION_VIEW))

    def test_admission_view_does_not_open_the_data_tab(self) -> None:
        self.assertFalse(allows(require_admission_data, PERM_ADMISSION_VIEW))

    def test_admission_data_manage_also_opens_the_statistics(self) -> None:
        self.assertTrue(allows(require_admission_view, PERM_ADMISSION_DATA_MANAGE))
        self.assertTrue(allows(require_admission_data, PERM_ADMISSION_DATA_MANAGE))

    def test_neither_admission_grant_reaches_the_bot(self) -> None:
        for grant in (PERM_ADMISSION_VIEW, PERM_ADMISSION_DATA_MANAGE):
            with self.subTest(grant=grant):
                self.assertFalse(allows(require_bots_manage, grant))
                self.assertFalse(allows(require_bots_view, grant))

    def test_neither_admission_grant_reaches_source_configuration(self) -> None:
        for grant in (PERM_ADMISSION_VIEW, PERM_ADMISSION_DATA_MANAGE):
            with self.subTest(grant=grant):
                self.assertFalse(allows(require_integrations_manage, grant))

    def test_bots_view_is_read_only(self) -> None:
        self.assertTrue(allows(require_bots_view, PERM_BOTS_VIEW))
        self.assertFalse(allows(require_bots_manage, PERM_BOTS_VIEW))

    def test_bots_manage_covers_reading_too(self) -> None:
        self.assertTrue(allows(require_bots_view, PERM_BOTS_MANAGE))
        self.assertTrue(allows(require_bots_manage, PERM_BOTS_MANAGE))

    def test_integrations_manage_does_not_open_the_campaign(self) -> None:
        self.assertFalse(allows(require_admission_view, PERM_INTEGRATIONS_MANAGE))

    def test_system_admin_opens_everything(self) -> None:
        for guard in (
            require_admission_view,
            require_admission_data,
            require_integrations_manage,
            require_bots_view,
            require_bots_manage,
        ):
            with self.subTest(guard=guard):
                self.assertTrue(allows(guard, "system.admin"))

    def test_no_permissions_is_unauthorized_not_forbidden(self) -> None:
        with self.assertRaises(HTTPException) as ctx:
            require_admission_view(request_with())
        self.assertEqual(401, ctx.exception.status_code)

    def test_a_wrong_permission_is_forbidden(self) -> None:
        with self.assertRaises(HTTPException) as ctx:
            require_admission_data(request_with(PERM_ADMISSION_VIEW))
        self.assertEqual(403, ctx.exception.status_code)


class ManualMaxReportTest(unittest.TestCase):

    def test_manual_send_routes_are_still_there(self) -> None:
        from presentation.api.routes.bot import router

        paths = {route.path for route in router.routes}
        self.assertIn("/bot/send-daily", paths)
        self.assertIn("/bot/send-comparison", paths)

    def test_admission_grants_cannot_send_a_report(self) -> None:
        self.assertFalse(
            allows(require_bots_manage, PERM_ADMISSION_VIEW, PERM_ADMISSION_DATA_MANAGE)
        )


if __name__ == "__main__":
    unittest.main()
