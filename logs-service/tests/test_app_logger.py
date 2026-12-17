from __future__ import annotations

import sys
import types

import pytest

from src.app_logger import (
    ROUTING_KEY_ACTIONS,
    ROUTING_KEY_HOOKS,
    AppLogger,
    RabbitPublisher,
)


class FakePublisher:
    def __init__(self) -> None:
        self.messages: list[tuple[str, dict]] = []
        self.closed = False

    def publish(self, routing_key: str, payload: dict) -> bool:
        self.messages.append((routing_key, payload))
        return True

    def close(self) -> None:
        self.closed = True


def _logger() -> tuple[AppLogger, FakePublisher]:
    fake = FakePublisher()
    return AppLogger("test-service", "amqp://rabbitmq", publisher=fake), fake


def test_action_and_hook_routing_keys():
    app_logger, fake = _logger()
    app_logger.action(
        actor_type="user", actor_id=5, actor_name="ann", action="login", summary="ok"
    )
    app_logger.hook(
        update_type="bot_started", update_key="k", signature_valid=True, user_id=5
    )
    routing_keys = [key for key, _ in fake.messages]
    assert routing_keys == [ROUTING_KEY_ACTIONS, ROUTING_KEY_HOOKS]
    assert fake.messages[0][1]["action"] == "login"
    assert fake.messages[1][1]["update_type"] == "bot_started"


def test_disabled_without_rabbitmq_url():
    app_logger = AppLogger("test-service", "")
    assert app_logger.enabled is False
    assert (
        app_logger.action(actor_type="user", actor_id=1, actor_name="x", action="noop")
        is False
    )


def test_close_flushes_publisher():
    app_logger, fake = _logger()
    app_logger.close()
    assert fake.closed is True


class FakeChannel:
    def __init__(self, connection: "FakeConnection") -> None:
        self._connection = connection
        self.is_open = True
        self.is_closed = False

    def exchange_declare(self, **kwargs) -> None:
        pass

    def confirm_delivery(self) -> None:
        pass

    def basic_publish(self, **kwargs) -> None:
        if not self._connection.is_open:
            raise ConnectionResetError(104, "Connection reset by peer")
        self._connection.published.append(kwargs["routing_key"])
        # pika.BlockingChannel.basic_publish всегда возвращает None


class FakeConnection:
    def __init__(self) -> None:
        self.is_open = True
        self.published: list[str] = []
        self.keepalives = 0

    def channel(self) -> FakeChannel:
        return FakeChannel(self)

    def process_data_events(self, time_limit: float = 0) -> None:
        self.keepalives += 1

    def close(self) -> None:
        self.is_open = False


@pytest.fixture()
def fake_pika(monkeypatch):
    connections: list[FakeConnection] = []

    module = types.ModuleType("pika")
    module.URLParameters = lambda url: types.SimpleNamespace(url=url)
    module.BasicProperties = lambda **kwargs: types.SimpleNamespace(**kwargs)
    module.DeliveryMode = types.SimpleNamespace(Persistent=2)

    def blocking_connection(_parameters):
        connections.append(FakeConnection())
        return connections[-1]

    module.BlockingConnection = blocking_connection
    monkeypatch.setitem(sys.modules, "pika", module)
    return connections


def test_deliver_treats_none_result_as_success(fake_pika, caplog):
    publisher = RabbitPublisher("amqp://rabbitmq")
    try:
        publisher._deliver(ROUTING_KEY_ACTIONS, b"{}")
    finally:
        publisher.close()

    assert [conn.published for conn in fake_pika] == [[ROUTING_KEY_ACTIONS]]
    assert "not delivered after retries" not in caplog.text


def test_deliver_reconnects_after_connection_reset(fake_pika, caplog):
    publisher = RabbitPublisher("amqp://rabbitmq")
    try:
        publisher._deliver(ROUTING_KEY_ACTIONS, b"{}")
        fake_pika[0].is_open = False  # брокер разорвал простаивающее соединение
        publisher._deliver(ROUTING_KEY_HOOKS, b"{}")
    finally:
        publisher.close()

    assert len(fake_pika) == 2
    assert fake_pika[1].published == [ROUTING_KEY_HOOKS]
    assert "not delivered after retries" not in caplog.text


def test_keep_alive_pumps_idle_connection(fake_pika):
    publisher = RabbitPublisher("amqp://rabbitmq")
    try:
        publisher._deliver(ROUTING_KEY_ACTIONS, b"{}")
        publisher._last_keepalive = 0.0
        publisher._keep_alive()
    finally:
        publisher.close()

    assert fake_pika[0].keepalives == 1
