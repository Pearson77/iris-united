import pytest
from src.store import CachedResponse, GatewayStore


@pytest.mark.asyncio
async def test_memory_rate_limit_and_namespace_invalidation() -> None:
    store = GatewayStore("redis://unused")

    first = await store.check_rate_limit("test", limit=2, window_seconds=60)
    second = await store.check_rate_limit("test", limit=2, window_seconds=60)
    third = await store.check_rate_limit("test", limit=2, window_seconds=60)

    assert first.allowed and second.allowed
    assert not third.allowed
    assert await store.namespace_version("priem") == 0
    await store.invalidate("priem")
    assert await store.namespace_version("priem") == 1


@pytest.mark.asyncio
async def test_cached_response_roundtrip() -> None:
    store = GatewayStore("redis://unused")
    expected = CachedResponse(200, {"content-type": "application/json"}, b'{"ok":true}')

    await store.set("key", expected.serialize(), ttl_seconds=30)
    actual = await store.get("key")

    assert actual is not None
    assert CachedResponse.deserialize(actual) == expected
