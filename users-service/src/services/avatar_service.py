from __future__ import annotations

import logging
import mimetypes
from pathlib import PurePath

from fastapi import HTTPException, UploadFile, status

from src.db.models import Profile
from src.services.files_client import FilesClient, FilesServiceError

logger = logging.getLogger(__name__)


ALLOWED_AVATAR_TYPES: frozenset[str] = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/gif"}
)


_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def _sniff_content_type(content: bytes) -> str | None:
    for signature, content_type in _SIGNATURES:
        if content.startswith(signature):
            return content_type
    # RIFF....WEBP
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return None


def _declared_content_type(upload: UploadFile) -> str | None:
    declared = (upload.content_type or "").split(";")[0].strip().lower()
    if declared in ALLOWED_AVATAR_TYPES:
        return declared
    guessed, _ = mimetypes.guess_type(upload.filename or "")
    if guessed in ALLOWED_AVATAR_TYPES:
        return guessed
    return None


async def read_avatar_upload(
    upload: UploadFile, *, max_bytes: int
) -> tuple[bytes, str, str]:
    if _declared_content_type(upload) is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Аватар должен быть изображением: PNG, JPEG, WEBP или GIF",
        )
    content = await upload.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Файл пустой"
        )
    if len(content) > max_bytes:
        limit_mb = max_bytes // (1024 * 1024)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Файл слишком большой: максимум {limit_mb} МБ",
        )

    sniffed = _sniff_content_type(content)
    if sniffed is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Не удалось распознать изображение: поддерживаются PNG, JPEG, WEBP и GIF",
        )
    filename = PurePath(upload.filename or "avatar").name
    return content, filename, sniffed


async def set_profile_avatar(
    profile: Profile, upload: UploadFile, *, files: FilesClient, max_bytes: int
) -> int | None:
    content, filename, content_type = await read_avatar_upload(
        upload, max_bytes=max_bytes
    )
    try:
        stored = await files.upload(
            content=content,
            filename=filename,
            content_type=content_type,
            category="avatar",
            owner_profile_id=profile.id,
        )
    except FilesServiceError as exc:
        logger.warning("Avatar upload failed for profile %s: %s", profile.id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Файловое хранилище недоступно",
        )
    previous_file_id = profile.avatar_file_id
    profile.avatar_file_id = int(stored["id"])
    return previous_file_id


async def discard_avatar(file_id: int | None, *, files: FilesClient) -> None:
    if file_id is None:
        return
    try:
        await files.delete(file_id)
    except FilesServiceError as exc:
        logger.warning("Failed to delete avatar file %s: %s", file_id, exc)
