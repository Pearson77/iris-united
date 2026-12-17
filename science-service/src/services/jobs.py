"""Очередь заданий воркеру поиска статей.

В портале задания шли через Redis/Asynq. Здесь -- таблица `search_jobs` в
своей схеме: заданий единицы в день, а отдельный брокер ради них не нужен.
API ставит задание, воркер (тот же образ, другая команда) забирает его
атомарным compare-and-set и пишет итог.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    JOB_FAILED,
    JOB_QUEUED,
    JOB_RUNNING,
    SearchJob,
    now_utc,
)


async def enqueue(
    session: AsyncSession,
    kind: str,
    params: dict[str, Any] | None = None,
    *,
    requested_by: int | None = None,
) -> SearchJob:
    """Ставит задание; такое же ещё не выполненное не дублируется."""
    params = params or {}
    pending = (
        await session.execute(
            select(SearchJob)
            .where(SearchJob.kind == kind, SearchJob.status.in_((JOB_QUEUED, JOB_RUNNING)))
            .order_by(SearchJob.id)
        )
    ).scalars().all()
    for job in pending:
        if (job.params or {}) == params:
            return job
    job = SearchJob(kind=kind, params=params, requested_by_profile_id=requested_by, status=JOB_QUEUED)
    session.add(job)
    await session.flush()
    return job


async def reap_stale(session: AsyncSession, stale_minutes: int) -> int:
    """Возвращает в очередь задания, брошенные упавшим воркером."""
    cutoff = now_utc() - timedelta(minutes=stale_minutes)
    result = await session.execute(
        update(SearchJob)
        .where(SearchJob.status == JOB_RUNNING, SearchJob.started_at < cutoff)
        .values(status=JOB_QUEUED, started_at=None)
    )
    return int(result.rowcount or 0)


async def claim_next(session: AsyncSession) -> SearchJob | None:
    candidates = (
        await session.execute(
            select(SearchJob.id).where(SearchJob.status == JOB_QUEUED).order_by(SearchJob.id).limit(5)
        )
    ).scalars().all()
    for job_id in candidates:
        claimed = await session.execute(
            update(SearchJob)
            .where(SearchJob.id == job_id, SearchJob.status == JOB_QUEUED)
            .values(status=JOB_RUNNING, started_at=now_utc())
        )
        if claimed.rowcount == 1:
            return await session.get(SearchJob, job_id, populate_existing=True)
    return None


async def last_job(session: AsyncSession, kind: str) -> SearchJob | None:
    return (
        await session.execute(
            select(SearchJob).where(SearchJob.kind == kind).order_by(SearchJob.created_at.desc(), SearchJob.id.desc()).limit(1)
        )
    ).scalar_one_or_none()


async def recent_jobs(session: AsyncSession, limit: int = 10) -> list[SearchJob]:
    return list(
        (
            await session.execute(
                select(SearchJob).order_by(SearchJob.created_at.desc(), SearchJob.id.desc()).limit(limit)
            )
        ).scalars()
    )


def mark_failed(job: SearchJob, error: str) -> None:
    job.status = JOB_FAILED
    job.error = error[:2000]
    job.finished_at = now_utc()


def created_after(job: SearchJob | None, moment: datetime) -> bool:
    from src.db.models import as_utc

    return job is not None and as_utc(job.created_at) >= moment
