"""Абитуриенты, запустившие бота по QR-коду со стенда приёмной комиссии.

Список живёт в разделе «Приёмная кампания» сайта, поэтому и права те же: смотреть --
`admission.view`, удалять -- `admission.data.manage`. Рассылка по абитуриентам
делается обычной рассылкой с аудиторией `all_entrants` и проверяется её правами.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query

from src.api.dependencies import get_entrant_service, require_permissions
from src.db.models import Entrant
from src.services.entrant_service import EntrantService
from src.services.xlsx_export import build_xlsx

router = APIRouter(prefix="/entrants", tags=["entrants"])

PERM_ADMISSION_VIEW = "admission.view"
PERM_ADMISSION_DATA_MANAGE = "admission.data.manage"

require_view = require_permissions(PERM_ADMISSION_VIEW, PERM_ADMISSION_DATA_MANAGE)
require_manage = require_permissions(PERM_ADMISSION_DATA_MANAGE)

_CHANNEL_LABELS = {"max": "MAX", "telegram": "Telegram"}
_MOSCOW_TZ = timezone(timedelta(hours=3))


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def _serialize(entrant: Entrant, dialog_id: int | None = None) -> dict:
    return {
        "id": entrant.id,
        "channel": entrant.channel,
        # Строкой: BIGINT больше 2^53 округляется в JS Number.
        "messenger_user_id": str(entrant.messenger_user_id),
        "messenger_name": entrant.messenger_name,
        "first_name": entrant.first_name,
        "last_name": entrant.last_name,
        "username": entrant.username,
        "start_count": entrant.start_count,
        "first_started_at": _iso(entrant.first_started_at),
        "last_started_at": _iso(entrant.last_started_at),
        "dialog_id": dialog_id,
    }


@router.get("", dependencies=[Depends(require_view)])
async def list_entrants(
    search: str | None = None,
    channel: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    service: EntrantService = Depends(get_entrant_service),
) -> dict:
    items = await service.repo.list(
        search=search, channel=channel, limit=limit, offset=offset
    )
    dialogs = await service.repo.dialog_ids(items)
    by_channel = await service.repo.count_by_channel()
    return {
        "items": [_serialize(item, dialogs.get(item.id)) for item in items],
        "total": await service.repo.count(search=search, channel=channel),
        # Сводка всегда по всему списку, а не по фильтру: она отвечает на вопрос
        # «сколько у нас абитуриентов», а не «сколько нашлось».
        "summary": {
            "total": sum(by_channel.values()),
            "by_channel": by_channel,
        },
    }


@router.get("/export", dependencies=[Depends(require_view)])
async def export_entrants(
    service: EntrantService = Depends(get_entrant_service),
) -> dict:
    items = await service.repo.list(limit=100_000)

    def moscow(value: datetime | None) -> str:
        if value is None:
            return ""
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(_MOSCOW_TZ).strftime("%d.%m.%Y %H:%M")

    rows: list[list[object]] = [
        [
            index,
            item.messenger_name,
            _CHANNEL_LABELS.get(item.channel, item.channel),
            f"@{item.username}" if item.username else "",
            str(item.messenger_user_id),
            moscow(item.first_started_at),
            moscow(item.last_started_at),
            item.start_count,
        ]
        for index, item in enumerate(items, start=1)
    ]
    content = build_xlsx(
        [
            (
                "Абитуриенты",
                [
                    "№",
                    "Имя в мессенджере",
                    "Мессенджер",
                    "Username",
                    "ID в мессенджере",
                    "Первый запуск",
                    "Последний запуск",
                    "Запусков",
                ],
                rows,
            )
        ]
    )
    stamp = datetime.now(_MOSCOW_TZ).strftime("%Y-%m-%d")
    return {
        "file_name": f"entrants_{stamp}.xlsx",
        "format": "xlsx",
        "content_base64": base64.b64encode(content).decode("ascii"),
    }


@router.delete("/{entrant_id}", dependencies=[Depends(require_manage)])
async def delete_entrant(
    entrant_id: int,
    service: EntrantService = Depends(get_entrant_service),
) -> dict:
    if not await service.repo.delete(entrant_id):
        raise HTTPException(status_code=404, detail="Абитуриент не найден")
    return {"status": "ok"}
