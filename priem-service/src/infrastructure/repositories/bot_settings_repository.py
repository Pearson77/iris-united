from __future__ import annotations

import json

from config import get_settings
from domain.bot_settings import BotSettings
from ..database.connection import session_scope


def _encode(settings: BotSettings) -> str:
    return json.dumps(
        {
            "enabled": settings.enabled,
            "schedule_enabled": settings.schedule_enabled,
            "schedule_time": settings.schedule_time,
            "sync_interval_seconds": settings.sync_interval_seconds,
            "report_format": settings.report_format,
            "report_role_ids": settings.report_role_ids,
            "report_on_site_update": settings.report_on_site_update,
            "report_user_ids": settings.report_user_ids,
            "allowed_chat_ids": settings.allowed_chat_ids,
            "send_on_failed_sync": settings.send_on_failed_sync,
            "last_report_snapshot_date": settings.last_report_snapshot_date,
        },
        ensure_ascii=False,
    )


def _decode(payload: str) -> BotSettings:
    data = json.loads(payload)
    return BotSettings(
        enabled=bool(data.get("enabled", True)),
        schedule_enabled=bool(data.get("schedule_enabled", False)),
        schedule_time=str(data.get("schedule_time", "23:55")),
        sync_interval_seconds=None
        if data.get("sync_interval_seconds") is None
        else int(data.get("sync_interval_seconds")),
        report_format=str(data.get("report_format", "png")),
        report_role_ids=[int(item) for item in (data.get("report_role_ids") or [])],
        # Настройки, сохранённые до появления флага, отчёты по обновлению сайта
        # уже слали — поэтому значение по умолчанию включённое.
        report_on_site_update=bool(data.get("report_on_site_update", True)),
        report_user_ids=list(data.get("report_user_ids") or []),
        allowed_chat_ids=list(data.get("allowed_chat_ids") or []),
        send_on_failed_sync=bool(data.get("send_on_failed_sync", False)),
        last_report_snapshot_date=data.get("last_report_snapshot_date"),
    )


class BotSettingsRepository:
    def get(self) -> BotSettings:
        with session_scope() as conn:
            row = conn.execute(
                "SELECT payload_json FROM bot_settings WHERE id = 1"
            ).fetchone()
        if row is None:
            settings = get_settings()
            return BotSettings(
                enabled=True,
                schedule_enabled=False,
                schedule_time=settings.final_snapshot_time,
                sync_interval_seconds=settings.sync_interval_seconds,
                report_format="png",
                report_role_ids=[],
                report_on_site_update=True,
                report_user_ids=settings.report_user_ids(),
                allowed_chat_ids=settings.allowed_chat_ids(),
                send_on_failed_sync=False,
                last_report_snapshot_date=None,
            )
        return _decode(row["payload_json"])

    def save(self, settings: BotSettings) -> BotSettings:
        with session_scope() as conn:
            conn.execute(
                """
                INSERT INTO bot_settings(id, payload_json)
                VALUES (1, ?)
                ON CONFLICT(id) DO UPDATE SET payload_json = excluded.payload_json
                """,
                (_encode(settings),),
            )
        return settings
