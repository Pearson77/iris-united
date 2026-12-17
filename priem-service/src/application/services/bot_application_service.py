from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict

from application.interfaces.repositories import (
    ActionLogRepositoryProtocol,
    BotSettingsRepositoryProtocol,
)
from config import get_settings
from domain.bot_settings import BotSettings
from infrastructure.clients.max_client import MaxClient
from .export_application_service import ExportApplicationService
from .report_recipients import ReportRecipients
from .report_captions import (
    build_caption,
    comparison_url_for_scope,
    format_report_time,
    stats_url_for_scope,
)

logger = logging.getLogger(__name__)


def _string_list(
    payload: dict[str, object], key: str, current_value: list[str]
) -> list[str]:
    """Различает частичное обновление и явную очистку списка."""
    if key not in payload or payload[key] is None:
        return list(current_value)
    value = payload[key]
    if not isinstance(value, (list, tuple)):
        return list(current_value)
    return [str(item).strip() for item in value if str(item).strip()]


def _int_list(
    payload: dict[str, object], key: str, current_value: list[int]
) -> list[int]:
    """Читает уникальные целые числа, пропуская невалидные элементы."""
    if key not in payload or payload[key] is None:
        return list(current_value)
    value = payload[key]
    if not isinstance(value, (list, tuple)):
        return list(current_value)
    result: list[int] = []
    for item in value:
        try:
            number = int(item)
        except (TypeError, ValueError):
            continue
        if number not in result:
            result.append(number)
    return result


def _sync_interval(
    payload: dict[str, object], current_value: int | None
) -> int | None:
    """Читает интервал синхронизации из частичного PUT payload."""
    if "sync_interval_seconds" not in payload:
        return current_value
    value = payload["sync_interval_seconds"]
    if value in ("", None):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return current_value


class BotApplicationService:
    def __init__(
        self,
        export_service: ExportApplicationService,
        action_log_repository: ActionLogRepositoryProtocol,
        bot_settings_repository: BotSettingsRepositoryProtocol,
        max_client: MaxClient | None = None,
        report_recipients: ReportRecipients | None = None,
    ) -> None:
        self._export_service = export_service
        self._action_log_repository = action_log_repository
        self._bot_settings_repository = bot_settings_repository
        self._max_client = max_client or MaxClient()
        self._report_recipients = report_recipients or ReportRecipients()

    def _get_settings(self) -> BotSettings:
        return self._bot_settings_repository.get()

    def _save_settings(self, settings: BotSettings) -> BotSettings:
        return self._bot_settings_repository.save(settings)

    def _is_sender_allowed(
        self, *, chat_id: str | None, user_id: str | int | None = None
    ) -> bool:
        # Белый список хранит идентификаторы админов. В групповом чате апдейт несёт
        # chat_id, а в личке (dialog) — только user_id, поэтому сверяем оба: команда
        # разрешена, если в списке есть либо чат, либо отправитель.
        bot_settings = self._get_settings()
        allowed = set(
            bot_settings.allowed_chat_ids or get_settings().allowed_chat_ids()
        )
        if not allowed:
            return True
        candidates = {str(value) for value in (chat_id, user_id) if value is not None}
        return bool(candidates & allowed)

    def _log_delivery(
        self,
        *,
        entity_type: str,
        entity_id: str | None,
        summary: str,
        details: dict[str, object],
    ) -> None:
        self._action_log_repository.add(
            {
                "action": "bot_send",
                "entity_type": entity_type,
                "entity_id": entity_id,
                "summary": summary,
                "details_json": details,
            }
        )

    def _resolve_user_ids(
        self, bot_settings: BotSettings, override: str | None
    ) -> list[str]:
        if override:
            return [override]
        return self._report_recipients.resolve(bot_settings)

    def list_report_roles(self) -> dict[str, object]:
        """Возвращает каталог ролей системы для выбора получателей отчётов."""
        return {"items": self._report_recipients.list_roles()}

    @staticmethod
    def _resolve_report_format(bot_settings: BotSettings) -> str:
        return (
            bot_settings.report_format
            if bot_settings.report_format in {"png", "xlsx"}
            else "png"
        )

    @staticmethod
    def _daily_caption(export: dict[str, object]) -> str:
        scope = str(export.get("scope") or "budget")
        edu_level = int(export.get("edu_level") or 2)
        return build_caption(
            "Выгрузка",
            format_report_time(export.get("source_updated_at"))
            or format_report_time(export.get("created_at")),
            stats_url_for_scope(scope, edu_level),
        )

    @staticmethod
    def _comparison_caption(export: dict[str, object], scope: str) -> str:
        head = (
            "Сравнение платки с прошлыми годами"
            if scope == "paid"
            else "Сравнение с прошлыми годами"
        )
        return build_caption(
            head,
            format_report_time(export.get("source_updated_at"))
            or format_report_time(export.get("created_at")),
            comparison_url_for_scope(scope),
        )

    def _send_scoped_daily(self, scope: str, edu_level: int = 2) -> dict[str, object]:
        """Отправляет одну ежедневную выгрузку выбранного среза (бюджет или платка).

        Как и форсированная `send_daily`, но только для одного среза и с тем же
        человекочитаемым заголовком "Выгрузка от ..." — используется командами
        /bak, /plat (бакалавриат) и /mag, /magplat (магистратура, edu_level=5).
        """
        bot_settings = self._get_settings()
        export = self._export_service.create_daily_export(
            self._resolve_report_format(bot_settings), scope=scope, edu_level=edu_level
        )
        user_ids = self._resolve_user_ids(bot_settings, None)
        caption = self._daily_caption(export)
        responses = [
            {
                "user_id": uid,
                "scope": scope,
                "response": self._max_client.send_file(
                    uid, str(export["file_path"]), caption
                ),
            }
            for uid in user_ids
        ]
        self._log_delivery(
            entity_type="report_export",
            entity_id=None,
            summary=f"bot sent daily {scope} (edu_level={edu_level}) to {len(user_ids)} user(s)",
            details={"export": export, "responses": responses},
        )
        return {
            "text": f"sent daily {scope} edu_level={edu_level}",
            "export": export,
            "responses": responses,
        }

    def _send_export(
        self, report_type: str, export: dict[str, object]
    ) -> dict[str, object]:
        bot_settings = self._get_settings()
        user_ids = self._resolve_user_ids(bot_settings, None)
        responses = [
            {
                "user_id": user_id,
                "response": self._max_client.send_file(
                    user_id, str(export["file_path"]), f"{report_type} export"
                ),
            }
            for user_id in user_ids
        ]
        self._log_delivery(
            entity_type="report_export",
            entity_id=None,
            summary=f"bot sent {report_type} to {len(user_ids)} user(s)",
            details={"export": export, "responses": responses},
        )
        return {"text": f"sent {report_type}", "export": export, "responses": responses}

    def send_full(self) -> dict[str, object]:
        """Отправляет все 4 PNG сразу (команда /full): бюджет/платка за день и оба сравнения.

        Формат жёстко PNG (а не report_format из настроек) — команда именно про 4 картинки.
        Как и send_daily, генерация каждого среза best-effort: сбой одного не роняет остальные.
        """
        bot_settings = self._get_settings()
        user_ids = self._resolve_user_ids(bot_settings, None)

        items: list[tuple[dict[str, object], str]] = []
        for scope in ("budget", "paid"):
            try:
                export = self._export_service.create_daily_export("png", scope=scope)
                items.append((export, self._daily_caption(export)))
            except Exception as exc:
                logger.warning("full: daily %s export skipped: %s", scope, exc)
        for scope in ("budget", "paid"):
            try:
                export = self._export_service.create_comparison_export(
                    "png", scope=scope
                )
                items.append((export, self._comparison_caption(export, scope)))
            except Exception as exc:
                logger.warning("full: comparison %s export skipped: %s", scope, exc)

        responses = [
            {
                "user_id": uid,
                "response": self._max_client.send_file(
                    uid, str(export["file_path"]), caption
                ),
            }
            for export, caption in items
            for uid in user_ids
        ]
        self._log_delivery(
            entity_type="report_export",
            entity_id=None,
            summary=f"bot sent full ({len(items)} png) to {len(user_ids)} user(s)",
            details={
                "exports": [export for export, _ in items],
                "responses": responses,
            },
        )
        return {
            "text": "sent full",
            "exports": [export for export, _ in items],
            "responses": responses,
        }

    def handle_webhook(
        self,
        command: str,
        *,
        chat_id: str | None = None,
        user_id: str | int | None = None,
    ) -> dict[str, object]:
        logger.info(
            "handling bot webhook command=%s chat_id=%s user_id=%s",
            command,
            chat_id,
            user_id,
        )
        command = command.strip()
        bot_settings = self._get_settings()
        if not bot_settings.enabled:
            return {"text": "bot disabled"}
        if not self._is_sender_allowed(chat_id=chat_id, user_id=user_id):
            return {"text": "chat not allowed", "chat_id": chat_id, "user_id": user_id}
        for prefix, handler in self._command_handlers(bot_settings):
            if command.startswith(prefix):
                return handler()
        return {"text": f"unsupported command: {command}"}

    def _command_handlers(
        self, bot_settings: BotSettings
    ) -> tuple[tuple[str, Callable[[], dict[str, object]]], ...]:
        report_format = self._resolve_report_format(bot_settings)

        def comparison() -> dict[str, object]:
            return self.send_comparison(format_name=report_format)

        def paid_comparison() -> dict[str, object]:
            return self.send_comparison(format_name=report_format, scope="paid")

        # Более длинные пересекающиеся префиксы идут раньше коротких.
        return (
            (
                "/help",
                lambda: {
                    "text": "/bak /plat /mag /magplat /last /lastp /full /compare /compare_plat /stats /xlsx /help"
                },
            ),
            ("/full", self.send_full),
            ("/bak", lambda: self._send_scoped_daily("budget")),
            ("/magplat", lambda: self._send_scoped_daily("paid", edu_level=5)),
            ("/mag", lambda: self._send_scoped_daily("budget", edu_level=5)),
            ("/compare_plat", paid_comparison),
            ("/plat", lambda: self._send_scoped_daily("paid")),
            ("/lastp", paid_comparison),
            ("/last", comparison),
            ("/stats", lambda: self._send_daily_export(report_format)),
            ("/compare", comparison),
            ("/xlsx", lambda: self._send_daily_export("xlsx")),
            ("/settings", lambda: {"settings": asdict(bot_settings)}),
        )

    def _send_daily_export(self, format_name: str) -> dict[str, object]:
        export = self._export_service.create_daily_export(format_name)
        return self._send_export("daily_stats", export)

    def send_daily(
        self, *, user_id: str | None = None, format_name: str = "png"
    ) -> dict[str, object]:
        logger.info(
            "sending daily bot report user_id=%s format=%s", user_id, format_name
        )
        bot_settings = self._get_settings()
        user_ids = self._resolve_user_ids(bot_settings, user_id)

        # Как и уведомление об обновлении сайта: два отчёта (бюджет + платное),
        # тот же текст сообщения, но с заголовком "Выгрузка от ...".
        exports: list[dict[str, object]] = []
        for scope in ("budget", "paid"):
            try:
                exports.append(
                    self._export_service.create_daily_export(format_name, scope=scope)
                )
            except Exception as exc:
                logger.warning("daily %s export for MAX send skipped: %s", scope, exc)

        responses = []
        for uid in user_ids:
            for export in exports:
                scope = str(export.get("scope") or "budget")
                responses.append(
                    {
                        "user_id": uid,
                        "scope": scope,
                        "response": self._max_client.send_file(
                            uid, str(export["file_path"]), self._daily_caption(export)
                        ),
                    }
                )

        self._log_delivery(
            entity_type="report_export",
            entity_id=None,
            summary=f"bot sent daily stats (budget+paid) to {len(user_ids)} user(s)",
            details={"exports": exports, "responses": responses},
        )
        return {"user_ids": user_ids, "exports": exports, "responses": responses}

    def send_comparison(
        self,
        *,
        user_id: str | None = None,
        format_name: str = "png",
        scope: str = "budget",
    ) -> dict[str, object]:
        logger.info(
            "sending comparison bot report user_id=%s format=%s scope=%s",
            user_id,
            format_name,
            scope,
        )
        export = self._export_service.create_comparison_export(format_name, scope=scope)
        bot_settings = self._get_settings()
        user_ids = self._resolve_user_ids(bot_settings, user_id)
        caption = self._comparison_caption(export, scope)
        responses = [
            {
                "user_id": uid,
                "response": self._max_client.send_file(
                    uid, str(export["file_path"]), caption
                ),
            }
            for uid in user_ids
        ]
        self._log_delivery(
            entity_type="report_export",
            entity_id=None,
            summary=f"bot sent historical comparison ({scope}) to {len(user_ids)} user(s)",
            details={"export": export, "responses": responses},
        )
        return {"user_ids": user_ids, "export": export, "responses": responses}

    def get_settings(self) -> dict[str, object]:
        return {
            "settings": asdict(self._get_settings()),
            "sync_enabled": get_settings().admission_sync_enabled,
        }

    def get_settings_model(self) -> BotSettings:
        return self._get_settings()

    def update_settings(
        self, payload: dict[str, object] | None = None
    ) -> dict[str, object]:
        payload = payload or {}
        current = self._get_settings()

        updated = BotSettings(
            enabled=bool(payload.get("enabled", current.enabled)),
            schedule_enabled=bool(
                payload.get("schedule_enabled", current.schedule_enabled)
            ),
            schedule_time=str(payload.get("schedule_time", current.schedule_time)),
            sync_interval_seconds=_sync_interval(
                payload, current.sync_interval_seconds
            ),
            report_format=str(payload.get("report_format", current.report_format)),
            report_role_ids=_int_list(
                payload, "report_role_ids", current.report_role_ids
            ),
            report_on_site_update=bool(
                payload.get("report_on_site_update", current.report_on_site_update)
            ),
            report_user_ids=_string_list(
                payload, "report_user_ids", current.report_user_ids
            ),
            allowed_chat_ids=_string_list(
                payload, "allowed_chat_ids", current.allowed_chat_ids
            ),
            send_on_failed_sync=bool(
                payload.get("send_on_failed_sync", current.send_on_failed_sync)
            ),
            last_report_snapshot_date=current.last_report_snapshot_date,
        )
        logger.info(
            "updating bot settings enabled=%s schedule_enabled=%s",
            updated.enabled,
            updated.schedule_enabled,
        )
        return {
            "settings": asdict(self._save_settings(updated)),
            "sync_enabled": get_settings().admission_sync_enabled,
        }

    def update_settings_model(self, settings: BotSettings) -> BotSettings:
        logger.info(
            "updating bot settings model enabled=%s schedule_enabled=%s",
            settings.enabled,
            settings.schedule_enabled,
        )
        return self._save_settings(settings)

    def send_alert(self, *, user_id: str | None = None, text: str) -> dict[str, object]:
        logger.info("sending bot alert user_id=%s", user_id)
        user_ids = self._resolve_user_ids(self._get_settings(), user_id)
        responses = [
            {"user_id": uid, "response": self._max_client.send_text(uid, text)}
            for uid in user_ids
        ]
        self._log_delivery(
            entity_type="report_alert",
            entity_id=None,
            summary=f"bot sent alert to {len(user_ids)} user(s)",
            details={"text": text, "responses": responses},
        )
        return {"user_ids": user_ids, "text": text, "responses": responses}
