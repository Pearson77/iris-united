from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field

from src.app_logger import get_app_logger
from src.db.models import StoredFile
from src.dependencies import (
    Caller,
    get_file_service,
    get_storage,
    require_authenticated,
)
from src.repositories.s3_storage import S3Storage, S3StorageError
from src.services.download import stream_stored_file
from src.services.file_service import FileError, FileService, serialize_file

router = APIRouter(
    prefix="/files", tags=["files"], dependencies=[Depends(require_authenticated)]
)


class FileRename(BaseModel):
    original_filename: str = Field(min_length=1, max_length=255)


async def _load(service: FileService, file_id: int) -> StoredFile:
    stored = await service.repo.get_by_id(file_id)
    if stored is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Файл не найден"
        )
    return stored


def _authorize(caller: Caller, stored: StoredFile) -> None:
    if caller.can_manage_files or caller.owns(stored.owner_profile_id):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN, detail="Файл вне вашей зоны доступа"
    )


def _bad_request(exc: FileError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("")
async def list_files(
    category: str | None = None,
    owner_profile_id: int | None = None,
    q: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    cursor_created_at: datetime | None = Query(default=None),
    cursor_id: int | None = Query(default=None, ge=1),
    caller: Caller = Depends(require_authenticated),
    service: FileService = Depends(get_file_service),
):
    effective_owner = owner_profile_id if caller.can_manage_files else caller.profile_id
    items = await service.repo.list_filtered(
        category=category,
        owner_profile_id=effective_owner,
        query=q,
        limit=limit,
        offset=offset,
        cursor_created_at=cursor_created_at,
        cursor_id=cursor_id,
    )
    total = None
    if cursor_created_at is None or cursor_id is None:
        total = await service.repo.count_filtered(
            category=category, owner_profile_id=effective_owner, query=q
        )
    last = items[-1] if len(items) == limit else None
    return {
        "items": [serialize_file(item) for item in items],
        "total": total,
        "next_cursor": (
            {"created_at": last.created_at.isoformat(), "id": last.id}
            if last is not None
            else None
        ),
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def upload_file(
    file: UploadFile,
    category: str | None = Form(default=None),
    caller: Caller = Depends(require_authenticated),
    service: FileService = Depends(get_file_service),
):
    try:
        stored = await service.upload(
            file, category=category, owner_profile_id=caller.profile_id
        )
    except FileError as exc:
        raise _bad_request(exc)
    except S3StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Ошибка хранилища: {exc}"
        )
    await service.session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=caller.profile_id,
        actor_name=caller.username,
        action="create",
        entity_type="file",
        entity_id=stored.id,
        summary=f"Загружен файл: {stored.original_filename}",
        details_json={"category": stored.category, "size_bytes": stored.size_bytes},
    )
    return serialize_file(stored)


@router.get("/{file_id}")
async def get_file(
    file_id: int,
    caller: Caller = Depends(require_authenticated),
    service: FileService = Depends(get_file_service),
):
    stored = await _load(service, file_id)
    _authorize(caller, stored)
    return serialize_file(stored)


@router.get("/{file_id}/content")
async def download_file(
    file_id: int,
    download: bool = False,
    caller: Caller = Depends(require_authenticated),
    service: FileService = Depends(get_file_service),
    storage: S3Storage = Depends(get_storage),
):
    """Возвращает содержимое файла."""
    stored = await _load(service, file_id)
    _authorize(caller, stored)
    return stream_stored_file(storage, stored, inline=not download)


@router.put("/{file_id}")
async def rename_file(
    file_id: int,
    body: FileRename,
    caller: Caller = Depends(require_authenticated),
    service: FileService = Depends(get_file_service),
):
    stored = await _load(service, file_id)
    _authorize(caller, stored)
    stored.original_filename = body.original_filename
    await service.session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=caller.profile_id,
        actor_name=caller.username,
        action="update",
        entity_type="file",
        entity_id=stored.id,
        summary=f"Переименован файл: {stored.original_filename}",
        details_json={},
    )
    return serialize_file(stored)


@router.put("/{file_id}/content")
async def replace_file_content(
    file_id: int,
    file: UploadFile,
    caller: Caller = Depends(require_authenticated),
    service: FileService = Depends(get_file_service),
):
    stored = await _load(service, file_id)
    _authorize(caller, stored)
    try:
        await service.replace_content(stored, file)
    except FileError as exc:
        raise _bad_request(exc)
    except S3StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Ошибка хранилища: {exc}"
        )
    await service.session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=caller.profile_id,
        actor_name=caller.username,
        action="update",
        entity_type="file",
        entity_id=stored.id,
        summary=f"Заменено содержимое файла: {stored.original_filename}",
        details_json={"size_bytes": stored.size_bytes},
    )
    return serialize_file(stored)


@router.delete("/{file_id}")
async def delete_file(
    file_id: int,
    caller: Caller = Depends(require_authenticated),
    service: FileService = Depends(get_file_service),
):
    stored = await _load(service, file_id)
    _authorize(caller, stored)
    filename = stored.original_filename
    await service.delete(stored)
    await service.session.commit()
    get_app_logger().action(
        actor_type="admin",
        actor_id=caller.profile_id,
        actor_name=caller.username,
        action="delete",
        entity_type="file",
        entity_id=file_id,
        summary=f"Удалён файл: {filename}",
        details_json={},
    )
    return {"status": "deleted"}
