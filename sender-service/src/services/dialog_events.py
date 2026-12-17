"""Разносит события диалогов между процессами сервиса.

Сообщение может прийти в любой воркер: входящее — через вебхук, исходящее — через
веб-интерфейс, зеркало рассылки — из задачи taskiq. Чтобы открытый SSE-поток увидел
их все, события идут через Redis pub/sub. Если Redis недоступен, остаётся
внутрипроцессная шина: интерфейс не «оживёт» между воркерами, но и не сломается —
на этот случай у фронтенда есть поллинг.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

logger = logging.getLogger(__name__)

CHANNEL = "sender:dialogs"

# Ограничение очереди подписчика: медленный клиент не должен удерживать в памяти
# всю ленту института. Переполнение означает пропуск событий, который клиент
# закрывает обычной перезагрузкой списка.
QUEUE_MAX_SIZE = 100

# Пауза перед повторной подпиской после обрыва: первая почти мгновенная, дальше
# растёт, чтобы недоступный Redis не крутил цикл переподключений вхолостую.
RECONNECT_MIN_DELAY = 1.0
RECONNECT_MAX_DELAY = 30.0

# Сколько ждать установления подписки, прежде чем отдать поток клиенту. Ожидание
# закрывает окно, в котором поток уже открыт, а канал Redis ещё не слушается.
SUBSCRIBE_TIMEOUT = 5.0

# Redis сам проверяет простаивающее соединение pub/sub и переоткрывает его. Без
# проверки соединение, закрытое таймаутом Redis или прокси, выглядит живым:
# читатель просто перестаёт получать события, и страница «замирает».
HEALTH_CHECK_INTERVAL = 30


class DialogEventBus:
    def __init__(self, redis_client: Any | None = None) -> None:
        self._redis = redis_client
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._reader: asyncio.Task[None] | None = None
        # Взводится, пока канал Redis действительно слушается.
        self._connected = asyncio.Event()

    @classmethod
    async def create(cls, redis_url: str) -> "DialogEventBus":
        try:
            from redis.asyncio import from_url as redis_from_url

            client = redis_from_url(
                redis_url,
                encoding="utf-8",
                decode_responses=True,
                health_check_interval=HEALTH_CHECK_INTERVAL,
            )
            await client.ping()
            return cls(client)
        except Exception:
            logger.warning(
                "DialogEventBus: Redis unavailable, events stay inside this process"
            )
            return cls(None)

    @property
    def distributed(self) -> bool:
        """True, если события расходятся между процессами."""
        return self._redis is not None

    async def publish(self, event: dict[str, Any]) -> None:
        if self._redis is not None:
            try:
                await self._redis.publish(CHANNEL, json.dumps(event, default=str))
                return
            except Exception as exc:  # noqa: BLE001 -- шина не должна ронять запись
                logger.warning("dialog event publish failed: %s", exc)
        self._fanout(event)

    def _fanout(self, event: dict[str, Any]) -> None:
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                logger.info("dialog event dropped: subscriber queue is full")

    async def _read_redis(self) -> None:
        """Слушает канал до обрыва соединения."""
        if self._redis is None:
            raise RuntimeError("Redis listener started without a Redis connection")
        pubsub = self._redis.pubsub()
        try:
            await pubsub.subscribe(CHANNEL)
            self._connected.set()
            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                try:
                    self._fanout(json.loads(message["data"]))
                except (ValueError, TypeError):
                    logger.warning("dialog event with a malformed payload skipped")
        finally:
            self._connected.clear()
            with contextlib.suppress(Exception):
                await pubsub.unsubscribe(CHANNEL)
                await pubsub.aclose()

    async def _read_redis_forever(self) -> None:
        """Держит подписку живой, пока читатель нужен.

        Разрыв соединения с Redis раньше гасил живое обновление насовсем: поток
        событий у страницы оставался открытым, но пустым, и увидеть новое
        сообщение можно было только перезагрузкой. Поэтому читатель
        переподключается сам, а не умирает на первой ошибке.
        """
        loop = asyncio.get_running_loop()
        delay = RECONNECT_MIN_DELAY
        while True:
            started = loop.time()
            try:
                await self._read_redis()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 -- разрыв не повод бросать канал
                logger.warning("dialog event reader reconnects after: %s", exc)
            else:
                logger.info("dialog event subscription closed, reconnecting")
            # Пауза растёт на череде быстрых неудач. Разрыв после долгой здоровой
            # подписки к ней не относится -- такой начинает отсчёт заново.
            if loop.time() - started >= RECONNECT_MAX_DELAY:
                delay = RECONNECT_MIN_DELAY
            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX_DELAY)

    def _ensure_reader(self) -> None:
        """Поднимает читателя Redis, если его нет или он уже завершился."""
        if self._reader is None or self._reader.done():
            self._reader = asyncio.create_task(self._read_redis_forever())

    async def _stop_reader(self) -> None:
        if self._reader is None:
            return
        self._reader.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await self._reader
        self._reader = None
        self._connected.clear()

    @contextlib.asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=QUEUE_MAX_SIZE)
        self._subscribers.add(queue)
        try:
            if self._redis is not None:
                self._ensure_reader()
                # Отдаём поток только после того, как канал начал слушаться:
                # иначе события первых секунд ушли бы мимо открытой страницы.
                # Ожидание не обязательное -- не дождались, поток всё равно
                # работает, просто с этим окном.
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(
                        self._connected.wait(), timeout=SUBSCRIBE_TIMEOUT
                    )
            yield queue
        finally:
            self._subscribers.discard(queue)
            if not self._subscribers:
                await self._stop_reader()

    async def close(self) -> None:
        await self._stop_reader()
        if self._redis is not None:
            with contextlib.suppress(Exception):
                await self._redis.aclose()
