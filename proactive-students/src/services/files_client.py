"""Клиент внутреннего API files-service.

Про S3, WebDAV и NextCloud здесь не знают ничего: файл кладёт и отдаёт
files-service, он же владеет реестром файлов и учётными данными хранилищ.
Сюда возвращаются только `file_id` и, для облака, готовые ссылки.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from src.config import Settings

logger = logging.getLogger(__name__)

# Категория файлов раздела в реестре files-service: префикс ключа в S3.
CATEGORY_PROACTIVE = "proactive"


class FilesServiceError(RuntimeError):
    """Файл не удалось положить в хранилище или достать из него.

    Отдельный тип, а не общий RuntimeError: вызывающий обязан превратить это в
    понятную человеку 502, а не записать документ, за которым ничего не лежит.
    """


class FilesClient:
    def __init__(
        self,
        base_url: str,
        internal_token: str,
        client: httpx.AsyncClient | None = None,
        timeout: float = 180.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.internal_token = internal_token
        self.client = client or httpx.AsyncClient(timeout=timeout)
        self._owns_client = client is None

    @classmethod
    def from_settings(
        cls, settings: Settings, client: httpx.AsyncClient | None = None
    ) -> "FilesClient":
        return cls(
            settings.files_service_url,
            settings.internal_service_token,
            client=client,
            timeout=settings.upload_timeout_seconds,
        )

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.internal_token:
            headers["X-Internal-Token"] = self.internal_token
        return headers

    async def upload(
        self,
        *,
        folder: str,
        filename: str,
        content: bytes,
        content_type: str,
        owner_profile_id: int | None,
        category: str = CATEGORY_PROACTIVE,
    ) -> dict[str, Any]:
        """Кладёт файл в папку раздела и возвращает его метаданные.

        Синхронно и до конца: пока файл не лёг в хранилище, строки вложения
        не появляется. Иначе в карточке остались бы ссылки в никуда.
        """
        data: dict[str, str] = {
            "category": category,
            "folder": folder,
            "owner_service": "proactive",
        }
        if owner_profile_id is not None:
            data["owner_profile_id"] = str(owner_profile_id)
        try:
            response = await self.client.post(
                f"{self.base_url}/internal/files",
                data=data,
                files={"file": (filename, content, content_type)},
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            raise FilesServiceError(
                f"хранилище не ответило при загрузке «{filename}»: {exc}"
            ) from exc
        if response.status_code >= 300:
            raise FilesServiceError(
                f"files-service вернул {response.status_code} при загрузке «{filename}»"
            )
        return response.json()

    async def open_content(self, file_id: int) -> httpx.Response:
        """Открывает поток содержимого файла; закрыть ответ -- дело вызывающего.

        Файл не читается в память целиком: держать фото в памяти ради
        пересылки незачем.
        """
        request = self.client.build_request(
            "GET",
            f"{self.base_url}/internal/files/{file_id}/content",
            headers=self._headers(),
        )
        try:
            response = await self.client.send(request, stream=True)
        except httpx.HTTPError as exc:
            raise FilesServiceError(f"files-service не ответил: {exc}") from exc
        if response.status_code >= 300:
            await response.aclose()
            raise FilesServiceError(
                f"files-service вернул {response.status_code} при чтении файла {file_id}"
            )
        return response

    async def delete(self, file_id: int) -> None:
        """Убирает файл из хранилища и реестра.

        Ошибка удаления не фатальна: это уборка за достижением, которую не удалось
        сохранить, и потерянный файл хуже не сделает.
        """
        try:
            response = await self.client.delete(
                f"{self.base_url}/internal/files/{file_id}", headers=self._headers()
            )
        except httpx.HTTPError as exc:
            logger.warning("files-service delete failed for file=%s: %s", file_id, exc)
            return
        if response.status_code >= 300 and response.status_code != 404:
            logger.warning(
                "files-service delete returned %s for file=%s",
                response.status_code,
                file_id,
            )
