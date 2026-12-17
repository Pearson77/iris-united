from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import ActionLog, WebhookEvent

# Автоматическая синхронизация источников создаёт технические записи после
# каждого прохода планировщика. Это operational-события, а не действия человека,
# поэтому в пользовательский журнал и его total они не входят.
HIDDEN_SYSTEM_ACTIONS = ("sync_source", "sync_source_failed")

# Продление сессии выполняет браузер сам, каждые несколько минут и у каждого
# открытого пользователя: в журнале это фон, который вытесняет реальные действия.
# Сами входы и выходы (login/logout) остаются — скрыт только автоматический refresh.
HIDDEN_ACTIONS = ("refresh", "refresh_failed")

# Вебхуки — техническая связка сервиса мессенджера с ботом. Их регистрация,
# правка и отклонённые вызовы разбираются по журналу вебхуков, а не по журналу
# действий, где это шум того же рода, что и продление сессии.
HIDDEN_ENTITY_TYPES = ("webhook",)


def _where_if(stmt: Any, enabled: bool, condition: Callable[[], Any]) -> Any:
    return stmt.where(condition()) if enabled else stmt


def _apply_action_filters(
    stmt: Any,
    *,
    service: str | None,
    action: str | None,
    entity_type: str | None,
    actor_type: str | None,
    actor_name: str | None,
    actor_id: int | None,
    created_from: datetime | None,
    created_to: datetime | None,
    search: str | None,
    cursor_created_at: datetime | None,
    cursor_id: int | None,
    entity_id: int | None = None,
) -> Any:
    stmt = stmt.where(
        ~and_(
            ActionLog.actor_type == "system",
            ActionLog.action.in_(HIDDEN_SYSTEM_ACTIONS),
        )
    )
    stmt = stmt.where(ActionLog.action.notin_(HIDDEN_ACTIONS))
    stmt = stmt.where(ActionLog.entity_type.notin_(HIDDEN_ENTITY_TYPES))
    stmt = _where_if(stmt, bool(service), lambda: ActionLog.service == service)
    stmt = _where_if(stmt, bool(action), lambda: ActionLog.action == action)
    stmt = _where_if(
        stmt, bool(entity_type), lambda: ActionLog.entity_type == entity_type
    )
    stmt = _where_if(stmt, entity_id is not None, lambda: ActionLog.entity_id == entity_id)
    stmt = _where_if(stmt, bool(actor_type), lambda: ActionLog.actor_type == actor_type)
    stmt = _where_if(
        stmt, bool(actor_name), lambda: ActionLog.actor_name.ilike(f"%{actor_name}%")
    )
    stmt = _where_if(stmt, actor_id is not None, lambda: ActionLog.actor_id == actor_id)
    stmt = _where_if(
        stmt, created_from is not None, lambda: ActionLog.created_at >= created_from
    )
    stmt = _where_if(
        stmt, created_to is not None, lambda: ActionLog.created_at <= created_to
    )
    stmt = _where_if(
        stmt, bool(search), lambda: ActionLog.summary.ilike(f"%{search}%")
    )
    return _where_if(
        stmt,
        cursor_created_at is not None and cursor_id is not None,
        lambda: or_(
            ActionLog.created_at < cursor_created_at,
            and_(
                ActionLog.created_at == cursor_created_at,
                ActionLog.id < cursor_id,
            ),
        ),
    )


def _apply_webhook_filters(
    stmt: Any,
    *,
    service: str | None,
    update_type: str | None,
    signature_valid: bool | None,
    created_from: datetime | None,
    created_to: datetime | None,
    search: str | None,
    cursor_received_at: datetime | None,
    cursor_id: int | None,
) -> Any:
    stmt = _where_if(stmt, bool(service), lambda: WebhookEvent.service == service)
    stmt = _where_if(
        stmt, bool(update_type), lambda: WebhookEvent.update_type == update_type
    )
    stmt = _where_if(
        stmt,
        signature_valid is not None,
        lambda: WebhookEvent.signature_valid == signature_valid,
    )
    stmt = _where_if(
        stmt,
        created_from is not None,
        lambda: WebhookEvent.received_at >= created_from,
    )
    stmt = _where_if(
        stmt, created_to is not None, lambda: WebhookEvent.received_at <= created_to
    )
    stmt = _where_if(
        stmt,
        bool(search),
        lambda: or_(
            WebhookEvent.text.ilike(f"%{search}%"),
            WebhookEvent.update_key.ilike(f"%{search}%"),
        ),
    )
    return _where_if(
        stmt,
        cursor_received_at is not None and cursor_id is not None,
        lambda: or_(
            WebhookEvent.received_at < cursor_received_at,
            and_(
                WebhookEvent.received_at == cursor_received_at,
                WebhookEvent.id < cursor_id,
            ),
        ),
    )


async def list_action_logs(
    session: AsyncSession,
    *,
    limit: int = 50,
    offset: int = 0,
    service: str | None = None,
    action: str | None = None,
    entity_type: str | None = None,
    actor_type: str | None = None,
    actor_name: str | None = None,
    actor_id: int | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    search: str | None = None,
    cursor_created_at: datetime | None = None,
    cursor_id: int | None = None,
    entity_id: int | None = None,
) -> dict[str, Any]:
    def _apply(stmt: Any) -> Any:
        return _apply_action_filters(
            stmt,
            service=service,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            actor_type=actor_type,
            actor_name=actor_name,
            actor_id=actor_id,
            created_from=created_from,
            created_to=created_to,
            search=search,
            cursor_created_at=cursor_created_at,
            cursor_id=cursor_id,
        )

    rows = await session.scalars(
        _apply(select(ActionLog))
        .order_by(ActionLog.created_at.desc(), ActionLog.id.desc())
        .offset(
            0 if cursor_created_at is not None and cursor_id is not None else offset
        )
        .limit(limit)
    )
    total = None
    if cursor_created_at is None or cursor_id is None:
        total = await session.scalar(
            _apply(select(func.count()).select_from(ActionLog))
        )
    items = list(rows)
    last = items[-1] if len(items) == limit else None
    return {
        "items": [
            {
                "id": r.id,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "service": r.service,
                "actor_type": r.actor_type,
                "actor_id": r.actor_id,
                "actor_name": r.actor_name,
                "action": r.action,
                "entity_type": r.entity_type,
                "entity_id": r.entity_id,
                "summary": r.summary,
                "details_json": r.details_json or {},
            }
            for r in items
        ],
        "total": None if total is None else int(total or 0),
        "next_cursor": (
            {"created_at": last.created_at.isoformat(), "id": last.id}
            if last is not None
            else None
        ),
    }


async def list_webhook_events(
    session: AsyncSession,
    *,
    limit: int = 50,
    offset: int = 0,
    update_type: str | None = None,
    signature_valid: bool | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    search: str | None = None,
    service: str | None = None,
    cursor_received_at: datetime | None = None,
    cursor_id: int | None = None,
) -> dict[str, Any]:
    def _apply(stmt: Any) -> Any:
        return _apply_webhook_filters(
            stmt,
            service=service,
            update_type=update_type,
            signature_valid=signature_valid,
            created_from=created_from,
            created_to=created_to,
            search=search,
            cursor_received_at=cursor_received_at,
            cursor_id=cursor_id,
        )

    rows = await session.scalars(
        _apply(select(WebhookEvent))
        .order_by(WebhookEvent.received_at.desc(), WebhookEvent.id.desc())
        .offset(
            0 if cursor_received_at is not None and cursor_id is not None else offset
        )
        .limit(limit)
    )
    total = None
    if cursor_received_at is None or cursor_id is None:
        total = await session.scalar(
            _apply(select(func.count()).select_from(WebhookEvent))
        )
    items = list(rows)
    last = items[-1] if len(items) == limit else None
    return {
        "items": [
            {
                "id": e.id,
                "service": e.service,
                "received_at": e.received_at.isoformat() if e.received_at else None,
                "update_type": e.update_type,
                "update_key": e.update_key,
                "signature_valid": e.signature_valid,
                "user_id": e.user_id,
                "chat_id": e.chat_id,
                "text": e.text,
                "raw_json": e.raw_json or {},
            }
            for e in items
        ],
        "total": None if total is None else int(total or 0),
        "next_cursor": (
            {"received_at": last.received_at.isoformat(), "id": last.id}
            if last is not None
            else None
        ),
    }
