from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Header, HTTPException, Query, UploadFile, status
import hashlib
import httpx
from pydantic import BaseModel, Field, ConfigDict, StrictInt
from typing import Annotated
from fastapi.responses import Response

from src.db.models import BACKEND_NEXTCLOUD, StoredFile
from src.dependencies import get_file_service, get_storage, require_internal_token
from src.repositories.s3_storage import S3Storage, S3StorageError
from src.services.download import stream_stored_file
from src.services.download import content_disposition
from src.services.file_service import FileError, FileService, serialize_file
from src.repositories.nextcloud_storage import NextCloudError, NextCloudConflict


router = APIRouter(
    prefix="/internal/files",
    tags=["internal"],
    dependencies=[Depends(require_internal_token)],
)


class EnsureFolder(BaseModel):
    """Папка мероприятия в облаке.

    Категория здесь не украшение: именно она решает, что файл уедет в
    NextCloud, а не в приватный S3.
    """

    category: str = Field(default="event", max_length=32)
    folder: str = Field(min_length=1, max_length=1024)


class RegisterExisting(BaseModel):

    object_key: str = Field(min_length=1, max_length=512)
    original_filename: str = Field(default="", max_length=255)
    content_type: str = Field(default="", max_length=255)
    size_bytes: int = Field(default=0, ge=0)
    category: str | None = None
    owner_service: str = Field(default="", max_length=32)
    owner_profile_id: int | None = None


class CloudNewsText(BaseModel):
    folder: str = Field(min_length=1,max_length=1024)
    text: str = Field(max_length=8192)


class DeleteEventAssets(BaseModel):
    folder: str = Field(default='',max_length=1024)
    file_ids: list[int] = Field(default_factory=list,max_length=2000)


class CleanupSignedProjects(BaseModel):
    folder: str = Field(min_length=1, max_length=1024)
    scan_file_id: int = Field(gt=0)
    file_ids: list[int] = Field(default_factory=list, max_length=2000)


class CleanupEventNewsAssets(BaseModel):
    model_config = ConfigDict(extra='forbid')
    folder: str = Field(min_length=1, max_length=1024)
    file_ids: list[Annotated[StrictInt, Field(gt=0)]] = Field(default_factory=list, max_length=100)


@router.delete('/event-news-assets')
async def cleanup_event_news(body: CleanupEventNewsAssets, service: FileService = Depends(get_file_service)):
    from src.services.event_news_cleanup import cleanup_event_news_assets
    try:
        result = await cleanup_event_news_assets(service, body.folder, body.file_ids)
        await service.session.commit()
    except FileError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except NextCloudError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return result


@router.post('/event-templates/cleanup-signed')
async def cleanup_signed_projects(body: CleanupSignedProjects, service: FileService = Depends(get_file_service)):
    try:
        count = await service.cleanup_signed_projects(body.folder, body.scan_file_id, body.file_ids)
        await service.session.commit()
    except FileError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {'files_deleted': count}


@router.delete('/event-assets')
async def delete_event_assets(body: DeleteEventAssets, service: FileService = Depends(get_file_service)):
    try:
        count = await service.delete_event_assets(body.folder,body.file_ids)
        await service.session.commit()
    except FileError as exc:
        raise HTTPException(status_code=502,detail=str(exc)) from exc
    return {'status':'deleted','files_deleted':count}


@router.post('/news-text')
async def store_news_text(body: CloudNewsText, service: FileService = Depends(get_file_service)):
    try:
        cloud = service._require_nextcloud()
        path = await cloud.upload(folder=body.folder,filename='Новость.txt',
            content=body.text.encode('utf-8'),content_type='text/plain; charset=utf-8')
        return {'path':path}
    except (FileError, RuntimeError) as exc:
        raise HTTPException(status_code=502,detail=str(exc)) from exc


async def _load(service: FileService, file_id: int) -> StoredFile:
    stored = await service.repo.get_by_id(file_id)
    if stored is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Файл не найден"
        )
    return stored


async def _event_template(service: FileService, file_id: int) -> StoredFile:
    stored = await _load(service, file_id)
    if (stored.backend != BACKEND_NEXTCLOUD or stored.category != "event"
        or stored.owner_service != "events" or not stored.original_filename.lower().endswith(".docx")):
        raise HTTPException(status_code=422, detail="Файл не является облачным проектом мероприятия")
    return stored


@router.get("/event-templates/{file_id}/editor")
async def event_template_editor(file_id: int, folder_url: str = Query(max_length=2048),
    service: FileService = Depends(get_file_service)):
    stored = await _event_template(service, file_id)
    try:
        return {"edit_url": await service._require_nextcloud().editor_link(stored.object_key, folder_url)}
    except (NextCloudError, FileError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail="Не удалось открыть облачный редактор проекта") from exc


@router.get("/event-templates/{file_id}/content")
async def event_template_version(file_id: int, service: FileService = Depends(get_file_service)):
    stored = await _event_template(service, file_id)
    try:
        content, etag = await service._require_nextcloud().read_version(stored.object_key)
    except (NextCloudError, FileError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail="Не удалось прочитать текущую версию проекта") from exc
    return Response(content, media_type=stored.content_type,
        headers={"ETag": etag, "Cache-Control": "private, no-store"})


@router.put("/event-templates/{file_id}/content")
async def replace_event_template(file_id: int, file: UploadFile,
    if_match: str = Header(default="", alias="If-Match"), service: FileService = Depends(get_file_service)):
    if not if_match or if_match == "*":
        raise HTTPException(status_code=428, detail="Укажите точную версию проекта")
    stored = await _event_template(service, file_id)
    # This endpoint only updates an existing event DOCX. Other uploads are unchanged.
    content = await file.read(service.max_upload_bytes + 1)
    if not content or len(content) > service.max_upload_bytes:
        raise HTTPException(status_code=422, detail="Некорректный размер проекта")
    try:
        await service._require_nextcloud().replace_version(stored.object_key, content, stored.content_type, if_match)
    except NextCloudConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (NextCloudError, FileError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail="Не удалось обновить проект в облаке") from exc
    stored.size_bytes = len(content)
    stored.checksum_sha256 = hashlib.sha256(content).hexdigest()
    await service.session.commit()
    return serialize_file(stored)


def _storage_error(exc: S3StorageError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Ошибка хранилища: {exc}"
    )


@router.post("/folders", status_code=status.HTTP_201_CREATED)
async def ensure_folder(
    body: EnsureFolder, service: FileService = Depends(get_file_service)
):
    """Создаёт папку мероприятия в облаке. Повторный вызов безвреден."""
    if service.backend_for(service.normalize_category(body.category)) != BACKEND_NEXTCLOUD:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Папки существуют только у облачных категорий",
        )
    try:
        return await service.ensure_cloud_folder(body.folder)
    except FileError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))


@router.post("", status_code=status.HTTP_201_CREATED)
async def store_file(
    file: UploadFile,
    category: str | None = Form(default=None),
    owner_service: str = Form(default=""),
    owner_profile_id: int | None = Form(default=None),
    prefix: str | None = Form(default=None),
    folder: str | None = Form(default=None),
    service: FileService = Depends(get_file_service),
):
    """Сохраняет содержимое файла.

    Куда именно — решает категория: перечисленные в FILES_NEXTCLOUD_CATEGORIES
    уезжают в NextCloud, остальное в приватный S3. Вызывающий про WebDAV не
    знает и знать не должен.
    """
    try:
        normalized = service.normalize_category(category)
        if service.backend_for(normalized) == BACKEND_NEXTCLOUD:
            if not folder:
                raise FileError("Для облачной категории нужно указать папку")
            stored = await service.upload_to_cloud(
                file,
                folder=folder,
                category=normalized,
                owner_service=owner_service,
                owner_profile_id=owner_profile_id,
            )
        else:
            # Папка облачной категории в S3 становится префиксом ключа: файлы
            # мероприятия лежат рядом и после переезда в облако, и до него.
            if not prefix and folder:
                prefix = f"{normalized}/{folder.strip('/')}"
            stored = await service.upload(
                file,
                category=category,
                owner_service=owner_service,
                owner_profile_id=owner_profile_id,
                prefix=prefix,
            )
    except FileError as exc:
        # 502, а не 400: чаще всего это молчащее чужое облако, а не кривой
        # запрос, и вызывающий должен уметь их различать.
        code = (
            status.HTTP_502_BAD_GATEWAY
            if "cloud.mirea.ru" in str(exc) or "облак" in str(exc).lower()
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(status_code=code, detail=str(exc))
    except S3StorageError as exc:
        raise _storage_error(exc)
    await service.session.commit()
    return serialize_file(stored)


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register_file(
    body: RegisterExisting, service: FileService = Depends(get_file_service)
):
    try:
        stored = await service.register_existing(
            object_key=body.object_key,
            original_filename=body.original_filename,
            content_type=body.content_type,
            size_bytes=body.size_bytes,
            category=body.category,
            owner_service=body.owner_service,
            owner_profile_id=body.owner_profile_id,
        )
    except FileError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    await service.session.commit()
    return serialize_file(stored)


@router.get("/{file_id}")
async def get_file(file_id: int, service: FileService = Depends(get_file_service)):
    return serialize_file(await _load(service, file_id))


@router.get("/{file_id}/content")
async def download_file(
    file_id: int,
    service: FileService = Depends(get_file_service),
    storage: S3Storage = Depends(get_storage),
):
    """Возвращает содержимое файла."""
    stored = await _load(service, file_id)
    if stored.backend == BACKEND_NEXTCLOUD:
        try:
            content=await service._require_nextcloud().download(stored.object_key)
        except RuntimeError as exc:
            raise HTTPException(status_code=502,detail='Не удалось прочитать файл в Nextcloud') from exc
        return Response(content=content,media_type=stored.content_type,headers={
            'Content-Disposition':content_disposition(stored.original_filename,inline=False),
            'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})
    return stream_stored_file(storage, stored)


@router.put("/{file_id}/content")
async def replace_file_content(
    file_id: int,
    file: UploadFile,
    service: FileService = Depends(get_file_service),
):
    stored = await _load(service, file_id)
    try:
        await service.replace_content(stored, file)
    except FileError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except S3StorageError as exc:
        raise _storage_error(exc)
    await service.session.commit()
    return serialize_file(stored)


@router.post("/{file_id}/copy", status_code=status.HTTP_201_CREATED)
async def copy_file(file_id: int, service: FileService = Depends(get_file_service)):
    stored = await _load(service, file_id)
    try:
        copied = await service.copy(stored)
    except FileError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except S3StorageError as exc:
        raise _storage_error(exc)
    await service.session.commit()
    return serialize_file(copied)


@router.delete("/{file_id}")
async def delete_file(file_id: int, service: FileService = Depends(get_file_service)):
    stored = await _load(service, file_id)
    await service.delete(stored)
    await service.session.commit()
    return {"status": "deleted"}
