from __future__ import annotations

from taskiq import TaskiqScheduler
from taskiq.schedule_sources import LabelScheduleSource
from taskiq_redis import ListRedisScheduleSource, RedisStreamBroker

from config import get_settings
from observability import setup_logging

settings = get_settings()

# Redis Streams подтверждает обработанные сообщения и возвращает незавершённые
# задачи другому воркеру после аварийного завершения процесса.
broker = RedisStreamBroker(
    url=settings.taskiq_broker_url,
    queue_name="priem:tasks",
    consumer_group_name="priem-workers",
    consumer_id="0-0",
    idle_timeout=7_200_000,
)
schedule_source = ListRedisScheduleSource(
    settings.taskiq_schedule_source_url,
    prefix="priem:schedules",
)
scheduler = TaskiqScheduler(
    broker=broker,
    sources=[LabelScheduleSource(broker), schedule_source],
)

setup_logging("priem-service")
