from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
from fastapi.responses import StreamingResponse

from src.config import Settings

logger = logging.getLogger(__name__)


class FilesServiceError(RuntimeError):
    pass


class FilesClient:

    def __init__(
        self,
        base_url: str,
        internal_token: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.internal_token = internal_token
        self.client = client or httpx.AsyncClient(timeout=60)
        self._owns_client = client is None

    @classmethod
    def from_settings(
        cls, settings: Settings, client: httpx.AsyncClient | None = None
    ) -> "FilesClient":
        return cls(
            settings.files_service_internal_url,
            settings.internal_service_token,
            client=client,
        )

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    def _headers(self) -> dict[str, str]:
        return {"X-Internal-Token": self.internal_token} if self.internal_token else {}

    async def upload(
        self,
        *,
        content: bytes,
        filename: str,
        content_type: str,
        category: str = "avatar",
        owner_profile_id: int | None = None,
    ) -> dict[str, Any]:
        data: dict[str, str] = {"category": category, "owner_service": "users"}
        if owner_profile_id is not None:
            data["owner_profile_id"] = str(owner_profile_id)
        try:
            response = await self.client.post(
                f"{self.base_url}/internal/files",
                files={"file": (filename, content, content_type)},
                data=data,
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            raise FilesServiceError(
                f"files-service upload request failed: {exc}"
            ) from exc
        if response.status_code >= 300:
            raise FilesServiceError(
                f"files-service upload returned {response.status_code}: {response.text}"
            )
        return response.json()

    async def open_content(self, file_id: int) -> httpx.Response:
        request = self.client.build_request(
            "GET",
            f"{self.base_url}/internal/files/{file_id}/content",
            headers=self._headers(),
        )
        try:
            response = await self.client.send(request, stream=True)
        except httpx.HTTPError as exc:
            raise FilesServiceError(
                f"files-service download request failed: {exc}"
            ) from exc
        if response.status_code >= 300:
            await response.aread()
            await response.aclose()
            raise FilesServiceError(
                f"files-service download returned {response.status_code}: {response.text}"
            )
        return response

    async def proxy_content(
        self, file_id: int, *, headers: dict[str, str] | None = None
    ) -> StreamingResponse:
        upstream = await self.open_content(file_id)

        async def body() -> AsyncIterator[bytes]:
            """Возвращает тело ответа внешнего сервиса."""
            try:
                async for chunk in upstream.aiter_bytes():
                    yield chunk
            finally:
                await upstream.aclose()

        passthrough = {
            name: upstream.headers[name]
            for name in ("content-length", "content-disposition")
            if name in upstream.headers
        }
        return StreamingResponse(
            body(),
            media_type=upstream.headers.get("content-type", "application/octet-stream"),
            headers={**passthrough, **(headers or {})},
        )

    async def delete(self, file_id: int) -> None:
        try:
            response = await self.client.delete(
                f"{self.base_url}/internal/files/{file_id}", headers=self._headers()
            )
        except httpx.HTTPError as exc:
            raise FilesServiceError(
                f"files-service delete request failed: {exc}"
            ) from exc

        if response.status_code >= 300 and response.status_code != 404:
            raise FilesServiceError(
                f"files-service delete returned {response.status_code}: {response.text}"
            )
