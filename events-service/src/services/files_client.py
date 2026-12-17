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

# Категория файлов раздела в реестре files-service. Определяет префикс ключа
# в S3 и -- если так настроен files-service -- переезд в NextCloud.
CATEGORY_EVENT = "event"
# Служебные записки и распоряжения: общие папки дирекции в облаке.
CATEGORY_EVENT_OFFICIAL = "event_official"


class FilesServiceError(RuntimeError):
    """Файл не удалось положить в хранилище или достать из него.

    Отдельный тип, а не общий RuntimeError: вызывающий обязан превратить это в
    понятную человеку 502, а не записать документ, за которым ничего не лежит.
    """


class CuratorReportInputError(FilesServiceError):
    """A report requires human/source correction; retry cannot fix it."""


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

    async def ensure_folder(self, folder: str) -> dict[str, Any]:
        """Создаёт папку мероприятия в облаке; повторный вызов безвреден."""
        try:
            response = await self.client.post(
                f"{self.base_url}/internal/files/folders",
                json={"category": CATEGORY_EVENT, "folder": folder},
                headers={**self._headers(), "Content-Type": "application/json"},
            )
        except httpx.HTTPError as exc:
            raise FilesServiceError(
                f"files-service не ответил при создании папки «{folder}»: {exc}"
            ) from exc
        if response.status_code >= 300:
            raise FilesServiceError(
                f"files-service вернул {response.status_code} при создании папки «{folder}»"
            )
        return response.json()

    async def upload(
        self,
        *,
        folder: str,
        filename: str,
        content: bytes,
        content_type: str,
        owner_profile_id: int | None,
        category: str = CATEGORY_EVENT,
    ) -> dict[str, Any]:
        """Кладёт файл в папку мероприятия и возвращает его метаданные.

        Синхронно и до конца: пока файл не лёг в хранилище, строки документа
        не появляется. Иначе в карточке остались бы ссылки в никуда.
        """
        data: dict[str, str] = {
            "category": category,
            "folder": folder,
            "owner_service": "events",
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

    async def write_news(self, folder: str, text: str) -> None:
        try:
            response = await self.client.post(f'{self.base_url}/internal/files/news-text',
                json={'folder':folder,'text':text},headers=self._headers())
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise FilesServiceError('Не удалось сохранить Новость.txt') from exc

    async def delete_event_assets(self, folder: str, file_ids: list[int]) -> None:
        """Strict, idempotent cleanup; failure must preserve the event for retry."""
        try:
            response = await self.client.request('DELETE', f'{self.base_url}/internal/files/event-assets',
                json={'folder':folder,'file_ids':file_ids}, headers=self._headers())
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise FilesServiceError('Не удалось удалить папку и файлы мероприятия') from exc

    async def cleanup_signed_projects(self, folder: str, scan_file_id: int, file_ids: list[int]) -> None:
        try:
            response = await self.client.post(f'{self.base_url}/internal/files/event-templates/cleanup-signed',
                json={'folder': folder, 'scan_file_id': scan_file_id, 'file_ids': file_ids}, headers=self._headers())
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise FilesServiceError('Word-проекты пока не удалены; система повторит попытку') from exc

    async def open_content(self, file_id: int) -> httpx.Response:
        """Открывает поток содержимого файла; закрыть ответ -- дело вызывающего.

        Файл не читается в память целиком: скан распоряжения бывает на десятки
        мегабайт, и держать его в памяти ради пересылки незачем.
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

    async def template_editor(self, file_id: int, folder_url: str) -> str:
        try:
            response = await self.client.get(
                f"{self.base_url}/internal/files/event-templates/{file_id}/editor",
                params={"folder_url": folder_url}, headers=self._headers())
            response.raise_for_status()
            return response.json()["edit_url"]
        except (httpx.HTTPError, KeyError) as exc:
            raise FilesServiceError("Не удалось открыть облачный редактор проекта") from exc

    async def open_template_content(self, file_id: int) -> httpx.Response:
        try:
            response = await self.client.get(
                f"{self.base_url}/internal/files/event-templates/{file_id}/content",
                headers=self._headers())
            response.raise_for_status()
            return response
        except httpx.HTTPError as exc:
            raise FilesServiceError("Не удалось прочитать текущую версию проекта") from exc

    async def replace_template_content(self, file_id: int, content: bytes, *, etag: str) -> None:
        if not etag or etag == "*":
            raise FilesServiceError("Облако не вернуло точную версию проекта; изменение отменено")
        try:
            response = await self.client.put(
                f"{self.base_url}/internal/files/event-templates/{file_id}/content",
                headers={**self._headers(), "If-Match": etag},
                files={"file": ("project.docx", content, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise FilesServiceError("Проект изменён или временно заблокирован; обновление будет повторено") from exc

    async def metadata(self, file_id: int) -> dict:
        try:
            response = await self.client.get(f"{self.base_url}/internal/files/{file_id}", headers=self._headers())
            response.raise_for_status()
            value = response.json()
            if not isinstance(value, dict):raise ValueError("invalid metadata")
            return value
        except (httpx.HTTPError, ValueError) as exc:
            raise FilesServiceError("Не удалось проверить ранее загруженный файл") from exc

    async def delete(self, file_id: int) -> None:
        """Убирает файл из хранилища и реестра.

        Ошибка удаления не считается фатальной для вызывающего: строку
        документа надо убрать в любом случае, иначе в карточке останется
        запись, которую невозможно снять.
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

    async def store_curator_report(self, *, content: bytes, filename: str, target_share_url: str, fingerprint: str) -> dict:
        try:
            response = await self.client.post(f"{self.base_url}/internal/files/curator-report",
                headers=self._headers(), data={"filename": filename, "target_share_url": target_share_url, "fingerprint": fingerprint},
                files={"file": ("report.docx", content, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
            if response.status_code == 422:
                raise CuratorReportInputError(str(response.json().get('detail') or 'Требуется проверка формы подтверждения')[:600])
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise FilesServiceError("Подтверждение кураторской работы сохранено в очереди; облако временно недоступно") from exc

    async def cleanup_news_assets(self, folder: str) -> None:
        try:
            response=await self.client.request('DELETE',f'{self.base_url}/internal/files/event-news-assets',
                json={'folder':folder},headers=self._headers())
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise FilesServiceError('Удаление временных материалов новости будет повторено')from exc
