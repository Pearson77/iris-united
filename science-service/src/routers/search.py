"""«Поиск статей»: источники, запуск воркера, недавние находки.

Перенос страницы «Источники и идентификаторы» портала и ручки
`POST /sync/trigger/:source`. Запускают поиск руководство подразделений и
дирекция; руководитель подразделения ищет по своим сотрудникам, дирекция --
по институту.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.app_logger import get_app_logger
from src.authorization import SCOPE_UNIT, ScienceContext, require_search
from src.db.models import (
    JOB_CROSSREF,
    JOB_CROSSREF_SEARCH,
    JOB_CYBERLENINKA,
    JOB_DONE,
    JOB_OPENALEX,
    JOB_ORCID_ALL,
    Publication,
    PublicationAuthor,
    SearchJob,
    StaffIdentifiers,
)
from src.dependencies import get_db_session, get_users_client, require_section_access
from src.serialization import found_dict, identifiers_dict, job_dict
from src.services import jobs as job_queue
from src.services.found import list_found
from src.services.scope import profiles_in_scope
from src.services.text_utils import DOI_RE, clean_doi

router = APIRouter(prefix="/search", tags=["search"])

SOURCES = (
    {"id": "openalex", "name": "OpenAlex", "description": "Поиск по ФИО сотрудников и транслитерации.", "paid": False, "needs_id": False},
    {"id": "crossref", "name": "CrossRef", "description": "Поиск по ФИО сотрудников; дополнение данных по DOI.", "paid": False, "needs_id": False},
    {"id": "orcid", "name": "ORCID", "description": "Поиск только по сохранённым ORCID сотрудников.", "paid": False, "needs_id": False},
    {"id": "cyberleninka", "name": "CyberLeninka", "description": "Поиск русскоязычных публикаций по ФИО и инициалам.", "paid": False, "needs_id": False},
)
_OWN_ID_FIELD = {"orcid": "orcid"}


@router.get("/status")
async def search_status(
    request: Request,
    context: ScienceContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    require_search(context)
    scope_ids = await profiles_in_scope(context, context.manage_scope, get_users_client(request))
    own = identifiers_dict(await session.get(StaffIdentifiers, context.actor_id))

    orcid_query = select(func.count()).select_from(StaffIdentifiers).where(StaffIdentifiers.orcid != "")
    if scope_ids is not None:
        orcid_query = orcid_query.where(StaffIdentifiers.profile_id.in_(scope_ids or {-1}))
    staff_with_orcid = int((await session.execute(orcid_query)).scalar_one())
    staff_total = None if scope_ids is None else len(scope_ids)

    pubs = select(Publication.id, Publication.doi)
    if scope_ids is not None:
        pubs = pubs.where(
            Publication.id.in_(
                select(PublicationAuthor.publication_id).where(PublicationAuthor.profile_id.in_(scope_ids or {-1}))
            )
        )
    rows = (await session.execute(pubs)).all()
    doi_coverage = round(100 * sum(1 for r in rows if r.doi) / len(rows)) if rows else None

    sources = []
    for src in SOURCES:
        own_value = own.get(_OWN_ID_FIELD.get(src["id"], ""), "") if src["needs_id"] else ""
        if not src["needs_id"]:
            state = "connected"
        elif src["id"] == "orcid":
            state = "connected" if (own_value or staff_with_orcid) else "not-set"
        else:
            state = "connected" if own_value else "not-set"
        sources.append({**src, "status": state, "identifier": own_value or None})

    recent, _ = await list_found(session, profile_ids=scope_ids, status=None, limit=5)
    jobs = await job_queue.recent_jobs(session, 5)
    last_done = (
        await session.execute(
            select(SearchJob)
            .where(SearchJob.status == JOB_DONE, SearchJob.finished_at.is_not(None))
            .order_by(SearchJob.finished_at.desc(), SearchJob.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return {
        "sources": sources,
        "staff_with_orcid": staff_with_orcid,
        "staff_total": staff_total,
        "doi_coverage_pct": doi_coverage,
        "last_sync_at": last_done.finished_at.isoformat() if last_done and last_done.finished_at else None,
        "recent": [found_dict(i) for i in recent],
        "jobs": [job_dict(j) for j in jobs],
        "scope": context.manage_scope,
    }


class RunSearch(BaseModel):
    source: Literal["openalex", "orcid", "crossref", "cyberleninka"]
    doi: str = Field(default="", max_length=240)


@router.post("/run", status_code=status.HTTP_202_ACCEPTED)
async def run_search(
    body: RunSearch,
    context: ScienceContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    require_search(context)
    # Руководитель подразделения ищет по своим сотрудникам: та же область
    # `unit`, что и у его прав; дирекция -- по всему институту.
    params: dict = {}
    if context.manage_scope == SCOPE_UNIT:
        params["subdivision_ids"] = sorted(context.subdivision_ids)
    if body.source == "openalex":
        job = await job_queue.enqueue(session, JOB_OPENALEX, params, requested_by=context.actor_id)
    elif body.source == "orcid":
        job = await job_queue.enqueue(session, JOB_ORCID_ALL, params, requested_by=context.actor_id)
    elif body.source == "cyberleninka":
        job = await job_queue.enqueue(session, JOB_CYBERLENINKA, params, requested_by=context.actor_id)
    elif not body.doi.strip():
        job = await job_queue.enqueue(session, JOB_CROSSREF_SEARCH, params, requested_by=context.actor_id)
    else:
        doi = clean_doi(body.doi)
        if not DOI_RE.match(doi):
            raise HTTPException(status_code=400, detail="Укажите DOI в виде 10.1234/название или ссылку https://doi.org/…")
        job = await job_queue.enqueue(session, JOB_CROSSREF, {"doi": doi}, requested_by=context.actor_id)
    await session.flush()
    get_app_logger().action(
        actor_type="user",
        actor_id=context.actor_id,
        actor_name=context.actor_name,
        action="science_search_run",
        entity_type="science_search_job",
        entity_id=job.id,
        summary=f"Запущен поиск статей: {body.source}",
        details_json={"source": body.source, "job_id": job.id, **params},
    )
    return {"status": "enqueued", "job": job_dict(job), "source": body.source}
