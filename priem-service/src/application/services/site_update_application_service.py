from __future__ import annotations

import base64
import hashlib
import json
import logging
from datetime import datetime
from pathlib import Path

from application.interfaces.repositories import (
    ActionLogRepositoryProtocol,
    BotSettingsRepositoryProtocol,
    SiteUpdateRepositoryProtocol,
    SourceRepositoryProtocol,
)
from config import get_settings
from core.datetime import utcnow
from infrastructure.clients.max_client import MaxClient

from .export_application_service import ExportApplicationService
from .report_captions import (
    build_caption,
    format_report_time,
    stats_url_for_scope,
)
from .report_recipients import ReportRecipients

logger = logging.getLogger(__name__)


def _field(item: object, name: str) -> object:
    if isinstance(item, dict):
        return item.get(name)
    return getattr(item, name, None)


def _isoformat(value: object) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value:
        return value
    return None


class SiteUpdateApplicationService:

    def __init__(
        self,
        *,
        site_update_repository: SiteUpdateRepositoryProtocol,
        source_repository: SourceRepositoryProtocol,
        export_service: ExportApplicationService,
        action_log_repository: ActionLogRepositoryProtocol,
        bot_settings_repository: BotSettingsRepositoryProtocol,
        max_client: MaxClient | None = None,
        storage_dir: str | Path | None = None,
        report_recipients: ReportRecipients | None = None,
    ) -> None:
        self._site_update_repository = site_update_repository
        self._source_repository = source_repository
        self._export_service = export_service
        self._action_log_repository = action_log_repository
        self._bot_settings_repository = bot_settings_repository
        self._max_client = max_client or MaxClient()
        self._report_recipients = report_recipients or ReportRecipients()
        repo_root = Path(__file__).resolve().parents[4]
        self._storage_dir = (
            Path(storage_dir)
            if storage_dir is not None
            else Path(get_settings().export_storage_dir)
        )
        self._allowed_roots = {self._storage_dir.resolve(), repo_root.resolve()}

    def _current_state(
        self, sync_results: list[object]
    ) -> dict[str, dict[str, object]]:
        state: dict[str, dict[str, object]] = {}
        for result in sync_results:
            fetch = _field(result, "fetch")
            snapshot = _field(result, "snapshot")
            if fetch is None or snapshot is None:
                continue
            source_id = _field(snapshot, "direction_source_id")
            if not source_id:
                continue
            state[str(source_id)] = {
                "checksum": _field(fetch, "checksum"),
                "source_updated_at": _isoformat(
                    _field(snapshot, "source_updated_at")
                ),
            }
        return state

    def _changed_source_ids(
        self,
        previous_state: dict[str, dict[str, object]],
        current_state: dict[str, dict[str, object]],
    ) -> list[str]:
        changed = []
        for source_id, current in current_state.items():
            previous = previous_state.get(source_id)
            if previous is None or previous.get("checksum") != current.get("checksum"):
                changed.append(source_id)
        return changed

    def record_update_if_changed(self, sync_results: list[object]) -> dict[str, object]:
        current_state = self._current_state(sync_results)
        if not current_state:
            return {"updated": False, "reason": "no_fetches"}

        latest = self._site_update_repository.latest()
        previous_state: dict[str, dict[str, object]] = {}
        if latest is not None and isinstance(latest.get("source_state"), dict):
            previous_state = latest["source_state"]

        changed_ids = self._changed_source_ids(previous_state, current_state)
        if not changed_ids:
            return {"updated": False, "reason": "no_changes"}

        source_names = {
            source.id: source.name for source in self._source_repository.list()
        }
        source_updated_values = [
            str(state["source_updated_at"])
            for state in current_state.values()
            if state.get("source_updated_at")
        ]
        export = self._export_service.create_daily_export("png")

        record = {
            "detected_at": utcnow().isoformat(),
            "source_updated_at": max(source_updated_values)
            if source_updated_values
            else None,
            "snapshot_date": export.get("snapshot_date"),
            "changed_sources": [
                {"id": source_id, "name": source_names.get(source_id, source_id)}
                for source_id in changed_ids
            ],
            "file_path": str(export["file_path"]),
            "file_name": Path(str(export["file_path"])).name,
            "source_state": {**previous_state, **current_state},
            "max_notification": {
                "sent": False,
                "reason": "pending",
                "queued_at": utcnow().isoformat(),
            },
        }
        state_key = hashlib.sha256(
            json.dumps(
                {
                    "previous_update_id": latest.get("id") if latest else None,
                    "source_state": record["source_state"],
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        created = self._site_update_repository.add_if_absent(record, state_key)
        if created is None:
            return {"updated": False, "reason": "already_recorded"}

        created["max_notification"] = self._notify_max(created)
        created = self._site_update_repository.update(int(created["id"]), created)
        logger.info(
            "site update recorded id=%s changed_sources=%s",
            created.get("id"),
            [item["id"] for item in record["changed_sources"]],
        )
        return {"updated": True, "record": self._public_record(created)}

    def _notify_max(self, record: dict[str, object]) -> dict[str, object]:
        settings = self._bot_settings_repository.get()
        # Событие обновления сайта записывается всегда; выключатель отвечает
        # только за рассылку отчёта в личные сообщения.
        if not settings.report_on_site_update:
            return {
                "sent": False,
                "reason": "site_update_reports_disabled",
                "user_ids": [],
                "file_path": record["file_path"],
                "queued_at": utcnow().isoformat(),
            }
        user_ids = self._report_recipients.resolve(settings)
        if not user_ids:
            return {
                "sent": False,
                "reason": "no_report_user_ids",
                "user_ids": [],
                "file_path": record["file_path"],
                "queued_at": utcnow().isoformat(),
            }

        updated_at_text = format_report_time(
            record.get("source_updated_at")
        ) or format_report_time(record.get("detected_at"))

        # Рассылаем ДВА отчёта: бюджет (PNG уже отрисован для истории) и платное
        # (рендерим здесь же). У каждого — своя ссылка в тексте сообщения.
        messages = [
            {
                "scope": "budget",
                "file_path": str(record["file_path"]),
                "caption": build_caption(
                    "Обновление сайта ПК",
                    updated_at_text,
                    stats_url_for_scope("budget"),
                ),
            }
        ]
        try:
            paid_export = self._export_service.create_daily_export("png", scope="paid")
            messages.append(
                {
                    "scope": "paid",
                    "file_path": str(paid_export["file_path"]),
                    "caption": build_caption(
                        "Обновление сайта ПК",
                        updated_at_text,
                        stats_url_for_scope("paid"),
                    ),
                }
            )
        except Exception as exc:
            logger.warning("paid stats export for MAX notification skipped: %s", exc)

        responses = [
            {
                "user_id": user_id,
                "scope": message["scope"],
                "response": self._max_client.send_file(
                    user_id, message["file_path"], message["caption"]
                ),
            }
            for user_id in user_ids
            for message in messages
        ]
        sent = bool(responses) and all(
            isinstance(item.get("response"), dict)
            and bool(item["response"].get("sent"))
            for item in responses
        )
        notification = {
            "sent": sent,
            "user_ids": user_ids,
            "file_path": record["file_path"],
            "sent_at": utcnow().isoformat(),
            "responses": responses,
        }
        logger.info(
            "MAX notification for site update sent=%s user_ids=%s file=%s",
            sent,
            user_ids,
            record["file_name"],
        )
        try:
            self._action_log_repository.add(
                {
                    "action": "bot_send",
                    "entity_type": "site_update",
                    "entity_id": None,
                    "summary": f"site update PNG (budget+paid) sent to {len(user_ids)} MAX user(s)",
                    "details_json": {
                        "user_ids": user_ids,
                        "file_path": record["file_path"],
                        "responses": responses,
                    },
                }
            )
        except Exception as exc:
            logger.warning("action log write skipped: %s", exc)
        return notification

    @staticmethod
    def _public_record(record: dict[str, object]) -> dict[str, object]:
        return {key: value for key, value in record.items() if key != "source_state"}

    def list_updates(self) -> list[dict[str, object]]:
        return [
            self._public_record(item) for item in self._site_update_repository.list()
        ]

    def download_png(self, update_id: int) -> dict[str, object]:
        """Скачивает изображение обновления сайта."""
        record = self._site_update_repository.get(update_id)
        if record is None:
            return {"error": "Обновление сайта не найдено"}
        file_path = Path(str(record["file_path"])).resolve()
        if not any(
            root == file_path or root in file_path.parents
            for root in self._allowed_roots
        ):
            logger.warning(
                "rejected site update download outside storage dir path=%s", file_path
            )
            return {"error": "Некорректный путь к файлу"}
        if not file_path.exists():
            return {"error": "Файл больше не существует"}
        return {
            "id": record["id"],
            "file_name": file_path.name,
            "format": "png",
            "content_base64": base64.b64encode(file_path.read_bytes()).decode("ascii"),
        }
