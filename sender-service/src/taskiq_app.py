from __future__ import annotations

from taskiq import TaskiqScheduler
from taskiq.schedule_sources import LabelScheduleSource
from taskiq_redis import ListRedisScheduleSource, RedisStreamBroker

from src.config import get_settings
from src.observability import setup_logging

settings = get_settings()

broker = RedisStreamBroker(
    url=settings.taskiq_broker_url,
    queue_name="sender:tasks",
    consumer_group_name="sender-workers",
    consumer_id="0-0",
    idle_timeout=7_200_000,
)
schedule_source = ListRedisScheduleSource(
    settings.taskiq_schedule_source_url,
    prefix="sender:schedules",
)
scheduler = TaskiqScheduler(
    broker=broker,
    sources=[LabelScheduleSource(broker), schedule_source],
)

setup_logging("sender-service")
