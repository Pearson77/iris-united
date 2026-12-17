"""Раздел для текущего пользователя: возможности и научные идентификаторы."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.app_logger import get_app_logger
from src.authorization import ScienceContext, require_own
from src.db.models import IDENTIFIER_FIELDS, JOB_ORCID, StaffIdentifiers
from src.dependencies import get_db_session, require_section_access
from src.routers.publications import dictionaries
from src.serialization import identifiers_dict
from src.services import jobs as job_queue
from src.services.text_utils import ORCID_RE

router = APIRouter(tags=["me"])


@router.get("/meta")
async def meta(context: ScienceContext = Depends(require_section_access)):
    """Что доступно пользователю в разделе. Фронтенд решает по этим флагам."""
    return {
        "can_manage_own": context.has_own,
        "can_view_all": context.can_view_all,
        "can_run_search": context.can_run_search,
        "can_confirm_found": context.confirmation_scope != "",
        "confirmation_scope": context.confirmation_scope,
        "view_scope": context.view_scope,
        "manage_scope": context.manage_scope,
        **dictionaries(),
    }


class IdentifiersIn(BaseModel):
    orcid: str = Field(default="", max_length=40)
    scopus_author_id: str = Field(default="", max_length=20)
    elibrary_author_id: str = Field(default="", max_length=20)
    wos_researcher_id: str = Field(default="", max_length=30)
    spin_code: str = Field(default="", max_length=20)
    rinc_id: str = Field(default="", max_length=20)
    google_scholar_id: str = Field(default="", max_length=30)
    zbmath_id: str = Field(default="", max_length=50)
    arxiv_id: str = Field(default="", max_length=50)
    researchgate_id: str = Field(default="", max_length=100)


@router.get("/identifiers/me")
async def my_identifiers(
    context: ScienceContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    require_own(context)
    return identifiers_dict(await session.get(StaffIdentifiers, context.actor_id))


@router.put("/identifiers/me")
async def save_my_identifiers(
    body: IdentifiersIn,
    context: ScienceContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    """Сохраняет научные ID; новый ORCID сразу запускает поиск своих статей."""
    require_own(context)
    values = {name: getattr(body, name).strip() for name in IDENTIFIER_FIELDS}
    orcid = values["orcid"].upper()
    for prefix in ("HTTPS://ORCID.ORG/", "HTTP://ORCID.ORG/"):
        orcid = orcid.removeprefix(prefix)
    if orcid and not ORCID_RE.match(orcid):
        raise HTTPException(status_code=400, detail="ORCID указывается в виде 0000-0000-0000-0000")
    values["orcid"] = orcid
    row = await session.get(StaffIdentifiers, context.actor_id)
    previous_orcid = row.orcid if row is not None else ""
    if row is None:
        row = StaffIdentifiers(profile_id=context.actor_id)
        session.add(row)
    for name, value in values.items():
        setattr(row, name, value)
    search_started = False
    if orcid and orcid != previous_orcid and context.can_run_search:
        await job_queue.enqueue(
            session,
            JOB_ORCID,
            {"profile_id": context.actor_id, "orcid": orcid, "full_name": context.display_name},
            requested_by=context.actor_id,
        )
        search_started = True
    await session.flush()
    get_app_logger().action(
        actor_type="user",
        actor_id=context.actor_id,
        actor_name=context.actor_name,
        action="science_identifiers_update",
        entity_type="science_identifiers",
        entity_id=context.actor_id,
        summary="Обновлены научные идентификаторы",
        details_json={"fields": [name for name, value in values.items() if value]},
    )
    return {**identifiers_dict(row), "search_started": search_started}
