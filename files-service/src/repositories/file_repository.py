from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import StoredFile


class FileRepository:

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, file_id: int) -> StoredFile | None:
        return await self.session.get(StoredFile, file_id)

    async def get_by_object_key(self, object_key: str) -> StoredFile | None:
        result = await self.session.execute(
            select(StoredFile).where(StoredFile.object_key == object_key)
        )
        return result.scalar_one_or_none()

    async def create(
        self,
        *,
        object_key: str,
        original_filename: str,
        content_type: str,
        size_bytes: int,
        checksum_sha256: str,
        category: str,
        owner_service: str,
        owner_profile_id: int | None,
        backend: str = "s3",
        external_url: str = "",
    ) -> StoredFile:
        stored = StoredFile(
            object_key=object_key,
            original_filename=original_filename,
            content_type=content_type,
            size_bytes=size_bytes,
            checksum_sha256=checksum_sha256,
            category=category,
            owner_service=owner_service,
            owner_profile_id=owner_profile_id,
            backend=backend,
            external_url=external_url,
        )
        self.session.add(stored)
        await self.session.flush()
        return stored

    def _filtered(
        self, *, category: str | None, owner_profile_id: int | None, query: str | None
    ):
        statement = select(StoredFile)
        if category:
            statement = statement.where(StoredFile.category == category)
        if owner_profile_id is not None:
            statement = statement.where(StoredFile.owner_profile_id == owner_profile_id)
        if query:
            statement = statement.where(
                StoredFile.original_filename.ilike(f"%{query}%")
            )
        return statement

    async def list_filtered(
        self,
        *,
        category: str | None = None,
        owner_profile_id: int | None = None,
        query: str | None = None,
        limit: int = 50,
        offset: int = 0,
        cursor_created_at: datetime | None = None,
        cursor_id: int | None = None,
    ) -> list[StoredFile]:
        statement = self._filtered(
            category=category, owner_profile_id=owner_profile_id, query=query
        )
        if cursor_created_at is not None and cursor_id is not None:
            statement = statement.where(
                or_(
                    StoredFile.created_at < cursor_created_at,
                    and_(
                        StoredFile.created_at == cursor_created_at,
                        StoredFile.id < cursor_id,
                    ),
                )
            )
            offset = 0
        statement = (
            statement.order_by(StoredFile.created_at.desc(), StoredFile.id.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(statement)
        return list(result.scalars().all())

    async def count_filtered(
        self,
        *,
        category: str | None = None,
        owner_profile_id: int | None = None,
        query: str | None = None,
    ) -> int:
        statement = self._filtered(
            category=category, owner_profile_id=owner_profile_id, query=query
        )
        result = await self.session.execute(
            statement.with_only_columns(func.count(StoredFile.id)).order_by(None)
        )
        return int(result.scalar_one())

    async def delete(self, stored: StoredFile) -> None:
        await self.session.delete(stored)
        await self.session.flush()
