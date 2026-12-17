from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class BotSettings:
    enabled: bool = True
    schedule_enabled: bool = False
    schedule_time: str = "23:55"
    sync_interval_seconds: int | None = None
    report_format: str = "png"

    # Получатели отчётов задаются ролями системы: конкретные люди и их
    # MAX-идентификаторы живут в users-service и разворачиваются при отправке.
    report_role_ids: list[int] = field(default_factory=list)
    # Отчёт в личные сообщения после каждого обновления сайта приёмной комиссии.
    report_on_site_update: bool = True

    # Прямые MAX-идентификаторы получателей. В UI не выводятся: остались
    # запасным каналом на случай, когда роли ещё не выбраны или users-service
    # недоступен, и сохраняются как есть при сохранении настроек.
    report_user_ids: list[str] = field(default_factory=list)
    allowed_chat_ids: list[str] = field(default_factory=list)
    send_on_failed_sync: bool = False
    last_report_snapshot_date: str | None = None
