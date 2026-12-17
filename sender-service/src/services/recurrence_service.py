from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import BroadcastRecurrence
from src.repositories.broadcast_recurrence_repository import (
    BroadcastRecurrenceRepository,
)
from src.repositories.broadcast_repository import BroadcastRepository
from src.repositories.employee_repository import EmployeeRepository
from src.services.files_client import FilesClient
from src.services.broadcast_scheduler import BroadcastScheduler
from src.services.broadcast_service import BroadcastService
from src.services.channels import ChannelRegistry
from src.services.max_client import MaxClient
from src.services.users_client import UsersClient
from src.services.email_outbox import has_email_actor

logger = logging.getLogger(__name__)

_VALID_FREQUENCIES = {"daily", "weekly"}
DEFAULT_TIMEZONE = "Europe/Moscow"


def _parse_run_time(run_time: str) -> tuple[int, int]:
    parts = (run_time or "").split(":")
    if len(parts) != 2:
        raise ValueError("Время запуска должно быть в формате ЧЧ:ММ")
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise ValueError("Время запуска должно быть в формате ЧЧ:ММ") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("Указано некорректное время запуска")
    return hour, minute


def _normalize_days_of_week(days: list[int] | None) -> list[int]:
    normalized = sorted({int(d) for d in (days or [])})
    if any(d < 0 or d > 6 for d in normalized):
        raise ValueError(
            "Дни недели задаются числами от 0 (понедельник) до 6 (воскресенье)"
        )
    return normalized


def compute_next_run(
    frequency: str,
    run_time: str,
    days_of_week: list[int] | None,
    *,
    after: datetime,
    tz_name: str = DEFAULT_TIMEZONE,
) -> datetime | None:
    hour, minute = _parse_run_time(run_time)
    tz = ZoneInfo(tz_name)
    if after.tzinfo is None:
        after = after.replace(tzinfo=UTC)
    after_local = after.astimezone(tz)

    if frequency == "daily":
        candidate = after_local.replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        if candidate <= after_local:
            candidate += timedelta(days=1)
        return candidate.astimezone(UTC)

    if frequency == "weekly":
        days = _normalize_days_of_week(days_of_week)
        if not days:
            return None
        for offset in range(0, 8):
            day = after_local + timedelta(days=offset)
            if day.weekday() in days:
                candidate = day.replace(
                    hour=hour, minute=minute, second=0, microsecond=0
                )
                if candidate > after_local:
                    return candidate.astimezone(UTC)
        return None

    raise ValueError(f"Неизвестная периодичность: {frequency}")


def _occurrence_title(base_title: str, when: datetime, tz_name: str) -> str:
    stamp = when.astimezone(ZoneInfo(tz_name)).strftime("%d.%m %H:%M")
    base = (base_title or "").strip()
    return f"{base} — {stamp}" if base else f"Рассылка по расписанию — {stamp}"


class RecurrenceService:
    def __init__(
        self,
        recurrence_repo: BroadcastRecurrenceRepository,
        broadcast_service: BroadcastService | None = None,
    ) -> None:
        self.recurrence_repo = recurrence_repo
        self.broadcast_service = broadcast_service

    @staticmethod
    def _validate(
        frequency: str, run_time: str, days_of_week: list[int] | None
    ) -> list[int]:
        if frequency not in _VALID_FREQUENCIES:
            raise ValueError("Периодичность должна быть «ежедневно» или «еженедельно»")
        _parse_run_time(run_time)
        days = _normalize_days_of_week(days_of_week)
        if frequency == "weekly" and not days:
            raise ValueError(
                "Для еженедельного расписания выберите хотя бы один день недели"
            )
        return days

    @staticmethod
    def serialize(recurrence: BroadcastRecurrence) -> dict[str, Any]:
        template = recurrence.broadcast
        return {
            "id": recurrence.id,
            "broadcast_id": recurrence.broadcast_id,
            "broadcast_title": (template.title if template else "") or "",
            "frequency": recurrence.frequency,
            "run_time": recurrence.run_time,
            "days_of_week": list(recurrence.days_of_week or []),
            "timezone": recurrence.timezone,
            "is_active": recurrence.is_active,
            "created_by": recurrence.created_by,
            "created_by_id": recurrence.created_by_id,
            "author_subdivision_name": (
                template.author_subdivision_name if template else ""
            )
            or "",
            "next_run_at": recurrence.next_run_at.isoformat()
            if recurrence.next_run_at
            else None,
            "last_run_at": recurrence.last_run_at.isoformat()
            if recurrence.last_run_at
            else None,
        }

    async def get(self, recurrence_id: int) -> dict[str, Any] | None:
        recurrence = await self.recurrence_repo.get_by_id(recurrence_id)
        return self.serialize(recurrence) if recurrence else None

    async def list(
        self,
        *,
        author_id: int | None = None,
        is_active: bool | None = None,
        scope_author_id: int | None = None,
        scope_subdivision_ids: set[int] | None = None,
    ) -> list[dict[str, Any]]:
        recurrences = await self.recurrence_repo.list_all(
            author_id=author_id,
            is_active=is_active,
            scope_author_id=scope_author_id,
            scope_subdivision_ids=scope_subdivision_ids,
        )
        return [self.serialize(r) for r in recurrences]

    async def create(
        self,
        *,
        broadcast_id: int,
        frequency: str,
        run_time: str,
        days_of_week: list[int] | None = None,
        is_active: bool = True,
        timezone: str = DEFAULT_TIMEZONE,
        created_by: str = "",
        created_by_id: int | None = None,
    ) -> dict[str, Any]:
        days = self._validate(frequency, run_time, days_of_week)
        source = await BroadcastRepository(self.recurrence_repo.session).get_by_id(broadcast_id)
        allow_email = bool(source and source.email_enabled and has_email_actor(created_by_id))
        next_run = (
            compute_next_run(
                frequency, run_time, days, after=datetime.now(UTC), tz_name=timezone
            )
            if is_active
            else None
        )
        recurrence = await self.recurrence_repo.create(
            broadcast_id=broadcast_id,
            frequency=frequency,
            run_time=run_time,
            days_of_week=days,
            timezone=timezone,
            is_active=is_active,
            next_run_at=next_run,
            created_by=created_by,
            created_by_id=created_by_id,
            email_enabled=allow_email,
            email_actor_id=created_by_id if allow_email else None,
        )
        await self.recurrence_repo.session.commit()
        reloaded = await self.recurrence_repo.get_by_id(recurrence.id)
        return self.serialize(reloaded) if reloaded else self.serialize(recurrence)

    async def update(
        self,
        recurrence_id: int,
        *,
        frequency: str,
        run_time: str,
        days_of_week: list[int] | None = None,
        is_active: bool = True,
        timezone: str = DEFAULT_TIMEZONE,
        actor_id: int | None = None,
    ) -> dict[str, Any]:
        recurrence = await self.recurrence_repo.get_by_id(recurrence_id)
        if not recurrence:
            return {"error": "Расписание не найдено"}
        if not has_email_actor(actor_id):
            recurrence.email_enabled, recurrence.email_actor_id = False, None
        elif recurrence.email_enabled:
            recurrence.email_actor_id = actor_id
        days = self._validate(frequency, run_time, days_of_week)
        next_run = (
            compute_next_run(
                frequency, run_time, days, after=datetime.now(UTC), tz_name=timezone
            )
            if is_active
            else None
        )
        await self.recurrence_repo.update(
            recurrence,
            frequency=frequency,
            run_time=run_time,
            days_of_week=days,
            timezone=timezone,
            is_active=is_active,
            next_run_at=next_run,
        )
        await self.recurrence_repo.session.commit()
        reloaded = await self.recurrence_repo.get_by_id(recurrence_id)
        return self.serialize(reloaded) if reloaded else self.serialize(recurrence)

    async def set_active(self, recurrence_id: int, is_active: bool, *, actor_id: int | None = None) -> dict[str, Any]:
        recurrence = await self.recurrence_repo.get_by_id(recurrence_id)
        if not recurrence:
            return {"error": "Расписание не найдено"}
        if not has_email_actor(actor_id):
            recurrence.email_enabled, recurrence.email_actor_id = False, None
        elif recurrence.email_enabled:
            recurrence.email_actor_id = actor_id
        next_run = (
            compute_next_run(
                recurrence.frequency,
                recurrence.run_time,
                recurrence.days_of_week,
                after=datetime.now(UTC),
                tz_name=recurrence.timezone,
            )
            if is_active
            else None
        )
        await self.recurrence_repo.update(
            recurrence, is_active=is_active, next_run_at=next_run
        )
        await self.recurrence_repo.session.commit()
        reloaded = await self.recurrence_repo.get_by_id(recurrence_id)
        return self.serialize(reloaded) if reloaded else self.serialize(recurrence)

    async def delete(self, recurrence_id: int) -> dict[str, Any]:
        recurrence = await self.recurrence_repo.get_by_id(recurrence_id)
        if not recurrence:
            return {"error": "Расписание не найдено"}
        await self.recurrence_repo.delete(recurrence)
        await self.recurrence_repo.session.commit()
        return {"id": recurrence_id, "deleted": True}

    async def process_due(self, now: datetime) -> dict[str, Any]:
        if self.broadcast_service is None:
            raise RuntimeError("process_due requires a broadcast_service")

        due = await self.recurrence_repo.list_due(now)
        dispatched = 0
        failed = 0
        for recurrence in due:
            next_run = compute_next_run(
                recurrence.frequency,
                recurrence.run_time,
                recurrence.days_of_week,
                after=now,
                tz_name=recurrence.timezone,
            )
            base_title = recurrence.broadcast.title if recurrence.broadcast else ""
            try:
                dup = await self.broadcast_service.duplicate(
                    recurrence.broadcast_id, created_by="scheduler"
                )
                if "error" in dup:
                    raise RuntimeError(str(dup["error"]))
                copy_id = int(dup["id"])
                copy = await self.broadcast_service.broadcast_repo.get_by_id(copy_id)
                if copy is not None:
                    await self.broadcast_service.broadcast_repo.update(
                        copy,
                        title=_occurrence_title(base_title, now, recurrence.timezone),
                        recurrence_id=recurrence.id,
                        email_enabled=bool(copy.email_enabled and recurrence.email_enabled and has_email_actor(recurrence.email_actor_id)),
                        email_actor_id=recurrence.email_actor_id if copy.email_enabled and recurrence.email_enabled and has_email_actor(recurrence.email_actor_id) else None,
                    )
                    await self.broadcast_service.broadcast_repo.session.commit()
                if copy is not None and copy.email_enabled:
                    await self.broadcast_service.queue_send(copy_id, actor_id=recurrence.email_actor_id)
                else:
                    await self.broadcast_service.queue_send(copy_id)
                await self.recurrence_repo.update(
                    recurrence,
                    last_run_at=now,
                    last_broadcast_id=copy_id,
                    next_run_at=next_run,
                )
                await self.recurrence_repo.session.commit()
                dispatched += 1
            except Exception:  # pragma: no cover
                logger.exception(
                    "Failed to dispatch recurring broadcast %s", recurrence.id
                )
                await self.recurrence_repo.update(recurrence, next_run_at=next_run)
                await self.recurrence_repo.session.commit()
                failed += 1

        return {"due": len(due), "dispatched": dispatched, "failed": failed}


async def process_recurrences(
    db: AsyncSession,
    client: MaxClient,
    files_client: FilesClient | None = None,
    now: datetime | None = None,
    channels: ChannelRegistry | None = None,
) -> dict[str, Any]:
    from src.config import get_settings

    now = now or datetime.now(UTC)
    settings = get_settings()
    users_client = UsersClient.from_settings(settings)
    broadcast_service = BroadcastService(
        BroadcastRepository(db),
        EmployeeRepository(db),
        client,
        files_client,
        scheduler=BroadcastScheduler(settings),
        users_client=users_client,
        channels=channels,
    )
    service = RecurrenceService(BroadcastRecurrenceRepository(db), broadcast_service)
    try:
        return await service.process_due(now)
    finally:
        await users_client.close()
