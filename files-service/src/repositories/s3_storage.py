from __future__ import annotations

import hashlib
import hmac
import logging
import mimetypes
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import PurePath
from urllib.parse import quote, urlparse

import httpx

logger = logging.getLogger(__name__)


EMPTY_PAYLOAD_HASH = hashlib.sha256(b"").hexdigest()


class S3StorageError(RuntimeError):
    pass


class S3Storage:

    def __init__(
        self,
        *,
        endpoint_url: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        region: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.endpoint_url = endpoint_url.rstrip("/")
        self.access_key = access_key
        self.secret_key = secret_key
        self.bucket = bucket
        self.region = region or "us-east-1"
        self._client = client or httpx.AsyncClient(timeout=60)
        self._owns_client = client is None

    @property
    def configured(self) -> bool:
        return all((self.endpoint_url, self.access_key, self.secret_key, self.bucket))

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    @staticmethod
    def make_object_key(
        category: str, filename: str, *, prefix: str | None = None
    ) -> str:
        suffix = PurePath(filename or "").suffix
        folder = (prefix or category or "general").strip("/")
        return f"{folder}/{uuid.uuid4().hex}{suffix}"

    @staticmethod
    def guess_image_content_type(
        filename: str,
        content: bytes | None = None,
        fallback: str | None = None,
    ) -> str | None:
        """Определяет MIME-тип изображения."""
        if fallback and fallback.startswith("image/"):
            return fallback
        guessed, _ = mimetypes.guess_type(filename)
        if guessed and guessed.startswith("image/"):
            return guessed
        return fallback if fallback and fallback.startswith("image/") else None

    async def upload_bytes(
        self, *, object_key: str, content: bytes, content_type: str | None = None
    ) -> None:
        await self._request(
            "PUT",
            object_key,
            content=content,
            payload_hash=hashlib.sha256(content).hexdigest(),
            content_type=content_type,
        )

    async def upload_stream(
        self,
        *,
        object_key: str,
        stream: AsyncIterator[bytes],
        payload_hash: str,
        content_length: int,
        content_type: str | None = None,
    ) -> None:
        await self._request(
            "PUT",
            object_key,
            content=stream,
            payload_hash=payload_hash,
            content_type=content_type,
            content_length=content_length,
        )

    async def download_bytes(self, object_key: str) -> bytes:
        """Скачивает содержимое файла."""
        response = await self._request("GET", object_key)
        return response.content

    @asynccontextmanager
    async def stream_object(self, object_key: str) -> AsyncIterator[httpx.Response]:
        request = self._build_request("GET", object_key)
        response = await self._client.send(request, stream=True)
        try:
            if response.status_code < 200 or response.status_code >= 300:
                await response.aread()
                raise S3StorageError(
                    f"S3 GET {object_key} failed: {response.status_code} {response.text}"
                )
            yield response
        finally:
            await response.aclose()

    async def copy_object(self, source_key: str, destination_key: str) -> None:
        await self._request(
            "PUT",
            destination_key,
            payload_hash=EMPTY_PAYLOAD_HASH,
            extra_headers={
                "x-amz-copy-source": f"/{self.bucket}/{source_key.lstrip('/')}"
            },
        )

    async def delete_object(self, object_key: str) -> None:
        await self._request("DELETE", object_key)

    # -- signing ------------------------------------------------------------------

    def _build_request(
        self,
        method: str,
        object_key: str,
        *,
        content: bytes | AsyncIterator[bytes] | None = None,
        payload_hash: str | None = None,
        content_type: str | None = None,
        content_length: int | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Request:
        if not self.configured:
            raise S3StorageError("S3 is not configured")

        method = method.upper()
        payload_hash = payload_hash or EMPTY_PAYLOAD_HASH
        amz_date, date_stamp = self._timestamp_parts()
        quoted_key = quote(object_key.lstrip("/"), safe="/~")
        canonical_uri = f"/{self.bucket}/{quoted_key}"
        canonical_headers = {
            "host": urlparse(self.endpoint_url).netloc,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if content_type:
            canonical_headers["content-type"] = content_type
        for name, value in (extra_headers or {}).items():
            canonical_headers[name.lower()] = value
        signed_headers = sorted(canonical_headers)

        canonical_headers_text = "".join(
            f"{name}:{canonical_headers[name]}\n" for name in signed_headers
        )
        canonical_request = "\n".join(
            [
                method,
                canonical_uri,
                "",
                canonical_headers_text,
                ";".join(signed_headers),
                payload_hash,
            ]
        )
        credential_scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                credential_scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )
        signing_key = self._signing_key(date_stamp)
        signature = hmac.new(
            signing_key, string_to_sign.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        authorization = (
            "AWS4-HMAC-SHA256 "
            f"Credential={self.access_key}/{credential_scope}, "
            f"SignedHeaders={';'.join(signed_headers)}, "
            f"Signature={signature}"
        )

        headers: dict[str, str] = {
            "Authorization": authorization,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if content_type:
            headers["Content-Type"] = content_type
        if content_length is not None:
            headers["Content-Length"] = str(content_length)
        headers.update(extra_headers or {})

        url = f"{self.endpoint_url}/{self.bucket}/{quoted_key}"
        return self._client.build_request(method, url, content=content, headers=headers)

    async def _request(
        self,
        method: str,
        object_key: str,
        *,
        content: bytes | AsyncIterator[bytes] | None = None,
        payload_hash: str | None = None,
        content_type: str | None = None,
        content_length: int | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        request = self._build_request(
            method,
            object_key,
            content=content,
            payload_hash=payload_hash,
            content_type=content_type,
            content_length=content_length,
            extra_headers=extra_headers,
        )
        response = await self._client.send(request)
        if response.status_code < 200 or response.status_code >= 300:
            raise S3StorageError(
                f"S3 {method.upper()} {object_key} failed: {response.status_code} {response.text}"
            )
        return response

    def _signing_key(self, date_stamp: str) -> bytes:
        def sign(key: bytes, msg: str) -> bytes:
            """Формирует подписанный URL файла."""
            return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

        k_date = sign(f"AWS4{self.secret_key}".encode("utf-8"), date_stamp)
        k_region = sign(k_date, self.region)
        k_service = sign(k_region, "s3")
        return sign(k_service, "aws4_request")

    @staticmethod
    def _timestamp_parts() -> tuple[str, str]:
        now = datetime.now(UTC)
        return now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
