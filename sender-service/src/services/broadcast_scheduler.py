from __future__ import annotations

from datetime import UTC, datetime

from src.config import Settings

TASK_PREFIX = "taskiq-task:"
SCHEDULE_PREFIX = "taskiq-schedule:"


class BroadcastScheduler:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def configured(self) -> bool:
        return bool(self.settings.taskiq_broker_url)

    @staticmethod
    def owns(task_id: str | None) -> bool:
        return bool(
            task_id
            and task_id.startswith((TASK_PREFIX, SCHEDULE_PREFIX))
        )

    async def enqueue(
        self, broadcast_id: int, *, eta: datetime | None = None
    ) -> str:
        """Ставит задачу в очередь."""
        from src.taskiq_app import schedule_source
        from src.tasks import dispatch_broadcast

        if eta is not None and eta.tzinfo is None:
            eta = eta.replace(tzinfo=UTC)
        if eta is not None:
            result = await dispatch_broadcast.schedule_by_time(
                schedule_source, eta, broadcast_id
            )
            return f"{SCHEDULE_PREFIX}{result.schedule_id}"
        result = await dispatch_broadcast.kiq(broadcast_id)
        return f"{TASK_PREFIX}{result.task_id}"

    async def revoke(self, task_id: str | None) -> None:
        """Удаляет ещё не опубликованное расписание TaskIQ.

        Уже опубликованные сообщения останавливаются статусом рассылки в БД:
        задача проверяет его под блокировкой перед первой отправкой.
        """
        if not task_id or not task_id.startswith(SCHEDULE_PREFIX):
            return
        from src.taskiq_app import schedule_source

        await schedule_source.delete_schedule(task_id.removeprefix(SCHEDULE_PREFIX))
