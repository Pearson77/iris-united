"""Шина событий переписки.

Проверяется живучесть читателя Redis: страница держит SSE-поток часами, а
соединение pub/sub может оборваться (рестарт Redis, таймаут прокси). Если после
обрыва читатель не вернётся, поток останется открытым, но пустым — обновления
будут видны только после перезагрузки страницы.
"""

import asyncio

import pytest

from src.services import dialog_events
from src.services.dialog_events import CHANNEL, DialogEventBus


class FakePubSub:
    def __init__(self, broker: "FakeRedis", *, drop: bool = False) -> None:
        self._broker = broker
        self._drop = drop
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self.closed = False

    async def subscribe(self, channel: str) -> None:
        assert channel == CHANNEL
        self._broker.register(self.queue)

    async def listen(self):
        yield {"type": "subscribe", "data": 1}
        if self._drop:
            raise ConnectionError("pubsub connection reset by peer")
        while True:
            yield {"type": "message", "data": await self.queue.get()}

    async def unsubscribe(self, channel: str) -> None:
        self._broker.unregister(self.queue)

    async def aclose(self) -> None:
        self.closed = True


class FakeRedis:
    """Pub/sub в памяти: первая подписка может «оборваться»."""

    def __init__(self, *, drop_first: bool = False) -> None:
        self.subscribers: list[asyncio.Queue[str]] = []
        self.pubsubs: list[FakePubSub] = []
        self._drop_next = drop_first

    def pubsub(self) -> FakePubSub:
        pubsub = FakePubSub(self, drop=self._drop_next)
        self._drop_next = False
        self.pubsubs.append(pubsub)
        return pubsub

    def register(self, queue: asyncio.Queue[str]) -> None:
        self.subscribers.append(queue)

    def unregister(self, queue: asyncio.Queue[str]) -> None:
        if queue in self.subscribers:
            self.subscribers.remove(queue)

    async def publish(self, channel: str, payload: str) -> None:
        assert channel == CHANNEL
        for queue in list(self.subscribers):
            queue.put_nowait(payload)

    async def aclose(self) -> None:
        return None


async def _wait_for(condition, timeout: float = 2.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("условие не выполнилось за отведённое время")
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_event_reaches_a_subscriber():
    bus = DialogEventBus(FakeRedis())

    async with bus.subscribe() as queue:
        await bus.publish({"type": "dialog.message", "dialog_id": 7})
        event = await asyncio.wait_for(queue.get(), timeout=2)

    assert event["dialog_id"] == 7
    await bus.close()


@pytest.mark.asyncio
async def test_reader_reconnects_after_a_dropped_connection(monkeypatch):
    monkeypatch.setattr(dialog_events, "RECONNECT_MIN_DELAY", 0.01)
    redis = FakeRedis(drop_first=True)
    bus = DialogEventBus(redis)

    async with bus.subscribe() as queue:
        # Первое соединение обрывается сразу после подписки: событие увидит уже
        # переподключившийся читатель.
        await _wait_for(lambda: len(redis.pubsubs) > 1)
        await _wait_for(lambda: bool(redis.subscribers))
        await bus.publish({"type": "dialog.message", "dialog_id": 8})
        event = await asyncio.wait_for(queue.get(), timeout=2)

    assert event["dialog_id"] == 8
    assert redis.pubsubs[0].closed
    await bus.close()


@pytest.mark.asyncio
async def test_reader_starts_again_for_the_next_subscriber(monkeypatch):
    monkeypatch.setattr(dialog_events, "RECONNECT_MIN_DELAY", 0.01)
    redis = FakeRedis()
    bus = DialogEventBus(redis)

    # Уход последнего подписчика гасит читателя: между переподключениями
    # EventSource таких окон много, и следующий поток должен подниматься сам.
    async with bus.subscribe():
        pass
    assert not redis.subscribers

    async with bus.subscribe() as queue:
        await bus.publish({"type": "dialog.message", "dialog_id": 9})
        event = await asyncio.wait_for(queue.get(), timeout=2)

    assert event["dialog_id"] == 9
    await bus.close()


@pytest.mark.asyncio
async def test_without_redis_events_stay_in_process():
    bus = DialogEventBus(None)

    async with bus.subscribe() as queue:
        await bus.publish({"type": "dialog.message", "dialog_id": 10})
        event = await asyncio.wait_for(queue.get(), timeout=2)

    assert event["dialog_id"] == 10
    await bus.close()
