"""Запись событий аудита и хуков из RabbitMQ в PostgreSQL."""

from __future__ import annotations

import json
import logging
import signal
import time
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from threading import Event
from typing import Any

from sqlalchemy.exc import DataError, IntegrityError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from src.config import get_settings
from src.core.database import make_sync_engine
from src.db.models import ActionLog, WebhookEvent
from src.ingest import row_from_message
from src.observability import setup_logging

setup_logging("logs-service")
logger = logging.getLogger(__name__)

_BATCH_SIZE = 200
_INACTIVITY_TIMEOUT = 1.0
_RETENTION_INTERVAL_SECONDS = 24 * 60 * 60
# Ошибки, которые повторная доставка того же сообщения не исправит.
_POISON_ERRORS = (DataError, IntegrityError, ProgrammingError)


def persist_batch(
    session_factory: sessionmaker, messages: list[tuple[str, dict[str, Any]]]
) -> int:
    """Записывает пакет сообщений одной транзакцией."""
    rows = []
    for routing_key, data in messages:
        try:
            row = row_from_message(routing_key, data)
        except Exception as exc:  # noqa: BLE001
            logger.warning("failed to map RabbitMQ message %s: %s", routing_key, exc)
            continue
        if row is not None:
            rows.append(row)
    if not rows:
        return 0
    session: Session = session_factory()
    try:
        session.add_all(rows)
        session.commit()
        return len(rows)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def persist_one_by_one(
    session_factory: sessionmaker, messages: list[tuple[str, dict[str, Any]]]
) -> list[str]:
    """Записывает сообщения по одному.

    Возвращает для каждого сообщения "ok" (записано), "drop" (СУБД никогда
    не примет эту строку) или "retry" (сбой доступа к СУБД, нужен повтор).
    """
    results: list[str] = []
    for index, message in enumerate(messages):
        try:
            persist_batch(session_factory, [message])
        except _POISON_ERRORS as exc:
            logger.warning(
                "dropping RabbitMQ message rejected by PostgreSQL %s: %s",
                message[0],
                exc,
            )
            results.append("drop")
        except Exception:  # noqa: BLE001
            logger.exception("failed to persist RabbitMQ message %s", message[0])
            results.extend(["retry"] * (len(messages) - index))
            break
        else:
            results.append("ok")
    return results


def prune_expired(session_factory: sessionmaker, settings: Any) -> int:
    now = datetime.now(timezone.utc)
    session: Session = session_factory()
    try:
        action_result = session.query(ActionLog).filter(
            ActionLog.created_at < now - timedelta(days=settings.action_retention_days)
        ).delete(synchronize_session=False)
        webhook_result = session.query(WebhookEvent).filter(
            WebhookEvent.received_at
            < now - timedelta(days=settings.webhook_retention_days)
        ).delete(synchronize_session=False)
        session.commit()
        return int(action_result or 0) + int(webhook_result or 0)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _declare_topology(channel: Any, settings: Any) -> None:
    dead_exchange = f"{settings.rabbitmq_exchange}.dlx"
    dead_queue = f"{settings.rabbitmq_queue}.dead"
    channel.exchange_declare(
        exchange=settings.rabbitmq_exchange,
        exchange_type="topic",
        durable=True,
    )
    channel.exchange_declare(
        exchange=dead_exchange,
        exchange_type="direct",
        durable=True,
    )
    channel.queue_declare(queue=dead_queue, durable=True)
    channel.queue_bind(
        queue=dead_queue,
        exchange=dead_exchange,
        routing_key=dead_queue,
    )
    channel.queue_declare(
        queue=settings.rabbitmq_queue,
        durable=True,
        arguments={
            "x-dead-letter-exchange": dead_exchange,
            "x-dead-letter-routing-key": dead_queue,
        },
    )
    for routing_key in (
        settings.rabbitmq_routing_key_actions,
        settings.rabbitmq_routing_key_hooks,
    ):
        channel.queue_bind(
            queue=settings.rabbitmq_queue,
            exchange=settings.rabbitmq_exchange,
            routing_key=routing_key,
        )


def _decode_payload(body: bytes) -> dict[str, Any]:
    payload = json.loads(body.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("message body must be a JSON object")
    return payload


def _settle_individually(
    channel: Any, delivery_tags: list[int], results: list[str]
) -> None:
    for delivery_tag, result in zip(delivery_tags, results):
        if result == "ok":
            channel.basic_ack(delivery_tag=delivery_tag)
        elif result == "drop":
            channel.basic_reject(delivery_tag=delivery_tag, requeue=False)
        else:
            channel.basic_nack(delivery_tag=delivery_tag, requeue=True)


def _requeue(channel: Any, delivery_tags: list[int]) -> None:
    for delivery_tag in delivery_tags:
        channel.basic_nack(delivery_tag=delivery_tag, requeue=True)


def _flush_batch(
    session_factory: sessionmaker,
    channel: Any,
    batch: list[tuple[str, dict[str, Any]]],
    delivery_tags: list[int],
) -> None:
    """Сохраняет пакет и завершает каждую RabbitMQ delivery ровно один раз."""
    if not batch:
        return
    try:
        written = persist_batch(session_factory, batch)
    except _POISON_ERRORS:
        logger.exception(
            "RabbitMQ event batch rejected by PostgreSQL, retrying row by row"
        )
        results = persist_one_by_one(session_factory, list(batch))
        _settle_individually(channel, delivery_tags, results)
    except Exception:  # noqa: BLE001
        logger.exception("failed to persist RabbitMQ event batch")
        _requeue(channel, delivery_tags)
    else:
        for delivery_tag in delivery_tags:
            channel.basic_ack(delivery_tag=delivery_tag)
        if written:
            logger.debug("persisted %d audit rows", written)
    finally:
        batch.clear()
        delivery_tags.clear()


def _queue_delivery(
    channel: Any,
    method: Any,
    body: bytes,
    batch: list[tuple[str, dict[str, Any]]],
    delivery_tags: list[int],
) -> bool:
    """Добавляет валидную delivery в пакет; невалидную сразу отправляет в DLQ."""
    try:
        payload = _decode_payload(body)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "dead-lettering undecodable RabbitMQ message %s: %s",
            method.routing_key,
            exc,
        )
        channel.basic_reject(delivery_tag=method.delivery_tag, requeue=False)
        return False
    batch.append((method.routing_key, payload))
    delivery_tags.append(method.delivery_tag)
    return True


def _run_retention(
    session_factory: sessionmaker,
    settings: Any,
) -> float:
    removed = prune_expired(session_factory, settings)
    if removed:
        logger.info("pruned %d expired audit rows", removed)
    return time.monotonic() + _RETENTION_INTERVAL_SECONDS


def _consume(
    channel: Any,
    settings: Any,
    session_factory: sessionmaker,
    stop_event: Event,
    next_retention_run: float,
) -> None:
    batch: list[tuple[str, dict[str, Any]]] = []
    delivery_tags: list[int] = []
    try:
        deliveries = channel.consume(
            settings.rabbitmq_queue,
            inactivity_timeout=_INACTIVITY_TIMEOUT,
            auto_ack=False,
        )
        for method, _properties, body in deliveries:
            if method is None:
                _flush_batch(session_factory, channel, batch, delivery_tags)
                if time.monotonic() >= next_retention_run:
                    next_retention_run = _run_retention(session_factory, settings)
            else:
                _queue_delivery(channel, method, body, batch, delivery_tags)
                if len(batch) >= _BATCH_SIZE:
                    _flush_batch(session_factory, channel, batch, delivery_tags)

            if stop_event.is_set():
                break
    finally:
        _flush_batch(session_factory, channel, batch, delivery_tags)


def run() -> None:
    """Запускает consumer до сигнала остановки."""
    import pika

    settings = get_settings()
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is required for the logs consumer")
    if not settings.rabbitmq_url:
        raise RuntimeError("RABBITMQ_URL is required for the logs consumer")

    engine = make_sync_engine(settings.database_url)
    session_factory = sessionmaker(engine, expire_on_commit=False)
    next_retention_run = _run_retention(session_factory, settings)

    parameters = pika.URLParameters(settings.rabbitmq_url)
    parameters.heartbeat = 30
    parameters.blocked_connection_timeout = 10
    connection = pika.BlockingConnection(parameters)
    channel = connection.channel()
    _declare_topology(channel, settings)
    channel.basic_qos(prefetch_count=_BATCH_SIZE)

    logger.info(
        "logs-consumer subscribed to RabbitMQ queue=%s exchange=%s bindings=%s",
        settings.rabbitmq_queue,
        settings.rabbitmq_exchange,
        [
            settings.rabbitmq_routing_key_actions,
            settings.rabbitmq_routing_key_hooks,
        ],
    )

    stop_event = Event()

    def _stop(*_: Any) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    try:
        _consume(
            channel,
            settings,
            session_factory,
            stop_event,
            next_retention_run,
        )
    finally:
        with suppress(Exception):
            channel.cancel()
        with suppress(Exception):
            connection.close()
        engine.dispose()
        logger.info("logs-consumer stopped")


if __name__ == "__main__":
    run()
