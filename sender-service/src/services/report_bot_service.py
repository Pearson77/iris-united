from __future__ import annotations

import logging
from typing import Any

from src.bot.keyboards import callback_button, inline_keyboard
from src.config import Settings, get_settings
from src.services.broadcast_service import (
    _BROADCAST_STATUS_LABELS,
    _format_moscow,
    BroadcastService,
)

logger = logging.getLogger(__name__)


REPORT_CALLBACK_PREFIX = "report:"

_XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_RECENT_BROADCAST_LIMIT = 5
_BUTTON_TITLE_LIMIT = 40


class ReportBotService:

    def __init__(
        self, broadcast_service: BroadcastService, settings: Settings | None = None
    ) -> None:
        self.broadcast_service = broadcast_service
        self.client = broadcast_service.client
        self.settings = settings or get_settings()

    def _is_admin(self, user_id: int | None) -> bool:
        if user_id is None:
            return False
        return str(user_id) in self.settings.admin_ids

    @staticmethod
    def _button_label(broadcast: dict[str, Any]) -> str:
        title = (broadcast.get("title") or "Без названия").strip()
        if len(title) > _BUTTON_TITLE_LIMIT:
            title = title[: _BUTTON_TITLE_LIMIT - 1].rstrip() + "…"
        created = _format_moscow(broadcast.get("created_at"))
        status = _BROADCAST_STATUS_LABELS.get(
            broadcast.get("status"), broadcast.get("status") or "—"
        )
        return f"«{title}» · {created} · {status}"

    async def handle_command(
        self, user_id: int | None, target: dict[str, Any]
    ) -> dict[str, Any]:
        if not self._is_admin(user_id):
            logger.info("/report from non-admin user_id=%s ignored", user_id)
            return {"status": "ignored"}

        broadcasts = (await self.broadcast_service.list(limit=_RECENT_BROADCAST_LIMIT))[
            "items"
        ]
        if not broadcasts:
            await self.client.send_message(target, "Пока нет ни одной рассылки.")
            return {"status": "ok", "broadcasts": 0}

        rows = [
            [
                callback_button(
                    self._button_label(b), f"{REPORT_CALLBACK_PREFIX}{b['id']}"
                )
            ]
            for b in broadcasts
        ]
        keyboard = inline_keyboard(rows)
        await self.client.send_message(
            target, "Выберите рассылку для отчёта:", keyboard=keyboard
        )
        return {"status": "ok", "broadcasts": len(broadcasts)}

    async def handle_callback(
        self,
        user_id: int | None,
        broadcast_id: int,
        callback_id: str | None = None,
    ) -> dict[str, Any]:
        if not self._is_admin(user_id):
            logger.info("report callback from non-admin user_id=%s ignored", user_id)
            return {"status": "ignored"}

        await self.client.answer_callback(
            callback_id,
            notification="Готовлю отчёт…",
            message={"text": "📊 Отчёты по рассылкам"},
        )

        try:
            filename, content = await self.broadcast_service.build_export(broadcast_id)
        except ValueError as exc:
            logger.warning(
                "report export failed for broadcast_id=%s: %s", broadcast_id, exc
            )
            await self.client.send_message(
                {"user_id": user_id}, f"Не удалось сформировать отчёт: {exc}"
            )
            return {"status": "error", "detail": str(exc)}

        uploaded = await self.client.upload_media(
            "file",
            filename=filename,
            content=content,
            content_type=_XLSX_CONTENT_TYPE,
        )
        payload = self.broadcast_service.attachments.build_payload("file", uploaded)
        if payload is None:
            logger.warning(
                "report upload returned no attachment payload for broadcast_id=%s",
                broadcast_id,
            )
            await self.client.send_message(
                {"user_id": user_id}, "Не удалось загрузить файл отчёта в MAX."
            )
            return {"status": "error", "detail": "no attachment payload"}

        await self.client.send_with_attachment_retry(
            {"user_id": user_id},
            f"📊 Отчёт по рассылке #{broadcast_id}",
            attachments=[{"type": "file", "payload": payload}],
        )

        await self.broadcast_service.action_log_service.record(
            actor_type="employee",
            actor_id=None,
            actor_name="",
            action="report_export",
            entity_type="broadcast",
            entity_id=broadcast_id,
            summary=f"Отчёт по рассылке #{broadcast_id} отправлен в бот",
            details_json={"broadcast_id": broadcast_id, "user_id": user_id},
        )
        await self.broadcast_service.broadcast_repo.session.commit()
        return {"status": "ok", "broadcast_id": broadcast_id}


def parse_report_broadcast_id(payload: str) -> int | None:
    if not payload.startswith(REPORT_CALLBACK_PREFIX):
        return None
    raw = payload[len(REPORT_CALLBACK_PREFIX) :]
    try:
        return int(raw)
    except (ValueError, TypeError):
        return None
