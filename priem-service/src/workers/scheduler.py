from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timezone, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(slots=True)
class ScheduleDecision:
    should_sync: bool
    should_send_report: bool
    local_now: datetime
    reason: str


def parse_hhmm(value: str) -> time:
    hour, minute = value.split(":", 1)
    return time(hour=int(hour), minute=int(minute))


def localize(now: datetime, timezone_name: str) -> datetime:
    """Приводит время к настроенному часовому поясу."""
    try:
        tz = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        if timezone_name == "Europe/Moscow":
            tz = timezone(timedelta(hours=3))
        else:
            tz = timezone.utc
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc).astimezone(tz)
    return now.astimezone(tz)


def is_after_cutoff(now: datetime, cutoff: str, timezone_name: str) -> bool:
    current = localize(now, timezone_name)
    return current.time() >= parse_hhmm(cutoff)


def should_sync(
    last_sync_at: datetime | None, now: datetime, interval_seconds: int
) -> bool:
    if last_sync_at is None:
        return True
    return (now - last_sync_at).total_seconds() >= interval_seconds


def decide_schedule(
    *,
    last_sync_at: datetime | None,
    now: datetime,
    interval_seconds: int,
    final_snapshot_time: str,
    timezone_name: str,
) -> ScheduleDecision:
    """Определяет, какие плановые задачи нужно запустить."""
    local_now_dt = localize(now, timezone_name)
    return ScheduleDecision(
        should_sync=should_sync(last_sync_at, now, interval_seconds),
        should_send_report=is_after_cutoff(now, final_snapshot_time, timezone_name),
        local_now=local_now_dt,
        reason="ready",
    )
