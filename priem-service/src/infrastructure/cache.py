from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Any

from config import get_settings

logger = logging.getLogger(__name__)

try:  # pragma: no cover
    from fastapi_cache import FastAPICache
    from fastapi_cache.backends.redis import RedisBackend
    from fastapi_cache.coder import JsonCoder
except Exception:  # pragma: no cover
    FastAPICache = None  # type: ignore[assignment]
    RedisBackend = None  # type: ignore[assignment]
    JsonCoder = None  # type: ignore[assignment]

try:  # pragma: no cover
    from redis import asyncio as aioredis
except Exception:  # pragma: no cover
    aioredis = None  # type: ignore[assignment]


class CacheNamespace(StrEnum):
    SOURCES = "sources"
    STATS = "stats"
    COMPARISON = "comparison"
    HISTORICAL = "historical"
    SITE_UPDATES = "site-updates"
    BOT = "bot"
    SYNC = "sync"
    HEALTH = "health"


class NamespaceCache:
    """Кеш с пространствами имён и резервным хранением в памяти."""

    def __init__(self) -> None:
        """Создаёт пустой кеш без подключения к Redis."""
        self._redis = None

        self._memory_values: dict[str, tuple[Any, float]] = {}
        self._memory_versions: dict[str, int] = {}
        self._memory_rate_limits: dict[str, tuple[int, float]] = {}
        self._load_locks: dict[str, asyncio.Lock] = {}

    async def initialize(self) -> None:
        redis_url = get_settings().redis_url
        if aioredis is not None and redis_url:
            self._redis = aioredis.from_url(redis_url)
            if FastAPICache is not None and RedisBackend is not None:
                FastAPICache.init(RedisBackend(self._redis), prefix="priem-iptip")

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None

    async def get_or_set(
        self,
        namespace: CacheNamespace,
        key_parts: tuple[object, ...],
        loader: Callable[[], Awaitable[Any]],
        *,
        expire: int = 60,
    ) -> Any:
        version = await self._get_namespace_version(namespace)
        key = self._compose_key(namespace, version, key_parts)
        cached = await self._get_value(key)
        if cached is not None:
            return cached
        lock = self._load_locks.setdefault(key, asyncio.Lock())
        async with lock:
            cached = await self._get_value(key)
            if cached is not None:
                return cached
            value = await loader()
            await self._set_value(key, value, expire)
            return value

    async def invalidate(self, *namespaces: CacheNamespace) -> None:
        for namespace in namespaces:
            await self._bump_namespace_version(namespace)
            stale_prefix = f"{namespace}:"
            stale_keys = [
                key for key in self._memory_values if key.startswith(stale_prefix)
            ]
            for key in stale_keys:
                self._memory_values.pop(key, None)
            stale_locks = [
                key for key in self._load_locks if key.startswith(stale_prefix)
            ]
            for key in stale_locks:
                self._load_locks.pop(key, None)

    async def check_rate_limit(
        self, bucket: str, key: str, *, limit: int, window_seconds: int
    ) -> tuple[bool, int]:
        rate_key = f"rate-limit:{bucket}:{key}"
        if self._redis is not None:
            try:
                attempts = await self._redis.incr(rate_key)
                if attempts == 1:
                    await self._redis.expire(rate_key, window_seconds)
                ttl = await self._redis.ttl(rate_key)
                return attempts <= limit, max(int(ttl), 0)
            except Exception as exc:
                await self._disable_redis(exc)

        now = time.monotonic()
        current = self._memory_rate_limits.get(rate_key)
        if current is None or current[1] <= now:
            self._memory_rate_limits[rate_key] = (1, now + window_seconds)
            return True, window_seconds
        attempts, expires_at = current
        attempts += 1
        self._memory_rate_limits[rate_key] = (attempts, expires_at)
        return attempts <= limit, max(int(expires_at - now), 0)

    async def reset_rate_limit(self, bucket: str, key: str) -> None:
        rate_key = f"rate-limit:{bucket}:{key}"
        if self._redis is not None:
            try:
                await self._redis.delete(rate_key)
                return
            except Exception as exc:
                await self._disable_redis(exc)
        self._memory_rate_limits.pop(rate_key, None)

    def _compose_key(
        self, namespace: CacheNamespace, version: int, key_parts: tuple[object, ...]
    ) -> str:
        normalized = ":".join(
            json.dumps(part, sort_keys=True, default=str) for part in key_parts
        )
        return f"{namespace}:v{version}:{normalized}"

    async def _get_namespace_version(self, namespace: CacheNamespace) -> int:
        version_key = f"cache-ns:{namespace}"
        if self._redis is not None:
            try:
                value = await self._redis.get(version_key)
                return int(value or 0)
            except Exception as exc:
                await self._disable_redis(exc)
        return self._memory_versions.get(version_key, 0)

    async def _bump_namespace_version(self, namespace: CacheNamespace) -> None:
        version_key = f"cache-ns:{namespace}"
        if self._redis is not None:
            try:
                await self._redis.incr(version_key)
                return
            except Exception as exc:
                await self._disable_redis(exc)
        self._memory_versions[version_key] = (
            self._memory_versions.get(version_key, 0) + 1
        )

    async def _get_value(self, key: str) -> Any | None:
        if self._redis is not None and FastAPICache is not None:
            try:
                backend = FastAPICache.get_backend()
            except AssertionError:
                backend = None
            if backend is not None:
                try:
                    payload = await backend.get(key)
                    if payload is not None:
                        if JsonCoder is not None:
                            return JsonCoder.decode(payload)
                        return json.loads(payload)
                except Exception as exc:
                    await self._disable_redis(exc)
        entry = self._memory_values.get(key)
        if entry is None:
            return None
        value, deadline = entry
        if deadline <= time.monotonic():
            self._memory_values.pop(key, None)
            return None
        return value

    async def _set_value(self, key: str, value: Any, expire: int) -> None:
        if self._redis is not None and FastAPICache is not None:
            try:
                backend = FastAPICache.get_backend()
            except AssertionError:
                backend = None
            if backend is not None:
                try:
                    encoded = (
                        JsonCoder.encode(value)
                        if JsonCoder is not None
                        else json.dumps(value, default=str).encode("utf-8")
                    )
                    await backend.set(key, encoded, expire)
                    return
                except Exception as exc:
                    await self._disable_redis(exc)
        self._memory_values[key] = (value, time.monotonic() + expire)

    async def _disable_redis(self, exc: Exception) -> None:
        logger.warning(
            "Redis cache unavailable, falling back to in-memory cache: %s", exc
        )
        redis = self._redis
        self._redis = None
        if redis is not None:
            with contextlib.suppress(Exception):
                await redis.aclose()
