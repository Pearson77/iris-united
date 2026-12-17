"""Publication search worker; daily discovery at noon Europe/Moscow."""

from __future__ import annotations

import asyncio
import logging
import signal
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select, text

from src.app_logger import get_app_logger
from src.config import Settings, get_settings
from src.core.database import Database
from src.db.models import (
    JOB_CROSSREF,
    JOB_CROSSREF_SEARCH,
    JOB_CYBERLENINKA,
    JOB_DONE,
    JOB_ENRICH,
    JOB_OPENALEX,
    JOB_ORCID,
    JOB_ORCID_ALL,
    SearchJob,
    now_utc,
)
from src.observability import setup_logging
from src.services import jobs as job_queue
from src.services.search import (
    auto_confirm_matched,
    load_staff,
    sync_all_orcids,
    sync_crossref,
    sync_name_source,
    sync_openalex,
    sync_orcid,
)
from src.services.sources import Sources
from src.services.users_client import UsersClient

logger = logging.getLogger(__name__)
MOSCOW = ZoneInfo("Europe/Moscow")


async def run_job(
    job: SearchJob,
    database: Database,
    sources: Sources,
    users: UsersClient,
    settings: Settings,
) -> dict:
    params = job.params or {}
    subdivision_ids = params.get("subdivision_ids")
    async with database.session() as session:
        if job.kind == JOB_OPENALEX:
            staff = await load_staff(session, users, subdivision_ids)
            result = (await sync_openalex(session, sources, staff, settings)).as_dict()
        elif job.kind == JOB_ORCID_ALL:
            staff = await load_staff(session, users, subdivision_ids)
            result = await sync_all_orcids(session, sources, staff)
        elif job.kind == JOB_ORCID:
            result = (
                await sync_orcid(
                    session,
                    sources,
                    int(params["profile_id"]),
                    str(params["orcid"]),
                    str(params.get("full_name") or ""),
                )
            ).as_dict()
        elif job.kind == JOB_CROSSREF:
            result = await sync_crossref(session, sources, str(params["doi"]))
        elif job.kind in (JOB_CROSSREF_SEARCH, JOB_CYBERLENINKA):
            staff = await load_staff(session, users, subdivision_ids)
            result = await sync_name_source(
                session,
                sources,
                staff,
                "crossref" if job.kind == JOB_CROSSREF_SEARCH else "cyberleninka",
            )
        elif job.kind == JOB_ENRICH:
            from src.services.enrichment import enrich_publication

            result = await enrich_publication(session, sources, params)
        else:
            raise ValueError(f"неизвестный вид задания: {job.kind}")
        if settings.auto_confirm and job.kind not in (JOB_CROSSREF, JOB_ENRICH):
            result["auto_confirmed"] = await auto_confirm_matched(session)
    return result


async def schedule_due(
    database: Database, settings: Settings, now: datetime | None = None
) -> list[str]:
    """Ставит плановые прогоны, если их время пришло и они ещё не стоят."""
    now = now or now_utc()
    local = now.astimezone(MOSCOW)
    queued: list[str] = []
    async with database.session() as session:
        if settings.schedule_hour < 0 or local.hour < settings.schedule_hour:
            return []
        # Serialize daily scheduling across worker processes; the transaction
        # lock is released on commit/rollback, including after a crash.
        if session.bind.dialect.name == "postgresql":
            await session.execute(text("SELECT pg_advisory_xact_lock(73429120)"))
        day = local.date().isoformat()
        for kind in (
            JOB_CYBERLENINKA,
            JOB_ORCID_ALL,
            JOB_CROSSREF_SEARCH,
            JOB_OPENALEX,
        ):
            previous = (
                await session.execute(
                    select(SearchJob.id)
                    .where(
                        SearchJob.kind == kind,
                        SearchJob.params["scheduled_date"].as_string() == day,
                    )
                    .limit(1)
                )
            ).first()
            if previous is not None:
                continue
            await job_queue.enqueue(session, kind, {"scheduled_date": day})
            queued.append(kind)
    return queued


async def process_one(
    database: Database, sources: Sources, users: UsersClient, settings: Settings
) -> bool:
    async with database.session() as session:
        await job_queue.reap_stale(session, settings.worker_stale_minutes)
        job = await job_queue.claim_next(session)
        if job is None:
            return False
        job_id = job.id
    logger.info("search job %s (%s) started", job_id, job.kind)
    try:
        result = await run_job(job, database, sources, users, settings)
    except Exception as exc:
        logger.exception("search job %s failed", job_id)
        async with database.session() as session:
            stored = await session.get(SearchJob, job_id)
            job_queue.mark_failed(stored, str(exc) or exc.__class__.__name__)
        return True
    async with database.session() as session:
        stored = await session.get(SearchJob, job_id)
        stored.status = JOB_DONE
        stored.result = result
        stored.finished_at = now_utc()
    logger.info("search job %s done: %s", job_id, result)
    get_app_logger().action(
        actor_type="system",
        actor_id=job.requested_by_profile_id,
        actor_name="science-worker",
        action="science_search_done",
        entity_type="science_search_job",
        entity_id=job_id,
        summary=f"Поиск статей ({job.kind}) завершён",
        details_json={"kind": job.kind, "result": result},
    )
    return True


async def main() -> None:
    setup_logging("science-worker")
    settings = get_settings()
    database = Database(settings.database_url)
    sources = Sources.from_settings(settings)
    users = UsersClient.from_settings(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # pragma: no cover -- Windows
            pass
    logger.info("science-worker ready")
    try:
        while not stop.is_set():
            try:
                await schedule_due(database, settings)
                busy = await process_one(database, sources, users, settings)
            except Exception:
                logger.exception("science-worker cycle failed")
                busy = False
            if not busy:
                try:
                    await asyncio.wait_for(
                        stop.wait(), timeout=settings.worker_poll_seconds
                    )
                except asyncio.TimeoutError:
                    pass
    finally:
        await sources.close()
        await users.close()
        get_app_logger().close()
        await database.dispose()


if __name__ == "__main__":
    asyncio.run(main())
