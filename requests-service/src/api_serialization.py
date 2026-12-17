"""Заявка в JSON для фронтенда: коды плюс русские подписи рядом."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from src.authorization import RequestsContext
from src.db.models import (
    AUTHOR_KIND_TITLES,
    STATUS_PENDING,
    STATUS_TITLES,
    Request,
    RequestAttachment,
    RequestStatusChange,
)
from src.request_types.registry import get_type, type_title

ATTACHMENT_CONTENT_PATH = "/requests/{request_id}/attachments/{attachment_id}/content"


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def attachment_url(attachment: RequestAttachment) -> str:
    # Путь внешний, с префиксом шлюза: фронтенд кладёт его прямо в <img src>.
    return "/api/requests" + ATTACHMENT_CONTENT_PATH.format(
        request_id=attachment.request_id, attachment_id=attachment.id
    )


def summary_payload(request: Request) -> dict[str, Any]:
    return {
        "id": request.id,
        "type": request.type,
        "type_title": type_title(request.type),
        "status": request.status,
        "status_title": STATUS_TITLES.get(request.status, request.status),
        "title": request.title,
        "author_profile_id": request.author_profile_id,
        "author_name": request.author_name,
        "author_kind": request.author_kind,
        "author_kind_title": AUTHOR_KIND_TITLES.get(request.author_kind, ""),
        "assignee_name": request.assignee_name,
        "result_url": request.result_url,
        "attachments_count": len(request.attachments),
        "created_at": _iso(request.created_at),
        "updated_at": _iso(request.updated_at),
        "resolved_at": _iso(request.resolved_at),
    }


def _history_payload(change: RequestStatusChange) -> dict[str, Any]:
    return {
        "id": change.id,
        "from_status": change.from_status,
        "from_status_title": STATUS_TITLES.get(change.from_status, ""),
        "to_status": change.to_status,
        "to_status_title": STATUS_TITLES.get(change.to_status, change.to_status),
        "actor_profile_id": change.actor_profile_id,
        "actor_name": change.actor_name,
        "comment": change.comment,
        "created_at": _iso(change.created_at),
    }


def _field_value(values: dict[str, Any], key: str) -> str:
    value = values.get(key)
    return "" if value is None else str(value)


def detail_payload(request: Request, context: RequestsContext) -> dict[str, Any]:
    request_type = get_type(request.type)
    payload = summary_payload(request)
    values = request.payload or {}
    shown = (
        (*request_type.fields, *request_type.computed_fields) if request_type else ()
    )
    payload.update(
        {
            "fields": [
                {
                    "code": item.code,
                    "title": item.title,
                    "kind": item.kind,
                    # У приза в payload id, а людям нужно название.
                    "value": _field_value(values, item.display_key or item.code),
                }
                for item in shown
            ],
            "title_label": request_type.title_label if request_type else "Заголовок",
            "result_label": (
                request_type.result_label if request_type else "Ссылка на результат"
            ),
            "resolution_comment": request.resolution_comment,
            "attachments": [
                {
                    "id": item.id,
                    "file_name": item.file_name,
                    "content_type": item.content_type,
                    "size_bytes": item.size_bytes,
                    "url": attachment_url(item),
                }
                for item in request.attachments
            ],
            "history": [_history_payload(item) for item in request.history],
            "can_manage": context.can_review(request),
            # Отозвать можно только свою и только пока её не взяли в работу.
            "can_withdraw": context.is_author(request.author_profile_id)
            and request.status == STATUS_PENDING,
        }
    )
    return payload
