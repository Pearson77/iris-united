import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import workers.tasks  # noqa: F401 - регистрирует задачи у broker
from workers.taskiq_app import broker, scheduler


def test_taskiq_registers_all_priem_tasks() -> None:
    assert broker.queue_name == "priem:tasks"
    assert broker.consumer_id == "0-0"
    assert set(broker.get_all_tasks()) == {
        "priem.sync_all_sources",
        "priem.scheduled_daily_report",
        "priem.historical_baselines_count",
        "priem.scheduled_cycle",
    }


@pytest.mark.asyncio
async def test_taskiq_discovers_periodic_cycle() -> None:
    label_source = scheduler.sources[0]
    await label_source.startup()
    schedules = await label_source.get_schedules()

    assert len(schedules) == 1
    assert schedules[0].task_name == "priem.scheduled_cycle"
    assert schedules[0].schedule_id == "priem-scheduled-cycle"
