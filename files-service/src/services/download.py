from __future__ import annotations

from collections.abc import AsyncIterator
from urllib.parse import quote

from fastapi.responses import StreamingResponse

from src.db.models import StoredFile
from src.repositories.s3_storage import S3Storage

SAFE_INLINE_CONTENT_TYPES = {
    "image/gif",
    "image/jpeg",
    "image/png",
    "image/webp",
}


def content_disposition(filename: str, *, inline: bool) -> str:
    kind = "inline" if inline else "attachment"
    clean = "".join(
        char for char in (filename or "file") if char >= " " and char != "\x7f"
    ).replace('"', "")
    clean = clean.replace("/", "_").replace("\\", "_") or "file"
    safe = clean.encode("ascii", "ignore").decode("ascii") or "file"
    return f"{kind}; filename=\"{safe}\"; filename*=UTF-8''{quote(clean, safe='')}"


async def _iter_object(storage: S3Storage, object_key: str) -> AsyncIterator[bytes]:
    async with storage.stream_object(object_key) as response:
        async for chunk in response.aiter_bytes():
            yield chunk


def stream_stored_file(
    storage: S3Storage, stored: StoredFile, *, inline: bool = True
) -> StreamingResponse:
    content_type = (stored.content_type or "application/octet-stream").lower()
    safe_inline = inline and content_type in SAFE_INLINE_CONTENT_TYPES
    headers = {
        "Content-Disposition": content_disposition(
            stored.original_filename, inline=safe_inline
        ),
        "Cache-Control": "private, no-store",
        "Cross-Origin-Resource-Policy": "same-origin",
        "X-Content-Type-Options": "nosniff",
    }
    if stored.size_bytes:
        headers["Content-Length"] = str(stored.size_bytes)
    if stored.checksum_sha256:
        headers["ETag"] = f'"{stored.checksum_sha256}"'
    return StreamingResponse(
        _iter_object(storage, stored.object_key),
        media_type=content_type,
        headers=headers,
    )
