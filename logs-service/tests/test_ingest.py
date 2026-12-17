from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import BigInteger, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from src import consumer
from src.consumer import _decode_payload, _flush_batch, persist_batch, persist_one_by_one
from src.core.database import make_sync_engine
from src.db.models import ActionLog, Base, WebhookEvent
from src.ingest import row_from_message

ACTIONS = "audit.actions"
HOOKS = "bot.hooks"


def _sync_factory(tmp_path: Path) -> sessionmaker:
    engine = make_sync_engine(f"sqlite:///{(tmp_path / 'ingest.sqlite3').as_posix()}")
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


class _StubSession:
    """Сессия, отклоняющая пакет с «ядовитой» строкой, как это делает PostgreSQL."""

    def __init__(self, stored: list, poison: str) -> None:
        self._stored = stored
        self._poison = poison
        self._pending: list = []

    def add_all(self, rows) -> None:
        self._pending.extend(rows)

    def commit(self) -> None:
        if any(row.update_key == self._poison for row in self._pending):
            raise IntegrityError("INSERT", {}, Exception("poison row"))
        self._stored.extend(self._pending)

    def rollback(self) -> None:
        self._pending.clear()

    def close(self) -> None:
        self._pending.clear()


class _StubChannel:
    def __init__(self) -> None:
        self.actions: list[tuple[str, int, bool | None]] = []

    def basic_ack(self, *, delivery_tag: int) -> None:
        self.actions.append(("ack", delivery_tag, None))

    def basic_reject(self, *, delivery_tag: int, requeue: bool) -> None:
        self.actions.append(("reject", delivery_tag, requeue))

    def basic_nack(self, *, delivery_tag: int, requeue: bool) -> None:
        self.actions.append(("nack", delivery_tag, requeue))


def test_row_from_message_maps_each_routing_key():
    action = row_from_message(
        ACTIONS,
        {
            "service": "sender",
            "actor_type": "user",
            "actor_id": 7,
            "action": "login",
            "summary": "ok",
        },
    )
    assert (
        isinstance(action, ActionLog)
        and action.actor_id == 7
        and action.action == "login"
    )

    hook = row_from_message(
        HOOKS,
        {
            "service": "bot-service",
            "update_type": "bot_started",
            "signature_valid": False,
            "user_id": "5",
        },
    )
    assert isinstance(hook, WebhookEvent)
    assert (
        hook.update_type == "bot_started"
        and hook.signature_valid is False
        and hook.user_id == 5
    )


def test_row_from_message_unknown_routing_key_returns_none():
    assert row_from_message("unknown.event", {"x": 1}) is None


def test_persist_batch_writes_rows(tmp_path):
    factory = _sync_factory(tmp_path)
    written = persist_batch(
        factory,
        [
            (
                ACTIONS,
                {
                    "service": "bot",
                    "actor_type": "user",
                    "action": "click",
                    "summary": "yes",
                },
            ),
            (
                HOOKS,
                {
                    "service": "bot-service",
                    "update_type": "message_created",
                    "signature_valid": True,
                },
            ),
            ("unknown.event", {"ignored": True}),
        ],
    )
    assert written == 2
    with factory() as session:
        assert (
            session.scalar(select(ActionLog).where(ActionLog.action == "click"))
            is not None
        )
        assert (
            session.scalar(
                select(WebhookEvent).where(
                    WebhookEvent.update_type == "message_created"
                )
            )
            is not None
        )


def test_messenger_ids_are_stored_as_bigint(tmp_path):
    telegram_id = 5140750470  # больше 2**31 - 1, не помещается в INTEGER
    assert isinstance(WebhookEvent.__table__.c.user_id.type, BigInteger)
    assert isinstance(ActionLog.__table__.c.actor_id.type, BigInteger)

    factory = _sync_factory(tmp_path)
    written = persist_batch(
        factory,
        [
            (HOOKS, {"update_type": "bot_started", "user_id": telegram_id}),
            (ACTIONS, {"actor_type": "user", "actor_id": telegram_id}),
        ],
    )
    assert written == 2
    with factory() as session:
        assert session.scalar(select(WebhookEvent.user_id)) == telegram_id
        assert session.scalar(select(ActionLog.actor_id)) == telegram_id


def test_persist_one_by_one_drops_only_rejected_message():
    stored: list = []
    results = persist_one_by_one(
        lambda: _StubSession(stored, "poison"),
        [
            (HOOKS, {"update_type": "message_created", "update_key": "first"}),
            (HOOKS, {"update_type": "message_created", "update_key": "poison"}),
            ("unknown.event", {"ignored": True}),
            (HOOKS, {"update_type": "message_created", "update_key": "last"}),
        ],
    )
    assert results == ["ok", "drop", "ok", "ok"]
    assert [row.update_key for row in stored] == ["first", "last"]


def test_decode_payload_accepts_only_json_objects():
    assert _decode_payload(b'{"event": "ok"}') == {"event": "ok"}
    with pytest.raises(ValueError, match="JSON object"):
        _decode_payload(b"[]")


def test_flush_batch_acknowledges_success_and_clears_state(monkeypatch):
    channel = _StubChannel()
    batch = [(ACTIONS, {"action": "one"}), (ACTIONS, {"action": "two"})]
    delivery_tags = [10, 11]
    monkeypatch.setattr(consumer, "persist_batch", lambda *_: 2)

    _flush_batch(object(), channel, batch, delivery_tags)

    assert channel.actions == [("ack", 10, None), ("ack", 11, None)]
    assert batch == []
    assert delivery_tags == []


def test_flush_batch_settles_poison_rows_individually(monkeypatch):
    channel = _StubChannel()
    batch = [(HOOKS, {"update_key": str(index)}) for index in range(3)]
    delivery_tags = [20, 21, 22]

    def reject_batch(*_):
        raise IntegrityError("INSERT", {}, Exception("poison row"))

    monkeypatch.setattr(consumer, "persist_batch", reject_batch)
    monkeypatch.setattr(
        consumer, "persist_one_by_one", lambda *_: ["ok", "drop", "retry"]
    )

    _flush_batch(object(), channel, batch, delivery_tags)

    assert channel.actions == [
        ("ack", 20, None),
        ("reject", 21, False),
        ("nack", 22, True),
    ]
    assert batch == []
    assert delivery_tags == []


def test_flush_batch_requeues_all_rows_after_transient_failure(monkeypatch):
    channel = _StubChannel()
    batch = [(ACTIONS, {"action": "one"}), (ACTIONS, {"action": "two"})]
    delivery_tags = [30, 31]

    def fail_batch(*_):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(consumer, "persist_batch", fail_batch)

    _flush_batch(object(), channel, batch, delivery_tags)

    assert channel.actions == [("nack", 30, True), ("nack", 31, True)]
    assert batch == []
    assert delivery_tags == []
