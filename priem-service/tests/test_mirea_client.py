from __future__ import annotations

import json
import sys
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from infrastructure.clients.mirea_client import MireaClient


class _FakeResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._payload = payload
        self.status = 200

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")


class _FixtureResponse:
    def __init__(self, path: Path) -> None:
        self._path = path
        self.status = 200

    def read(self) -> bytes:
        return self._path.read_bytes()


class MireaClientTest(unittest.TestCase):
    def test_fetch_parses_json_and_checksum(self) -> None:
        client = MireaClient(
            opener=lambda request, timeout: _FakeResponse({"ok": True})
        )
        response = client.fetch("https://example.test")
        self.assertEqual(200, response.status_code)
        self.assertTrue(response.raw_json["ok"])
        self.assertEqual(64, len(response.checksum))

    def test_fetch_general_api_fixture(self) -> None:
        fixture = ROOT / "tests" / "fixtures" / "general_api.json"
        client = MireaClient(opener=lambda request, timeout: _FixtureResponse(fixture))
        response = client.fetch(
            "https://priem.mirea.ru/competitions_api?edu_level_id=2&edu_form_id=1"
        )
        self.assertEqual("Фуллстек разработка", response.raw_json[0]["title"])
        self.assertEqual(
            [1862639020818832694], response.raw_json[0]["competitions"][0]["compIds"]
        )

    def test_fetch_entrants_api_fixture(self) -> None:
        fixture = ROOT / "tests" / "fixtures" / "entrants_api.json"
        client = MireaClient(opener=lambda request, timeout: _FixtureResponse(fixture))
        response = client.fetch(
            "https://priem.mirea.ru/competitions_api/entrants?competitions[]=1&edu_level=2"
        )
        self.assertEqual("1862639020818832694", response.raw_json["data"][0]["id"])
        self.assertEqual(2, len(response.raw_json["data"][0]["entrants"]))
