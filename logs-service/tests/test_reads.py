from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from src.db.models import ActionLog, WebhookEvent
from src.reads import list_action_logs, list_webhook_events


@pytest.mark.asyncio
async def test_list_action_logs_filters(db_session):
    db_session.add_all(
        [
            ActionLog(
                service="auth",
                actor_type="admin",
                actor_name="root",
                action="login",
                summary="ok",
            ),
            ActionLog(
                service="sender",
                actor_type="user",
                actor_name="ann",
                action="broadcast",
                summary="sent",
            ),
        ]
    )
    await db_session.commit()

    only_sender = await list_action_logs(db_session, service="sender")
    assert (
        only_sender["total"] == 1 and only_sender["items"][0]["action"] == "broadcast"
    )


@pytest.mark.asyncio
async def test_list_action_logs_hides_automatic_source_sync(db_session):
    db_session.add_all(
        [
            ActionLog(
                service="priem",
                actor_type="system",
                actor_name="priem-service",
                action="sync_source",
                summary="sync ok",
            ),
            ActionLog(
                service="priem",
                actor_type="system",
                actor_name="priem-service",
                action="sync_source_failed",
                summary="sync failed",
            ),
            ActionLog(
                service="sender",
                actor_type="system",
                actor_name="system",
                action="send",
                summary="scheduled broadcast",
            ),
            ActionLog(
                service="priem",
                actor_type="admin",
                actor_id=7,
                actor_name="admin",
                action="sync_source",
                summary="manual sync",
            ),
        ]
    )
    await db_session.commit()

    result = await list_action_logs(db_session)

    assert result["total"] == 2
    assert {item["summary"] for item in result["items"]} == {
        "scheduled broadcast",
        "manual sync",
    }


@pytest.mark.asyncio
async def test_list_action_logs_hides_session_refresh_and_webhooks(db_session):
    db_session.add_all(
        [
            ActionLog(
                service="users",
                actor_type="admin",
                actor_id=7,
                actor_name="admin",
                action="refresh",
                entity_type="access_session",
                summary="Обновление сессии: admin",
            ),
            ActionLog(
                service="users",
                actor_type="admin",
                actor_name="",
                action="refresh_failed",
                entity_type="access_session",
                summary="Отклонён refresh-токен",
            ),
            ActionLog(
                service="bot",
                actor_type="admin",
                actor_id=7,
                actor_name="admin",
                action="webhook_registered",
                entity_type="webhook",
                summary="Зарегистрирован вебхук (max)",
            ),
            ActionLog(
                service="users",
                actor_type="admin",
                actor_id=7,
                actor_name="admin",
                action="login",
                entity_type="access_session",
                summary="Вход: admin",
            ),
            ActionLog(
                service="users",
                actor_type="admin",
                actor_id=7,
                actor_name="admin",
                action="delete",
                entity_type="access_session",
                summary="Завершён свой сеанс: admin",
            ),
        ]
    )
    await db_session.commit()

    result = await list_action_logs(db_session)

    assert result["total"] == 2
    assert {item["summary"] for item in result["items"]} == {
        "Вход: admin",
        "Завершён свой сеанс: admin",
    }


@pytest.mark.asyncio
async def test_list_webhook_events(db_session):
    db_session.add_all(
        [
            WebhookEvent(
                service="bot-service",
                update_type="bot_started",
                signature_valid=True,
                text="hi",
            ),
            WebhookEvent(
                service="bot-service",
                update_type="message_created",
                signature_valid=False,
                text="bye",
            ),
        ]
    )
    await db_session.commit()

    valid = await list_webhook_events(db_session, signature_valid=False)
    assert valid["total"] == 1 and valid["items"][0]["update_type"] == "message_created"


@pytest.mark.asyncio
async def test_list_webhook_events_filters_by_bot(db_session):
    db_session.add_all(
        [
            WebhookEvent(
                service="bot",
                update_type="message_created",
                signature_valid=True,
                text="из MAX",
            ),
            WebhookEvent(
                service="telegram",
                update_type="message_created",
                signature_valid=True,
                text="из TG",
            ),
        ]
    )
    await db_session.commit()

    assert (await list_webhook_events(db_session))["total"] == 2

    telegram = await list_webhook_events(db_session, service="telegram")
    assert telegram["total"] == 1
    assert telegram["items"][0]["text"] == "из TG"
    assert telegram["items"][0]["service"] == "telegram"

    mx = await list_webhook_events(db_session, service="bot")
    assert mx["total"] == 1 and mx["items"][0]["text"] == "из MAX"


@pytest.mark.asyncio
async def test_action_log_cursor_is_stable_and_skips_exact_count(db_session):
    base = datetime(2026, 8, 12, 12, 0, tzinfo=timezone.utc)
    db_session.add_all(
        [
            ActionLog(
                created_at=base + timedelta(minutes=index),
                service="sender",
                action="send",
                summary=str(index),
            )
            for index in range(3)
        ]
    )
    await db_session.commit()

    first = await list_action_logs(db_session, limit=2)
    cursor = first["next_cursor"]
    second = await list_action_logs(
        db_session,
        limit=2,
        offset=999,
        cursor_created_at=datetime.fromisoformat(cursor["created_at"]),
        cursor_id=cursor["id"],
    )

    assert first["total"] == 3
    assert second["total"] is None
    assert [item["summary"] for item in first["items"]] == ["2", "1"]
    assert [item["summary"] for item in second["items"]] == ["0"]


@pytest.mark.asyncio
async def test_list_action_logs_filters_by_entity(db_session):
    db_session.add_all(
        [
            ActionLog(service="events", actor_type="user", actor_name="a",
                      action="event_hold", entity_type="event", entity_id=7, summary="held"),
            ActionLog(service="events", actor_type="user", actor_name="a",
                      action="event_hold", entity_type="event", entity_id=8, summary="other"),
            ActionLog(service="sender", actor_type="user", actor_name="a",
                      action="broadcast", entity_type="event", entity_id=7, summary="foreign"),
        ]
    )
    await db_session.commit()

    history = await list_action_logs(
        db_session, service="events", entity_type="event", entity_id=7
    )
    assert [item["summary"] for item in history["items"]] == ["held"]
