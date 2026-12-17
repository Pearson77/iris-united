from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from infrastructure.clients.users_client import UsersApiError, UsersClient


def _response(payload: object, status_code: int = 200) -> MagicMock:
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload
    response.text = str(payload)
    return response


class UsersClientTest(unittest.TestCase):
    def _client_with(self, response: MagicMock) -> tuple[UsersClient, MagicMock]:
        instance = MagicMock()
        instance.request.return_value = response
        return (
            UsersClient(base_url="http://users.internal", internal_token="secret"),
            instance,
        )

    @patch("infrastructure.clients.users_client.httpx.Client")
    def test_list_roles_returns_catalog(self, mock_httpx_cls: MagicMock) -> None:
        client, instance = self._client_with(
            _response({"items": [{"id": 3, "code": "manager", "name": "Менеджер"}]})
        )
        mock_httpx_cls.return_value.__enter__.return_value = instance

        roles = client.list_roles()

        self.assertEqual([{"id": 3, "code": "manager", "name": "Менеджер"}], roles)
        args, kwargs = instance.request.call_args
        self.assertEqual(("GET", "http://users.internal/internal/roles"), args)
        self.assertEqual("secret", kwargs["headers"]["X-Internal-Token"])

    @patch("infrastructure.clients.users_client.httpx.Client")
    def test_roles_resolve_to_unique_max_user_ids(
        self, mock_httpx_cls: MagicMock
    ) -> None:
        client, instance = self._client_with(
            _response(
                {
                    "recipients": [
                        {"profile_id": 1, "max_user_id": 111},
                        # Без привязки к MAX получателем быть нельзя.
                        {"profile_id": 2, "max_user_id": None},
                        {"profile_id": 3, "max_user_id": 111},
                        {"profile_id": 4, "max_user_id": 222},
                    ]
                }
            )
        )
        mock_httpx_cls.return_value.__enter__.return_value = instance

        user_ids = client.max_user_ids_for_roles([3, 4])

        self.assertEqual(["111", "222"], user_ids)
        _, kwargs = instance.request.call_args
        self.assertEqual(
            {"type": "role", "ids": [3, 4]}, kwargs["json"]["items"][0]
        )
        self.assertTrue(kwargs["json"]["system_context"])

    @patch("infrastructure.clients.users_client.httpx.Client")
    def test_empty_role_selection_makes_no_request(
        self, mock_httpx_cls: MagicMock
    ) -> None:
        client, instance = self._client_with(_response({}))
        mock_httpx_cls.return_value.__enter__.return_value = instance

        self.assertEqual([], client.max_user_ids_for_roles([]))
        instance.request.assert_not_called()

    @patch("infrastructure.clients.users_client.httpx.Client")
    def test_error_status_raises(self, mock_httpx_cls: MagicMock) -> None:
        client, instance = self._client_with(_response({"detail": "nope"}, 403))
        mock_httpx_cls.return_value.__enter__.return_value = instance

        with self.assertRaises(UsersApiError):
            client.list_roles()

    @patch("infrastructure.clients.users_client.httpx.Client")
    def test_transport_error_raises(self, mock_httpx_cls: MagicMock) -> None:
        instance = MagicMock()
        instance.request.side_effect = httpx.ConnectError("no route")
        mock_httpx_cls.return_value.__enter__.return_value = instance
        client = UsersClient(base_url="http://users.internal", internal_token="secret")

        with self.assertRaises(UsersApiError):
            client.max_user_ids_for_roles([3])


if __name__ == "__main__":
    unittest.main()
