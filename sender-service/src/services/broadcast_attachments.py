from __future__ import annotations

import logging
import mimetypes
from typing import Any

from src.config import get_settings
from src.services.files_client import FilesClient
from src.services.max_client import MaxClient

logger = logging.getLogger(__name__)

# Лимиты по типам вложений (см. правила ТЗ). Ограничены сверху инфраструктурным
# потолком upload_max_file_size_bytes. Остаются здесь, а не в files-service: это
# доменное правило рассылок, а не файлового хранилища.
IMAGE_MAX_BYTES = 50 * 1024 * 1024
VIDEO_MAX_BYTES = 250 * 1024 * 1024
FILE_MAX_BYTES = 1024 * 1024 * 1024


def _guess_image_content_type(filename: str, fallback: str | None = None) -> str | None:
    """MIME изображения по имени файла. Раньше жил в S3Storage, который переехал в
    files-service; здесь нужен до загрузки, чтобы отклонить не-изображение."""
    if fallback and fallback.startswith("image/"):
        return fallback
    guessed, _ = mimetypes.guess_type(filename)
    if guessed and guessed.startswith("image/"):
        return guessed
    return None


class BroadcastAttachmentService:
    def __init__(
        self, client: MaxClient, files_client: FilesClient | None = None
    ) -> None:
        self.client = client
        self.files_client = files_client

    @staticmethod
    def normalize_type(attachment_type: str | None) -> str | None:
        if attachment_type is None:
            return None
        normalized = attachment_type.strip().lower()
        if normalized in {"document", "file"}:
            return "file"
        if normalized == "image":
            return "image"
        if normalized == "video":
            return "video"
        return None

    @staticmethod
    def max_bytes_for(normalized_type: str) -> int:
        """Возвращает максимальный размер файла."""
        if normalized_type == "image":
            return IMAGE_MAX_BYTES
        if normalized_type == "video":
            return VIDEO_MAX_BYTES
        return FILE_MAX_BYTES

    def serialize(self, broadcast: Any) -> dict[str, Any] | None:
        if not getattr(broadcast, "attachment_type", None):
            return None
        file_id = getattr(broadcast, "attachment_file_id", None)
        return {
            "type": broadcast.attachment_type,
            "delivery_type": broadcast.attachment_type,
            "file_id": file_id,
            "object_key": getattr(broadcast, "attachment_object_key", None),
            "original_filename": broadcast.attachment_filename,
            "mime_type": broadcast.attachment_content_type,
            "size": broadcast.attachment_size,
            # Ссылка на собственную ручку сервиса, а не на бакет: бакет приватный, и
            # решать, кому видно вложение, может только тот, кто знает права на рассылку.
            "url": f"/api/sender/broadcasts/{broadcast.id}/attachment"
            if file_id
            else None,
        }

    async def store(
        self,
        broadcast_id: int,
        *,
        attachment_type: str,
        filename: str,
        content: bytes,
        content_type: str | None,
        prefix: str | None = None,
    ) -> dict[str, Any]:
        """Сохраняет файл и возвращает его метаданные."""
        normalized_type = self.normalize_type(attachment_type)
        logger.info(
            "Storing broadcast attachment: broadcast_id=%s requested_type=%s normalized_type=%s filename=%s content_type=%s size=%s",
            broadcast_id,
            attachment_type,
            normalized_type,
            filename,
            content_type,
            len(content),
        )
        if normalized_type not in {"image", "video", "file"}:
            raise ValueError("Недопустимый тип вложения")
        limit = min(
            self.max_bytes_for(normalized_type),
            get_settings().upload_max_file_size_bytes,
        )
        if len(content) > limit:
            raise ValueError("Файл слишком большой")
        if self.files_client is None or not self.files_client.configured:
            raise ValueError("Хранилище вложений не настроено")

        effective_content_type = content_type or "application/octet-stream"
        if normalized_type == "image":
            detected = _guess_image_content_type(filename, effective_content_type)
            if not detected or not detected.startswith("image/"):
                raise ValueError(
                    "В качестве изображения нужно выбрать файл изображения"
                )
            effective_content_type = detected
        elif content_type and content_type.startswith("image/"):
            detected = _guess_image_content_type(filename, content_type)
            if detected:
                effective_content_type = detected

        stored = await self.files_client.upload(
            content=content,
            filename=filename,
            content_type=effective_content_type,
            broadcast_id=broadcast_id,
            prefix=prefix,
        )
        return {
            "attachment_type": normalized_type,
            "attachment_file_id": int(stored["id"]),
            "attachment_object_key": stored.get("object_key"),
            "attachment_filename": filename,
            "attachment_content_type": effective_content_type,
            "attachment_size": len(content),
            "telegram_file_id": None,
        }

    @staticmethod
    def _token_from_photos_map(photos: Any) -> str | None:

        if not isinstance(photos, dict):
            return None
        for value in photos.values():
            if isinstance(value, dict) and value.get("token") not in (None, ""):
                return str(value["token"])
        return None

    @classmethod
    def build_payload(
        cls, upload_type: str, uploaded_attachment: Any
    ) -> dict[str, Any] | None:
        if not isinstance(uploaded_attachment, dict):
            return None
        token = uploaded_attachment.get("token")
        if token in (None, "") and upload_type == "image":
            token = cls._token_from_photos_map(uploaded_attachment.get("photos"))
        if token not in (None, ""):
            return {"token": str(token)}
        if upload_type == "image":
            photos = uploaded_attachment.get("photos")
            if photos not in (None, "", [], {}):
                return {"photos": photos}
        return None

    @staticmethod
    def upload_type_for(broadcast: Any) -> str:
        return (
            broadcast.attachment_type
            if broadcast.attachment_type in {"image", "video"}
            else "file"
        )

    async def build_max_payloads(self, broadcast: Any) -> list[dict[str, Any]] | None:
        if not broadcast.attachment_file_id or not broadcast.attachment_type:
            return None
        if self.files_client is None or not self.files_client.configured:
            raise ValueError("Хранилище вложений не настроено")
        filename = broadcast.attachment_filename or f"broadcast-{broadcast.id}"
        upload_type = self.upload_type_for(broadcast)
        attachment_bytes = await self.files_client.download_bytes(
            broadcast.attachment_file_id
        )
        uploaded_attachment = await self.client.upload_media(
            upload_type,
            filename=filename,
            content=attachment_bytes,
            content_type=broadcast.attachment_content_type,
        )
        payload = self.build_payload(upload_type, uploaded_attachment)
        if payload is None:
            raise ValueError("MAX не вернул данные загруженного вложения")
        return [{"type": upload_type, "payload": payload}]

    def build_telegram_payloads(self, broadcast: Any) -> list[dict[str, Any]] | None:
        if not broadcast.attachment_file_id or not broadcast.attachment_type:
            return None
        file_id = getattr(broadcast, "telegram_file_id", None)
        if not file_id:
            return None
        return [
            {"type": self.upload_type_for(broadcast), "payload": {"file_id": file_id}}
        ]

    async def telegram_source(
        self, broadcast: Any
    ) -> tuple[str, str, bytes, str | None] | None:
        if not broadcast.attachment_file_id or not broadcast.attachment_type:
            return None
        if self.files_client is None or not self.files_client.configured:
            raise ValueError("Хранилище вложений не настроено")
        filename = broadcast.attachment_filename or f"broadcast-{broadcast.id}"
        attachment_bytes = await self.files_client.download_bytes(
            broadcast.attachment_file_id
        )
        return (
            self.upload_type_for(broadcast),
            filename,
            attachment_bytes,
            broadcast.attachment_content_type,
        )
