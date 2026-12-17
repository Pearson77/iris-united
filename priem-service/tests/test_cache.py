from __future__ import annotations

import asyncio
import sys
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from infrastructure.cache import CacheNamespace, NamespaceCache


class FailingRedis:
    async def get(self, key: str):
        raise ConnectionError("redis unavailable")

    async def incr(self, key: str):
        raise ConnectionError("redis unavailable")

    async def aclose(self) -> None:
        pass


class NamespaceCacheTest(unittest.TestCase):
    def test_get_or_set_falls_back_to_memory_when_redis_fails(self) -> None:
        async def run() -> None:
            cache = NamespaceCache()
            cache._redis = FailingRedis()
            calls = 0

            async def loader() -> dict[str, str]:
                nonlocal calls
                calls += 1
                return {"status": "ok"}

            first = await cache.get_or_set(CacheNamespace.HEALTH, ("health",), loader)
            second = await cache.get_or_set(CacheNamespace.HEALTH, ("health",), loader)

            self.assertEqual({"status": "ok"}, first)
            self.assertEqual({"status": "ok"}, second)
            self.assertEqual(1, calls)
            self.assertIsNone(cache._redis)

        asyncio.run(run())

    def test_memory_fallback_honours_expire(self) -> None:
        async def run() -> None:
            cache = NamespaceCache()
            cache._redis = FailingRedis()
            calls = 0

            async def loader() -> dict[str, int]:
                nonlocal calls
                calls += 1
                return {"calls": calls}

            first = await cache.get_or_set(
                CacheNamespace.STATS, ("latest",), loader, expire=60
            )
            self.assertEqual({"calls": 1}, first)

            for key, (value, _deadline) in cache._memory_values.items():
                cache._memory_values[key] = (value, 0.0)

            second = await cache.get_or_set(
                CacheNamespace.STATS, ("latest",), loader, expire=60
            )
            self.assertEqual({"calls": 2}, second)

        asyncio.run(run())

    def test_concurrent_requests_share_one_loader_call(self) -> None:
        async def run() -> None:
            cache = NamespaceCache()
            calls = 0

            async def loader() -> dict[str, int]:
                nonlocal calls
                calls += 1
                await asyncio.sleep(0)
                return {"calls": calls}

            results = await asyncio.gather(
                *(
                    cache.get_or_set(CacheNamespace.STATS, ("same",), loader)
                    for _ in range(10)
                )
            )

            self.assertEqual([{"calls": 1}] * 10, results)
            self.assertEqual(1, calls)

        asyncio.run(run())

    def test_rate_limit_falls_back_to_memory_when_redis_fails(self) -> None:
        async def run() -> None:
            cache = NamespaceCache()
            cache._redis = FailingRedis()

            allowed, _ = await cache.check_rate_limit(
                "bucket", "key", limit=1, window_seconds=60
            )
            blocked, _ = await cache.check_rate_limit(
                "bucket", "key", limit=1, window_seconds=60
            )

            self.assertTrue(allowed)
            self.assertFalse(blocked)
            self.assertIsNone(cache._redis)

        asyncio.run(run())
