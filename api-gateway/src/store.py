from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from dataclasses import dataclass

from redis import asyncio as aioredis

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int


@dataclass(frozen=True, slots=True)
class CachedResponse:
    status_code: int
    headers: dict[str, str]
    body: bytes

    def serialize(self) -> bytes:
        return json.dumps(
            {
                "status_code": self.status_code,
                "headers": self.headers,
                "body": base64.b64encode(self.body).decode("ascii"),
            },
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def deserialize(cls, value: bytes) -> CachedResponse:
        payload = json.loads(value)
        return cls(
            status_code=int(payload["status_code"]),
            headers={str(k): str(v) for k, v in payload["headers"].items()},
            body=base64.b64decode(payload["body"]),
        )


_RATE_LIMIT_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('TTL', KEYS[1])
return {current, ttl}
"""


class GatewayStore:
    """Shared Redis state with a bounded in-process development fallback."""

    def __init__(self, redis_url: str, *, redis_required: bool = False) -> None:
        self.redis_url = redis_url
        self.redis_required = redis_required
        self._redis: aioredis.Redis | None = None
        self._memory: dict[str, tuple[bytes, float | None]] = {}
        self._versions: dict[str, int] = {}
        self._rate_limits: dict[str, tuple[int, float]] = {}
        self._lock = asyncio.Lock()

    @property
    def backend_name(self) -> str:
        return "redis" if self._redis is not None else "memory"

    async def initialize(self) -> None:
        redis: aioredis.Redis | None = None
        try:
            redis = aioredis.from_url(self.redis_url, decode_responses=False)
            await redis.ping()
            self._redis = redis
            logger.info("gateway state backend initialized: redis")
        except Exception as exc:
            if redis is not None:
                try:
                    await redis.aclose()
                except Exception as close_exc:  # noqa: BLE001
                    logger.debug("failed to close Redis after ping error: %s", close_exc)
            if self.redis_required:
                raise RuntimeError("Redis is required but unavailable") from exc
            logger.warning("Redis unavailable; using in-process fallback: %s", exc)

    async def close(self) -> None:
        redis = self._redis
        self._redis = None
        if redis is not None:
            await redis.aclose()

    async def check_rate_limit(
        self, key: str, *, limit: int, window_seconds: int
    ) -> RateLimitResult:
        redis_key = f"api-gateway:rate:{key}"
        if self._redis is not None:
            try:
                count, ttl = await self._redis.eval(
                    _RATE_LIMIT_SCRIPT, 1, redis_key, window_seconds
                )
                count = int(count)
                ttl = max(1, int(ttl))
                return RateLimitResult(
                    allowed=count <= limit,
                    limit=limit,
                    remaining=max(0, limit - count),
                    retry_after=ttl,
                )
            except Exception as exc:  # noqa: BLE001
                await self._disable_redis(exc)

        now = time.monotonic()
        async with self._lock:
            count, expires_at = self._rate_limits.get(
                redis_key, (0, now + window_seconds)
            )
            if expires_at <= now:
                count, expires_at = 0, now + window_seconds
            count += 1
            self._rate_limits[redis_key] = (count, expires_at)
            self._prune_memory(now)
        return RateLimitResult(
            allowed=count <= limit,
            limit=limit,
            remaining=max(0, limit - count),
            retry_after=max(1, int(expires_at - now)),
        )

    async def get(self, key: str) -> bytes | None:
        redis_key = f"api-gateway:cache:{key}"
        if self._redis is not None:
            try:
                value = await self._redis.get(redis_key)
                return bytes(value) if value is not None else None
            except Exception as exc:  # noqa: BLE001
                await self._disable_redis(exc)

        now = time.monotonic()
        async with self._lock:
            item = self._memory.get(redis_key)
            if item is None:
                return None
            value, expires_at = item
            if expires_at is not None and expires_at <= now:
                self._memory.pop(redis_key, None)
                return None
            return value

    async def set(self, key: str, value: bytes, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        redis_key = f"api-gateway:cache:{key}"
        if self._redis is not None:
            try:
                await self._redis.set(redis_key, value, ex=ttl_seconds)
                return
            except Exception as exc:  # noqa: BLE001
                await self._disable_redis(exc)

        async with self._lock:
            self._memory[redis_key] = (value, time.monotonic() + ttl_seconds)

    async def namespace_version(self, namespace: str) -> int:
        key = f"api-gateway:version:{namespace}"
        if self._redis is not None:
            try:
                value = await self._redis.get(key)
                return int(value or 0)
            except Exception as exc:  # noqa: BLE001
                await self._disable_redis(exc)
        return self._versions.get(namespace, 0)

    async def invalidate(self, namespace: str) -> None:
        key = f"api-gateway:version:{namespace}"
        if self._redis is not None:
            try:
                await self._redis.incr(key)
                return
            except Exception as exc:  # noqa: BLE001
                await self._disable_redis(exc)
        async with self._lock:
            self._versions[namespace] = self._versions.get(namespace, 0) + 1

    async def _disable_redis(self, exc: Exception) -> None:
        logger.warning("Redis failed; switching gateway state to memory: %s", exc)
        redis = self._redis
        self._redis = None
        if redis is not None:
            try:
                await redis.aclose()
            except Exception as close_exc:  # noqa: BLE001
                logger.debug("failed to close unavailable Redis client: %s", close_exc)

    def _prune_memory(self, now: float) -> None:
        if len(self._rate_limits) < 10_000:
            return
        self._rate_limits = {
            key: value for key, value in self._rate_limits.items() if value[1] > now
        }
        self._memory = {
            key: value
            for key, value in self._memory.items()
            if value[1] is None or value[1] > now
        }
