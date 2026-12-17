from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import httpx

from config import get_settings

logger = logging.getLogger(__name__)

_UPLOAD_TYPE_BY_SUFFIX = {".png": "image", ".jpg": "image", ".jpeg": "image"}


class MaxApiError(RuntimeError):
    pass


def _non_empty(value: Any) -> bool:
    return value not in (None, "", [], {})


def _token_from_photos(photos: Any) -> str | None:

    if not isinstance(photos, dict):
        return None
    for value in photos.values():
        if isinstance(value, dict) and _non_empty(value.get("token")):
            return str(value["token"])
    return None


def _build_attachment_payload(
    upload_result: dict[str, Any], upload_type: str
) -> dict[str, Any] | None:
    token = upload_result.get("token")
    if _non_empty(token):
        return {"token": token}

    if upload_type == "image":
        token = _token_from_photos(upload_result.get("photos"))
        if token:
            return {"token": token}

    return None


class MaxClient:

    def __init__(
        self, base_url: str | None = None, internal_token: str | None = None
    ) -> None:
        settings = get_settings()
        self._base_url = (base_url or settings.bot_service_internal_url).rstrip("/")
        self._internal_token = (
            internal_token
            if internal_token is not None
            else settings.internal_service_token
        )

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._internal_token:
            headers["X-Internal-Token"] = self._internal_token
        return headers

    @staticmethod
    def _json_response(response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json() if response.content else {}
        except ValueError:
            data = {"raw": response.text}
        return data if isinstance(data, dict) else {"data": data}

    @staticmethod
    def _raise_for_bot_error(path: str, response: httpx.Response) -> None:
        if response.status_code >= 300:
            raise MaxApiError(
                f"bot-service {path} returned {response.status_code}: {response.text}"
            )

    def _post_json(
        self, client: httpx.Client, path: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        response = client.post(
            f"{self._base_url}{path}", json=body, headers=self._headers()
        )
        self._raise_for_bot_error(path, response)
        return self._json_response(response)

    def send_message(
        self,
        user_id: str,
        text: str,
        *,
        attachments: list[dict[str, Any]] | None = None,
        retry_on_attachment_not_ready: bool = False,
        client: httpx.Client | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"target": {"user_id": user_id}, "text": text}
        if attachments:
            body["attachments"] = attachments
        if retry_on_attachment_not_ready:
            body["retry_on_attachment_not_ready"] = True
        if client is not None:
            return self._post_json(client, "/internal/max/messages", body)
        with httpx.Client(timeout=20) as owned_client:
            return self._post_json(owned_client, "/internal/max/messages", body)

    def send_text(self, user_id: str, text: str) -> dict[str, object]:
        try:
            response = self.send_message(user_id, text)
            return {
                "user_id": user_id,
                "text": text,
                "sent": True,
                "response": response,
            }
        except (MaxApiError, httpx.HTTPError) as exc:
            logger.error("bot-service send_text failed: %s", exc)
            return {"user_id": user_id, "text": text, "sent": False, "error": str(exc)}

    def send_file(
        self, user_id: str, file_path: str, caption: str
    ) -> dict[str, object]:
        path = Path(file_path)
        upload_type = _UPLOAD_TYPE_BY_SUFFIX.get(path.suffix.lower(), "file")
        try:
            with httpx.Client(timeout=90) as client:
                headers = self._headers()
                upload_headers = {
                    k: v for k, v in headers.items() if k != "Content-Type"
                }
                with path.open("rb") as fh:
                    upload_response = client.post(
                        f"{self._base_url}/internal/max/uploads",
                        params={"upload_type": upload_type},
                        files={"file": (path.name, fh)},
                        headers=upload_headers,
                    )
                self._raise_for_bot_error("/internal/max/uploads", upload_response)
                upload_result = self._json_response(upload_response)
                payload = _build_attachment_payload(upload_result, upload_type)
                if payload is None:
                    return {
                        "user_id": user_id,
                        "file_path": file_path,
                        "caption": caption,
                        "sent": False,
                        "error": "bot-service upload result did not contain a usable MAX attachment payload",
                    }
                attachment = {"type": upload_type, "payload": payload}
                response = self.send_message(
                    user_id,
                    caption,
                    attachments=[attachment],
                    retry_on_attachment_not_ready=True,
                    client=client,
                )
            return {
                "user_id": user_id,
                "file_path": file_path,
                "caption": caption,
                "sent": True,
                "response": response,
            }
        except (MaxApiError, httpx.HTTPError) as exc:
            logger.error("bot-service send_file failed: %s", exc)
            return {
                "user_id": user_id,
                "file_path": file_path,
                "caption": caption,
                "sent": False,
                "error": str(exc),
            }
