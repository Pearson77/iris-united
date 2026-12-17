
from __future__ import annotations

import pytest

from src.services.channels import CHANNEL_MAX, CHANNEL_TELEGRAM
from src.services.login_state import LoginStateStore


class BrokenRedis:

    def __init__(self) -> None:
        self.calls = 0

    async def set(self, *args, **kwargs):
        self.calls += 1
        raise ConnectionError("redis gone")

    async def get(self, *args, **kwargs):
        self.calls += 1
        raise ConnectionError("redis gone")

    async def delete(self, *args, **kwargs):
        self.calls += 1
        raise ConnectionError("redis gone")

    async def ttl(self, *args, **kwargs):
        self.calls += 1
        raise ConnectionError("redis gone")


@pytest.mark.asyncio
async def test_awaiting_roundtrip_and_clear():
    state = LoginStateStore(None)
    assert not await state.is_awaiting(5)
    await state.set_awaiting(5)
    assert await state.is_awaiting(5)
    await state.clear(5)
    assert not await state.is_awaiting(5)


@pytest.mark.asyncio
async def test_expired_awaiting_flag_reads_as_absent():
    state = LoginStateStore(None, ttl_seconds=0)
    await state.set_awaiting(5)
    assert not await state.is_awaiting(5)


@pytest.mark.asyncio
async def test_pending_set_replaces_rather_than_accumulates():
    state = LoginStateStore(None)
    await state.set_pending(5, [1, 2])
    await state.set_pending(5, [3])
    assert await state.is_pending(5, 3)

    assert not await state.is_pending(5, 1)


@pytest.mark.asyncio
async def test_empty_pending_set_clears_the_offer():
    state = LoginStateStore(None)
    await state.set_pending(5, [1])
    await state.set_pending(5, [])
    assert not await state.is_pending(5, 1)


@pytest.mark.asyncio
async def test_clearing_the_conversation_also_retracts_the_offer():
    state = LoginStateStore(None)
    await state.set_awaiting(5)
    await state.set_pending(5, [1])
    await state.clear(5)
    assert not await state.is_pending(5, 1)


@pytest.mark.asyncio
async def test_state_is_namespaced_per_channel():
    state = LoginStateStore(None)
    await state.set_awaiting(5, CHANNEL_MAX)
    await state.set_pending(5, [1], CHANNEL_MAX)
    assert not await state.is_awaiting(5, CHANNEL_TELEGRAM)
    assert not await state.is_pending(5, 1, CHANNEL_TELEGRAM)


@pytest.mark.asyncio
async def test_attempts_accumulate_until_the_limit():
    state = LoginStateStore(None, attempt_limit=3)
    assert [await state.register_attempt(5) for _ in range(3)] == [1, 2, 3]
    assert await state.is_rate_limited(5)
    await state.reset_attempts(5)
    assert not await state.is_rate_limited(5)


@pytest.mark.asyncio
async def test_attempts_are_counted_per_user_and_channel():
    state = LoginStateStore(None, attempt_limit=1)
    await state.register_attempt(5, CHANNEL_MAX)
    assert await state.is_rate_limited(5, CHANNEL_MAX)
    assert not await state.is_rate_limited(5, CHANNEL_TELEGRAM)
    assert not await state.is_rate_limited(6, CHANNEL_MAX)


@pytest.mark.asyncio
async def test_a_redis_outage_degrades_to_the_in_process_store():
    redis = BrokenRedis()
    state = LoginStateStore(redis)

    await state.set_awaiting(5)
    assert await state.is_awaiting(5)
    await state.set_pending(5, [7])
    assert await state.is_pending(5, 7)
    assert await state.register_attempt(5) == 1
    assert await state.register_attempt(5) == 2
    await state.clear(5)
    assert not await state.is_awaiting(5)
    assert not await state.is_pending(5, 7)
    assert redis.calls > 0
