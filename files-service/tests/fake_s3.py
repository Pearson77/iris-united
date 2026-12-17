from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from src.repositories.s3_storage import S3Storage, S3StorageError


class FakeResponse:
    def __init__(self, content: bytes) -> None:
        self.content = content
        self.status_code = 200

    async def aiter_bytes(self) -> AsyncIterator[bytes]:
        yield self.content

    async def aclose(self) -> None:
        return None


class FakeS3Storage:

    configured = True

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str | None]] = {}
        self.deleted: list[str] = []
        self.copies: list[tuple[str, str]] = []

    make_object_key = staticmethod(S3Storage.make_object_key)
    guess_image_content_type = staticmethod(S3Storage.guess_image_content_type)

    async def close(self) -> None:
        return None

    async def upload_bytes(
        self, *, object_key: str, content: bytes, content_type: str | None = None
    ) -> None:
        self.objects[object_key] = (content, content_type)

    async def upload_stream(
        self,
        *,
        object_key: str,
        stream: AsyncIterator[bytes],
        payload_hash: str,
        content_length: int,
        content_type: str | None = None,
    ) -> None:
        self.objects[object_key] = (
            b"".join([chunk async for chunk in stream]),
            content_type,
        )

    async def download_bytes(self, object_key: str) -> bytes:
        if object_key not in self.objects:
            raise S3StorageError(f"S3 GET {object_key} failed: 404")
        return self.objects[object_key][0]

    @asynccontextmanager
    async def stream_object(self, object_key: str):
        if object_key not in self.objects:
            raise S3StorageError(f"S3 GET {object_key} failed: 404")
        yield FakeResponse(self.objects[object_key][0])

    async def copy_object(self, source_key: str, destination_key: str) -> None:
        if source_key not in self.objects:
            raise S3StorageError(f"S3 COPY {source_key} failed: 404")
        self.objects[destination_key] = self.objects[source_key]
        self.copies.append((source_key, destination_key))

    async def delete_object(self, object_key: str) -> None:
        self.objects.pop(object_key, None)
        self.deleted.append(object_key)
