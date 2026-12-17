"""Неблокирующая публикация аудита и хуков ботов в RabbitMQ."""

from __future__ import annotations

from contextlib import suppress
from datetime import datetime, timezone
import json
import logging
import os
from queue import Empty, Full, Queue
from threading import Event, Thread
import time
from typing import Any

SERVICE_NAME = "proactive"
INSTANCE_NAME = "proactive-students"

EXCHANGE = os.getenv("RABBITMQ_EXCHANGE", "iris.events")
ROUTING_KEY_ACTIONS = os.getenv("RABBITMQ_ROUTING_KEY_ACTIONS", "audit.actions")
ROUTING_KEY_HOOKS = os.getenv("RABBITMQ_ROUTING_KEY_HOOKS", "bot.hooks")

logger = logging.getLogger(__name__)
INTERNAL_LOGGER = "app_logger.internal"

HEARTBEAT_SECONDS = 30
KEEPALIVE_INTERVAL_SECONDS = 5.0
PUBLISH_ATTEMPTS = 3


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RabbitPublisher:
    """Публикует persistent-сообщения из ограниченной фоновой очереди."""

    def __init__(
        self,
        url: str,
        *,
        exchange: str = EXCHANGE,
        max_queue_size: int = 10_000,
    ) -> None:
        import pika

        self._pika = pika
        self._url = url
        self._exchange = exchange
        self._messages: Queue[tuple[str, bytes]] = Queue(maxsize=max_queue_size)
        self._connection = None
        self._channel = None
        self._last_keepalive = 0.0
        self._stopping = Event()
        self._thread = Thread(
            target=self._run,
            name=f"{SERVICE_NAME}-rabbit-publisher",
            daemon=True,
        )
        self._thread.start()

    def publish(self, routing_key: str, payload: dict[str, Any]) -> bool:
        body = json.dumps(payload, default=str, ensure_ascii=False).encode("utf-8")
        try:
            self._messages.put_nowait((routing_key, body))
            return True
        except Full:
            logging.getLogger(INTERNAL_LOGGER).warning(
                "RabbitMQ publisher queue is full; event %s was dropped", routing_key
            )
            return False

    def _connect(self) -> None:
        parameters = self._pika.URLParameters(self._url)
        parameters.heartbeat = HEARTBEAT_SECONDS
        parameters.blocked_connection_timeout = 5
        parameters.socket_timeout = 5
        connection = self._pika.BlockingConnection(parameters)
        channel = connection.channel()
        channel.exchange_declare(
            exchange=self._exchange,
            exchange_type="topic",
            durable=True,
        )
        channel.confirm_delivery()
        self._connection = connection
        self._channel = channel
        self._last_keepalive = time.monotonic()

    def _disconnect(self) -> None:
        connection = self._connection
        self._connection = None
        self._channel = None
        if connection is not None:
            with suppress(Exception):
                if connection.is_open:
                    connection.close()

    def _is_live(self) -> bool:
        return (
            self._connection is not None
            and self._connection.is_open
            and self._channel is not None
            and self._channel.is_open
        )

    def _keep_alive(self) -> None:
        """Прокачивает heartbeat простаивающего соединения.

        Без этого брокер рвёт связь после двух пропущенных heartbeat, и первая
        же публикация после паузы падает с ConnectionResetError.
        """
        if not self._is_live():
            return
        now = time.monotonic()
        if now - self._last_keepalive < KEEPALIVE_INTERVAL_SECONDS:
            return
        self._last_keepalive = now
        try:
            self._connection.process_data_events(time_limit=0)
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(INTERNAL_LOGGER).warning(
                "RabbitMQ idle connection lost, will reconnect on next event: %s", exc
            )
            self._disconnect()

    def _deliver(self, routing_key: str, body: bytes) -> None:
        for attempt in range(PUBLISH_ATTEMPTS):
            try:
                if not self._is_live():
                    self._connect()
                # BlockingChannel.basic_publish возвращает None: доставка
                # подтверждена, если confirm_delivery не бросил исключение.
                self._channel.basic_publish(
                    exchange=self._exchange,
                    routing_key=routing_key,
                    body=body,
                    mandatory=False,
                    properties=self._pika.BasicProperties(
                        content_type="application/json",
                        delivery_mode=self._pika.DeliveryMode.Persistent,
                        type=routing_key,
                    ),
                )
                self._last_keepalive = time.monotonic()
                return
            except Exception as exc:  # noqa: BLE001
                logging.getLogger(INTERNAL_LOGGER).warning(
                    "RabbitMQ publish failed for %s (attempt %d): %s",
                    routing_key,
                    attempt + 1,
                    exc,
                )
                self._disconnect()
                if attempt + 1 < PUBLISH_ATTEMPTS:
                    time.sleep(0.25 * (attempt + 1))

        logging.getLogger(INTERNAL_LOGGER).error(
            "RabbitMQ event %s was not delivered after retries", routing_key
        )

    def _run(self) -> None:
        while not self._stopping.is_set() or not self._messages.empty():
            try:
                routing_key, body = self._messages.get(timeout=0.25)
            except Empty:
                self._keep_alive()
                continue

            try:
                self._deliver(routing_key, body)
            finally:
                self._messages.task_done()

        self._disconnect()

    def close(self, timeout: float = 5.0) -> None:
        self._stopping.set()
        self._thread.join(timeout=timeout)


def _make_publisher(url: str) -> RabbitPublisher:
    return RabbitPublisher(url)


class AppLogger:
    """Публикует только бизнес-аудит и события ботов."""

    def __init__(
        self,
        service: str,
        rabbitmq_url: str,
        *,
        publisher: Any = None,
    ) -> None:
        self._service = service
        self._rabbitmq_url = rabbitmq_url or ""
        if publisher is not None:
            self._publisher = publisher
        elif self._rabbitmq_url:
            try:
                self._publisher = _make_publisher(self._rabbitmq_url)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "AppLogger: RabbitMQ publisher init failed; audit is disabled: %s",
                    exc,
                )
                self._publisher = None
        else:
            self._publisher = None

    @property
    def enabled(self) -> bool:
        return self._publisher is not None

    def _publish(self, routing_key: str, value: dict[str, Any]) -> bool:
        if self._publisher is None:
            return False
        try:
            return bool(self._publisher.publish(routing_key, value))
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(INTERNAL_LOGGER).warning(
                "failed to enqueue RabbitMQ event %s: %s", routing_key, exc
            )
            return False

    def action(
        self,
        *,
        actor_type: str,
        actor_id: int | None,
        actor_name: str,
        action: str,
        entity_type: str = "",
        entity_id: int | None = None,
        summary: str = "",
        details_json: dict[str, Any] | None = None,
        service: str = "",
    ) -> bool:
        """Записывает действие пользователя в централизованный аудит."""
        return self._publish(
            ROUTING_KEY_ACTIONS,
            {
                "service": service or self._service,
                "created_at": _now_iso(),
                "actor_type": actor_type,
                "actor_id": actor_id,
                "actor_name": actor_name,
                "action": action,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "summary": summary,
                "details_json": details_json or {},
            },
        )

    def hook(
        self,
        *,
        update_type: str,
        update_key: str,
        signature_valid: bool,
        user_id: int | None = None,
        chat_id: str = "",
        text: str = "",
        raw_json: dict[str, Any] | None = None,
        service: str = "",
    ) -> bool:
        """Записывает входящее событие бота."""
        return self._publish(
            ROUTING_KEY_HOOKS,
            {
                "service": service or self._service,
                "received_at": _now_iso(),
                "update_type": update_type,
                "update_key": update_key,
                "signature_valid": signature_valid,
                "user_id": user_id,
                "chat_id": chat_id,
                "text": text,
                "raw_json": raw_json or {},
            },
        )

    def close(self) -> None:
        if self._publisher is not None:
            with suppress(Exception):
                self._publisher.close()


_APP_LOGGER: AppLogger | None = None


def get_app_logger() -> AppLogger:
    """Возвращает общий publisher текущего процесса."""
    global _APP_LOGGER
    if _APP_LOGGER is None:
        _APP_LOGGER = AppLogger(
            SERVICE_NAME,
            os.getenv("RABBITMQ_URL", ""),
        )
    return _APP_LOGGER


def set_app_logger(app_logger: AppLogger | None) -> None:
    """Подменяет общий publisher, обычно в тестах."""
    global _APP_LOGGER
    _APP_LOGGER = app_logger
