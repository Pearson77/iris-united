from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import AsyncIterator
from pathlib import PurePath

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import or_, select

from src.db.models import (
    BACKEND_NEXTCLOUD,
    BACKEND_S3,
    CATEGORIES,
    CATEGORY_GENERAL,
    StoredFile,
)
from src.repositories.file_repository import FileRepository
from src.repositories.nextcloud_storage import NextCloudError, NextCloudStorage, sanitize_path
from src.repositories.s3_storage import S3Storage, S3StorageError

logger = logging.getLogger(__name__)


CHUNK_SIZE = 1024 * 1024


class FileError(ValueError):
    pass


class FileService:

    def __init__(
        self,
        session: AsyncSession,
        storage: S3Storage,
        *,
        max_upload_bytes: int,
        nextcloud: NextCloudStorage | None = None,
        cloud_categories: frozenset[str] = frozenset(),
    ) -> None:
        self.session = session
        self.storage = storage
        self.nextcloud = nextcloud
        self.cloud_categories = cloud_categories
        self.max_upload_bytes = max_upload_bytes
        self.repo = FileRepository(session)

    def backend_for(self, category: str) -> str:
        """Куда уедет файл этой категории.

        Решает категория (и настройка FILES_NEXTCLOUD_CATEGORIES), а не
        вызывающий: иначе один и тот же документ мероприятия мог бы оказаться
        то в S3, то в облаке.
        """
        return BACKEND_NEXTCLOUD if category in self.cloud_categories else BACKEND_S3

    def _require_nextcloud(self) -> NextCloudStorage:
        if self.nextcloud is None or not self.nextcloud.configured:
            raise FileError(
                "Облако cloud.mirea.ru не настроено: обратитесь к администратору"
            )
        return self.nextcloud

    async def ensure_cloud_folder(self, folder: str) -> dict:
        """Создаёт папку мероприятия и возвращает ссылку на неё."""
        cloud = self._require_nextcloud()
        try:
            path = await cloud.ensure_folder(folder)
            link = await cloud.public_link(path, folder=True)
            if not link:
                raise NextCloudError('Не удалось создать общедоступную ссылку папки')
        except NextCloudError as exc:
            raise FileError(str(exc)) from exc
        return {"folder": path, "external_url": link}

    async def upload_to_cloud(
        self,
        upload: UploadFile,
        *,
        folder: str,
        category: str,
        owner_service: str = "",
        owner_profile_id: int | None = None,
    ) -> StoredFile:
        """Кладёт файл в папку мероприятия в NextCloud.

        Содержимое читается в память целиком: WebDAV NextCloud не принимает
        chunked-запрос без длины, а документ мероприятия — это скан на единицы
        мегабайт, ограниченный EVENTS_MAX_UPLOAD_BYTES, а не гигабайтная
        выгрузка.
        """
        cloud = self._require_nextcloud()
        normalized_category = self.normalize_category(category)
        filename = PurePath(upload.filename or "file").name
        checksum, size = await self._digest_upload(upload)
        content_type = self._effective_content_type(upload)
        content = await upload.read()

        try:
            # Одноимённый файл не перезаписываем: у прежней версии документа
            # остаётся своя строка в реестре, и удаление её унесло бы новый
            # файл. В общих папках дирекции рядом ещё и чужие документы.
            path = await cloud.upload(
                folder=folder,
                filename=filename,
                content=content,
                content_type=content_type,
                keep_existing=True,
            )
            link = await cloud.public_link(path)
        except NextCloudError as exc:
            # Ничего не регистрируем: строка файла, за которой в облаке ничего
            # не лежит, хуже честной ошибки — её потом не отличить от настоящей.
            raise FileError(str(exc)) from exc

        return await self.repo.create(
            object_key=path,
            original_filename=filename,
            content_type=content_type,
            size_bytes=size,
            checksum_sha256=checksum,
            category=normalized_category,
            owner_service=owner_service,
            owner_profile_id=owner_profile_id,
            backend=BACKEND_NEXTCLOUD,
            external_url=link,
        )

    def _require_storage(self) -> None:
        if not self.storage.configured:
            raise FileError("Файловое хранилище не настроено")

    @staticmethod
    def normalize_category(category: str | None) -> str:
        value = (category or CATEGORY_GENERAL).strip().lower()
        if value not in CATEGORIES:
            raise FileError(f"Неизвестная категория файла: {value}")
        return value

    async def _digest_upload(self, upload: UploadFile) -> tuple[str, int]:
        digest = hashlib.sha256()
        size = 0
        await upload.seek(0)
        while chunk := await upload.read(CHUNK_SIZE):
            digest.update(chunk)
            size += len(chunk)
            if size > self.max_upload_bytes:
                raise FileError("Файл слишком большой")
        await upload.seek(0)
        if size == 0:
            raise FileError("Файл пустой")
        return digest.hexdigest(), size

    @staticmethod
    async def _chunks(upload: UploadFile) -> AsyncIterator[bytes]:
        while chunk := await upload.read(CHUNK_SIZE):
            yield chunk

    @staticmethod
    def _effective_content_type(upload: UploadFile) -> str:
        declared = (upload.content_type or "").strip()
        if declared and declared != "application/octet-stream":
            return declared
        guessed = S3Storage.guess_image_content_type(upload.filename or "")
        return guessed or declared or "application/octet-stream"

    async def upload(
        self,
        upload: UploadFile,
        *,
        category: str | None = None,
        owner_service: str = "",
        owner_profile_id: int | None = None,
        prefix: str | None = None,
    ) -> StoredFile:
        self._require_storage()
        normalized_category = self.normalize_category(category)
        filename = PurePath(upload.filename or "file").name
        checksum, size = await self._digest_upload(upload)
        content_type = self._effective_content_type(upload)
        object_key = self.storage.make_object_key(
            normalized_category, filename, prefix=prefix
        )

        await self.storage.upload_stream(
            object_key=object_key,
            stream=self._chunks(upload),
            payload_hash=checksum,
            content_length=size,
            content_type=content_type,
        )
        return await self.repo.create(
            object_key=object_key,
            original_filename=filename,
            content_type=content_type,
            size_bytes=size,
            checksum_sha256=checksum,
            category=normalized_category,
            owner_service=owner_service,
            owner_profile_id=owner_profile_id,
        )

    async def replace_content(
        self, stored: StoredFile, upload: UploadFile
    ) -> StoredFile:
        self._require_storage()
        filename = PurePath(upload.filename or stored.original_filename or "file").name
        checksum, size = await self._digest_upload(upload)
        content_type = self._effective_content_type(upload)
        previous_key = stored.object_key
        object_key = self.storage.make_object_key(stored.category, filename)

        await self.storage.upload_stream(
            object_key=object_key,
            stream=self._chunks(upload),
            payload_hash=checksum,
            content_length=size,
            content_type=content_type,
        )
        stored.object_key = object_key
        stored.original_filename = filename
        stored.content_type = content_type
        stored.size_bytes = size
        stored.checksum_sha256 = checksum
        await self.session.flush()
        await self._discard_object(previous_key)
        return stored

    async def copy(
        self, stored: StoredFile, *, owner_profile_id: int | None = None
    ) -> StoredFile:
        self._require_storage()
        object_key = self.storage.make_object_key(
            stored.category, stored.original_filename
        )
        await self.storage.copy_object(stored.object_key, object_key)
        return await self.repo.create(
            object_key=object_key,
            original_filename=stored.original_filename,
            content_type=stored.content_type,
            size_bytes=stored.size_bytes,
            checksum_sha256=stored.checksum_sha256,
            category=stored.category,
            owner_service=stored.owner_service,
            owner_profile_id=owner_profile_id
            if owner_profile_id is not None
            else stored.owner_profile_id,
        )

    async def register_existing(
        self,
        *,
        object_key: str,
        original_filename: str = "",
        content_type: str = "",
        size_bytes: int = 0,
        category: str | None = None,
        owner_service: str = "",
        owner_profile_id: int | None = None,
    ) -> StoredFile:
        existing = await self.repo.get_by_object_key(object_key)
        if existing is not None:
            return existing
        return await self.repo.create(
            object_key=object_key,
            original_filename=original_filename or PurePath(object_key).name,
            content_type=content_type or "application/octet-stream",
            size_bytes=size_bytes,
            checksum_sha256="",
            category=self.normalize_category(category),
            owner_service=owner_service,
            owner_profile_id=owner_profile_id,
        )

    async def delete(self, stored: StoredFile) -> None:
        await self.delete_stored(stored)

    async def delete_event_assets(self, folder: str, file_ids: list[int]) -> int:
        """Delete exactly one event directory, then its registry rows. Retry-safe."""
        if folder and (folder != sanitize_path(folder) or len(folder.split('/')) != 2
            or not re.match(r'^(?:\d{4}|Без срока) .+', folder.split('/')[1])):
            raise FileError('Некорректный путь папки мероприятия')
        conditions = [StoredFile.id.in_(file_ids)]
        if folder:
            conditions.append((StoredFile.backend == BACKEND_NEXTCLOUD) & StoredFile.object_key.startswith(folder+'/', autoescape=True))
        rows = list((await self.session.scalars(select(StoredFile).where(or_(*conditions)).with_for_update())).all())
        for stored in rows:
            if stored.owner_service != 'events' or stored.category not in ('event','event_official'):
                raise FileError('Файл принадлежит другому разделу')
            if stored.backend == BACKEND_NEXTCLOUD and (not folder or not stored.object_key.startswith(folder+'/')):
                raise FileError('Облачный файл находится за пределами папки мероприятия')
            if stored.backend not in (BACKEND_NEXTCLOUD, BACKEND_S3):
                raise FileError('Неизвестное хранилище файла')
        try:
            if folder:
                cloud = self._require_nextcloud()
                if not cloud.root_path:
                    raise FileError('Корневая папка облака не настроена')
                await cloud.delete(folder)
                # Deleting and then recreating the same path must not reuse the
                # process cache that says its parents already exist.
                cloud.forget_folder(folder)
            for stored in rows:
                if stored.backend == BACKEND_S3:
                    self._require_storage()
                    await self.storage.delete_object(stored.object_key)
        except (NextCloudError, S3StorageError) as exc:
            raise FileError(str(exc)) from exc
        for stored in rows:
            await self.repo.delete(stored)
        return len(rows)

    async def delete_stored(self, stored: StoredFile) -> None:
        """Удаляет файл из того хранилища, в котором он лежит."""
        backend = stored.backend or BACKEND_S3
        object_key = stored.object_key
        await self.repo.delete(stored)
        if backend == BACKEND_NEXTCLOUD:
            await self._discard_cloud_object(object_key)
        else:
            await self._discard_object(object_key)

    async def cleanup_signed_projects(self, folder: str, scan_file_id: int, file_ids: list[int]) -> int:
        """Delete exact Word files, never a directory; fail strictly for retry."""
        if (not folder or folder != sanitize_path(folder) or len(folder.split('/')) != 2
            or not re.match(r'^(?:\d{4}|Без срока) .+', folder.split('/')[1])):
            raise FileError('Некорректная папка мероприятия')
        scan = await self.session.get(StoredFile, scan_file_id)
        def belongs(stored):
            # Older event documents kept event_official after moving into the
            # event folder. Ownership, backend and the exact folder still apply.
            return stored is not None and stored.owner_service == 'events' and stored.category in ('event', 'event_official') and stored.backend == BACKEND_NEXTCLOUD and stored.object_key.startswith(folder + '/')
        if not belongs(scan) or not scan.original_filename.lower().endswith(('.pdf', '.jpg', '.jpeg', '.png')):
            raise FileError('Подписанный скан не найден в папке мероприятия')
        if scan_file_id in file_ids:
            raise FileError('Подписанный скан нельзя удалять как проект')
        rows = list((await self.session.scalars(select(StoredFile).where(StoredFile.id.in_(file_ids)).with_for_update())).all())
        for stored in rows:
            if not belongs(stored) or not stored.original_filename.lower().endswith(('.docx', '.doc')):
                raise FileError('Удалять можно только Word-проекты из той же папки мероприятия')
        cloud = self._require_nextcloud()
        try:
            for stored in rows:
                await cloud.delete(stored.object_key)
        except NextCloudError as exc:
            raise FileError('Не удалось удалить Word-проект; операция будет повторена') from exc
        for stored in rows:
            await self.repo.delete(stored)
        return len(rows)

    async def _discard_object(self, object_key: str) -> None:
        if not object_key or not self.storage.configured:
            return
        try:
            await self.storage.delete_object(object_key)
        except S3StorageError as exc:
            logger.warning("Failed to delete S3 object %s: %s", object_key, exc)

    async def _discard_cloud_object(self, path: str) -> None:
        """Неудачное удаление в облаке не откатывает удаление записи.

        Файл могли убрать руками прямо из cloud.mirea.ru, и запись о нём должна
        уйти в любом случае — иначе в карточке останется документ, который
        невозможно снять.
        """
        if not path or self.nextcloud is None or not self.nextcloud.configured:
            return
        try:
            await self.nextcloud.delete(path)
        except NextCloudError as exc:
            logger.warning("Failed to delete NextCloud object %s: %s", path, exc)


def serialize_file(stored: StoredFile) -> dict:
    return {
        "id": stored.id,
        "object_key": stored.object_key,
        "original_filename": stored.original_filename,
        "content_type": stored.content_type,
        "size_bytes": stored.size_bytes,
        "checksum_sha256": stored.checksum_sha256,
        "category": stored.category,
        "backend": stored.backend,
        "external_url": stored.external_url,
        "owner_service": stored.owner_service,
        "owner_profile_id": stored.owner_profile_id,
        "created_at": stored.created_at.isoformat() if stored.created_at else None,
        "updated_at": stored.updated_at.isoformat() if stored.updated_at else None,
    }
