from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from infrastructure.clients.max_client import (
    _build_attachment_payload,
    MaxApiError,
    MaxClient,
)


class BuildAttachmentPayloadTest(unittest.TestCase):
    def test_file_token_present(self) -> None:
        payload = _build_attachment_payload({"token": "tok-abc"}, "file")
        self.assertEqual({"token": "tok-abc"}, payload)

    def test_file_token_missing_returns_none(self) -> None:
        payload = _build_attachment_payload({"url": "https://..."}, "file")
        self.assertIsNone(payload)

    def test_file_token_empty_returns_none(self) -> None:
        payload = _build_attachment_payload({"token": ""}, "file")
        self.assertIsNone(payload)

    def test_image_photos_map_extracts_inner_token(self) -> None:
        payload = _build_attachment_payload(
            {"photos": {"HeuMMFIshH4+": {"token": "inner-token"}}}, "image"
        )
        self.assertEqual({"token": "inner-token"}, payload)

    def test_image_photos_map_without_token_returns_none(self) -> None:
        payload = _build_attachment_payload(
            {"photos": {"key": {"width": 800}}}, "image"
        )
        self.assertIsNone(payload)

    def test_image_token_fallback(self) -> None:
        payload = _build_attachment_payload({"token": "tok-image"}, "image")
        self.assertEqual({"token": "tok-image"}, payload)

    def test_image_api_token_in_url_is_not_an_attachment_token(self) -> None:
        payload = _build_attachment_payload(
            {"url": "https://upload.example.com/up?apiToken=cdn-auth&photoIds=67890"},
            "image",
        )
        self.assertIsNone(payload)

    def test_image_empty_result_returns_none(self) -> None:
        payload = _build_attachment_payload({}, "image")
        self.assertIsNone(payload)


class SendFilePayloadTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._png_path = Path(self._tmpdir.name) / "report.png"
        self._xlsx_path = Path(self._tmpdir.name) / "report.xlsx"
        self._png_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20)
        self._xlsx_path.write_bytes(b"PK\x03\x04" + b"\x00" * 20)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _mock_upload_and_message(self, upload_result: dict) -> MagicMock:
        mock_client = MagicMock()

        upload_resp = MagicMock()
        upload_resp.status_code = 200
        upload_resp.json.return_value = upload_result
        upload_resp.raise_for_status.return_value = None

        msg_resp = MagicMock()
        msg_resp.status_code = 200
        msg_resp.json.return_value = {"ok": True}
        msg_resp.raise_for_status.return_value = None

        mock_client.post.side_effect = [upload_resp, msg_resp]
        return mock_client

    @patch("infrastructure.clients.max_client.httpx.Client")
    def test_png_sends_with_token_from_photos_map(
        self, mock_httpx_cls: MagicMock
    ) -> None:
        mock_inst = self._mock_upload_and_message(
            {"photos": {"img-999": {"token": "photo-token"}}}
        )
        mock_httpx_cls.return_value.__enter__.return_value = mock_inst
        client = MaxClient(base_url="http://test.internal", internal_token="secret")
        result = client.send_file("user-1", str(self._png_path), "Daily report")
        self.assertTrue(result["sent"])
        _, call_kwargs = mock_inst.post.call_args_list[1]
        body = call_kwargs["json"]
        attachment = body["attachments"][0]
        self.assertEqual("image", attachment["type"])
        self.assertEqual({"token": "photo-token"}, attachment["payload"])
        self.assertTrue(body["retry_on_attachment_not_ready"])

    @patch("infrastructure.clients.max_client.httpx.Client")
    def test_png_with_normalized_top_level_token(
        self, mock_httpx_cls: MagicMock
    ) -> None:
        mock_inst = self._mock_upload_and_message({"token": "image-token"})
        mock_httpx_cls.return_value.__enter__.return_value = mock_inst
        client = MaxClient(base_url="http://test.internal", internal_token="secret")
        result = client.send_file("user-1", str(self._png_path), "Daily report")
        self.assertTrue(result["sent"])
        _, call_kwargs = mock_inst.post.call_args_list[1]
        attachment = call_kwargs["json"]["attachments"][0]
        self.assertEqual({"token": "image-token"}, attachment["payload"])

    @patch("infrastructure.clients.max_client.httpx.Client")
    def test_file_with_token_uses_token_payload(
        self, mock_httpx_cls: MagicMock
    ) -> None:
        mock_inst = self._mock_upload_and_message({"token": "file-tok-111"})
        mock_httpx_cls.return_value.__enter__.return_value = mock_inst
        client = MaxClient(base_url="http://test.internal", internal_token="secret")
        result = client.send_file("user-1", str(self._xlsx_path), "Daily report")
        self.assertTrue(result["sent"])
        _, call_kwargs = mock_inst.post.call_args_list[1]
        attachment = call_kwargs["json"]["attachments"][0]
        self.assertEqual("file", attachment["type"])
        self.assertEqual({"token": "file-tok-111"}, attachment["payload"])

    @patch("infrastructure.clients.max_client.httpx.Client")
    def test_png_with_no_usable_result_returns_not_sent(
        self, mock_httpx_cls: MagicMock
    ) -> None:
        mock_inst = self._mock_upload_and_message({"url": "https://up.test/upload"})
        mock_httpx_cls.return_value.__enter__.return_value = mock_inst
        client = MaxClient(base_url="http://test.internal", internal_token="secret")
        result = client.send_file("user-1", str(self._png_path), "Daily report")
        self.assertFalse(result["sent"])
        self.assertIn("usable MAX attachment payload", result["error"])
        self.assertEqual(1, mock_inst.post.call_count)

    @patch("infrastructure.clients.max_client.httpx.Client")
    def test_send_text_reports_bot_service_http_error(
        self, mock_httpx_cls: MagicMock
    ) -> None:
        response = MagicMock()
        response.status_code = 502
        response.text = '{"detail":"MAX API 400: attachment.not.ready"}'
        mock_inst = MagicMock()
        mock_inst.post.return_value = response
        mock_httpx_cls.return_value.__enter__.return_value = mock_inst
        client = MaxClient(base_url="http://test.internal", internal_token="secret")
        result = client.send_text("user-1", "Hello")
        self.assertFalse(result["sent"])
        self.assertIn(
            "bot-service /internal/max/messages returned 502", result["error"]
        )

    @patch("infrastructure.clients.max_client.httpx.Client")
    def test_send_file_reports_upload_http_error(
        self, mock_httpx_cls: MagicMock
    ) -> None:
        upload_resp = MagicMock()
        upload_resp.status_code = 502
        upload_resp.text = '{"detail":"MAX upload 500"}'
        mock_inst = MagicMock()
        mock_inst.post.return_value = upload_resp
        mock_httpx_cls.return_value.__enter__.return_value = mock_inst
        client = MaxClient(base_url="http://test.internal", internal_token="secret")
        result = client.send_file("user-1", str(self._png_path), "Daily report")
        self.assertFalse(result["sent"])
        self.assertIn("bot-service /internal/max/uploads returned 502", result["error"])
        self.assertEqual(1, mock_inst.post.call_count)

    def test_send_message_raises_max_api_error_on_bot_service_http_error(self) -> None:
        response = MagicMock()
        response.status_code = 503
        response.text = "unavailable"
        mock_client = MagicMock()
        mock_client.post.return_value = response
        client = MaxClient(base_url="http://test.internal", internal_token="secret")
        with self.assertRaisesRegex(
            MaxApiError, "bot-service /internal/max/messages returned 503"
        ):
            client.send_message("user-1", "Hello", client=mock_client)


if __name__ == "__main__":
    unittest.main()
