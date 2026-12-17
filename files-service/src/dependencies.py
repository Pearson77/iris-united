from __future__ import annotations

import secrets
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings, get_settings
from src.core.database import Database
from src.repositories.nextcloud_storage import NextCloudStorage
from src.repositories.s3_storage import S3Storage
from src.services.file_service import FileService

# Глобальное право открывает все файлы, а владелец сохраняет доступ к своим загрузкам.
PERM_FILES_MANAGE = "files.manage.global"
PERM_SYSTEM_ADMIN = "system.admin"


def get_database(request: Request) -> Database:
    return request.app.state.database


async def get_db_session(
    database: Database = Depends(get_database),
) -> AsyncGenerator[AsyncSession, None]:
    async with database.session() as session:
        yield session


def get_storage(request: Request) -> S3Storage:
    return request.app.state.s3_storage


def get_nextcloud(request: Request) -> NextCloudStorage | None:
    return getattr(request.app.state, "nextcloud_storage", None)


def get_file_service(
    session: AsyncSession = Depends(get_db_session),
    storage: S3Storage = Depends(get_storage),
    nextcloud: NextCloudStorage | None = Depends(get_nextcloud),
    settings: Settings = Depends(get_settings),
) -> FileService:
    return FileService(
        session,
        storage,
        max_upload_bytes=settings.max_upload_bytes,
        nextcloud=nextcloud,
        cloud_categories=settings.cloud_categories,
    )


@dataclass(slots=True)
class Caller:

    profile_id: int | None = None
    username: str = ""
    permissions: set[str] = field(default_factory=set)

    @property
    def can_manage_files(self) -> bool:
        return bool(self.permissions & {PERM_FILES_MANAGE, PERM_SYSTEM_ADMIN})

    def owns(self, owner_profile_id: int | None) -> bool:
        """Проверяет принадлежность файла пользователю."""
        return self.profile_id is not None and owner_profile_id == self.profile_id


def get_caller(request: Request) -> Caller:
    raw_id = request.headers.get("x-user-id", "")
    try:
        profile_id = int(raw_id) if raw_id else None
    except ValueError:
        profile_id = None
    raw_permissions = request.headers.get("x-user-permissions", "")
    return Caller(
        profile_id=profile_id,
        username=request.headers.get("x-user-name", ""),
        permissions={p.strip() for p in raw_permissions.split(",") if p.strip()},
    )


async def require_authenticated(caller: Caller = Depends(get_caller)) -> Caller:
    if caller.profile_id is None and not caller.permissions:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Вы не авторизованы"
        )
    return caller


def require_internal_token(
    request: Request, settings: Settings = Depends(get_settings)
) -> None:
    if not settings.internal_service_token.strip():
        if settings.app_env.strip().lower() in {"prod", "production"}:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Служебная аутентификация не настроена",
            )
        return
    if not secrets.compare_digest(
        request.headers.get("x-internal-token", ""), settings.internal_service_token
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Неверный служебный токен"
        )
