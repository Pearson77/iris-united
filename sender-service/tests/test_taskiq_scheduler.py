from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from src.config import Settings
from src.services.broadcast_scheduler import BroadcastScheduler
from src.taskiq_app import broker
from src.taskiq_app import scheduler as taskiq_scheduler


def _scheduler() -> BroadcastScheduler:
    return BroadcastScheduler(
        Settings(
            DATABASE_URL="sqlite+aiosqlite://",
            REDIS_URL="redis://redis:6379/1",
        )
    )


@pytest.mark.asyncio
async def test_enqueue_immediate_task_uses_taskiq_message_id() -> None:
    scheduler = _scheduler()
    with patch("src.tasks.dispatch_broadcast") as task:
        task.kiq = AsyncMock(return_value=SimpleNamespace(task_id="message-1"))
        task_id = await scheduler.enqueue(42)

    assert task_id == "taskiq-task:message-1"
    task.kiq.assert_awaited_once_with(42)


@pytest.mark.asyncio
async def test_enqueue_and_revoke_delayed_schedule() -> None:
    scheduler = _scheduler()
    eta = datetime(2035, 1, 1, 10, 0, tzinfo=UTC)
    with (
        patch("src.tasks.dispatch_broadcast") as task,
        patch("src.taskiq_app.schedule_source") as source,
    ):
        task.schedule_by_time = AsyncMock(
            return_value=SimpleNamespace(schedule_id="schedule-1")
        )
        source.delete_schedule = AsyncMock()

        task_id = await scheduler.enqueue(42, eta=eta)
        await scheduler.revoke(task_id)

    assert task_id == "taskiq-schedule:schedule-1"
    task.schedule_by_time.assert_awaited_once_with(source, eta, 42)
    source.delete_schedule.assert_awaited_once_with("schedule-1")


def test_scheduler_recognizes_only_taskiq_ids() -> None:
    assert BroadcastScheduler.owns("taskiq-task:message-1")
    assert BroadcastScheduler.owns("taskiq-schedule:schedule-1")
    assert not BroadcastScheduler.owns("legacy-task-id")


@pytest.mark.asyncio
async def test_taskiq_registers_and_discovers_recurrence_schedule() -> None:
    import src.tasks  # noqa: F401 - регистрирует задачи у broker

    assert broker.queue_name == "sender:tasks"
    assert broker.consumer_id == "0-0"
    assert set(broker.get_all_tasks()) == {
        "priem_sender.dispatch_broadcast",
        "priem_sender.process_recurrences",
        "priem_sender.sync_chats",
    }
    label_source = taskiq_scheduler.sources[0]
    await label_source.startup()
    schedules = await label_source.get_schedules()

    by_id = {schedule.schedule_id: schedule for schedule in schedules}
    assert set(by_id) == {"sender-process-recurrences", "sender-sync-chats"}
    assert (
        by_id["sender-process-recurrences"].task_name
        == "priem_sender.process_recurrences"
    )
    assert by_id["sender-sync-chats"].task_name == "priem_sender.sync_chats"
