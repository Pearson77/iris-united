"""«Найденные статьи»: свои у сотрудника, все в своей области у руководства.

Подтверждённая находка уходит из списка и становится статьёй в «Моих
статьях» сотрудника и во «Всех статьях»; отклонённая -- просто уходит.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.app_logger import get_app_logger
from src.authorization import SCOPE_GLOBAL, SCOPE_UNIT, ScienceContext
from src.db.models import FOUND_PENDING, FOUND_STATUSES, FoundPublication
from src.dependencies import get_db_session, get_users_client, require_section_access
from src.matching.fuzzy import MIN_CONFIDENCE
from src.serialization import found_dict, publication_dict
from src.services.found import CONFIDENCE_BANDS, confirm_item, list_found, reject_item
from src.services.scope import allows, profiles_in_scope
from src.services.text_utils import DOI_RE, clean_doi, sanitize_title

router = APIRouter(prefix="/found", tags=["found"])


async def _scopes(request: Request, context: ScienceContext) -> tuple[set[int] | None, set[int] | None]:
    """Кого видно и за кого можно решать. Сотруднику -- только он сам."""
    users = get_users_client(request)
    if context.view_scope in (SCOPE_UNIT, SCOPE_GLOBAL):
        view_ids = await profiles_in_scope(context, context.view_scope, users)
    else:
        view_ids = {context.actor_id} if context.actor_id is not None else set()
    if context.manage_scope in (SCOPE_UNIT, SCOPE_GLOBAL):
        manage_ids = (
            view_ids
            if context.manage_scope == context.view_scope and (context.manage_scope != SCOPE_UNIT or context.confirmation_subdivision_ids == context.subdivision_ids)
            else await profiles_in_scope(context, context.manage_scope, users, for_management=True)
        )
    else:
        manage_ids = {context.actor_id} if context.actor_id is not None else set()
    return view_ids, manage_ids


async def _confirmation_ids(request: Request, context: ScienceContext) -> set[int] | None:
    return await profiles_in_scope(context, context.confirmation_scope, get_users_client(request), for_management=True)


@router.get("")
async def found_list(
    request: Request,
    status_filter: str = Query(default=FOUND_PENDING, alias="status"),
    search: str = Query(default="", max_length=400),
    confidence: str = Query(default=""),
    mine: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    context: ScienceContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    # 'ALL' -- все находки (для «Недавних находок» и истории решений).
    if status_filter == "ALL":
        status_filter = ""
    if status_filter and status_filter not in FOUND_STATUSES:
        raise HTTPException(status_code=400, detail="Неизвестный статус")
    if confidence and confidence not in CONFIDENCE_BANDS:
        raise HTTPException(status_code=400, detail="Проверьте фильтры поиска")
    view_ids, manage_ids = await _scopes(request, context)
    confirm_ids = await _confirmation_ids(request, context)
    if mine:
        # Только свои находки -- и у руководства (счётчик на «Моих статьях»).
        view_ids = {context.actor_id} if context.actor_id is not None else set()
    items, total = await list_found(
        session,
        profile_ids=view_ids,
        status=status_filter or None,
        search=search,
        confidence=confidence,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    return {
        "items": [
            found_dict(i, can_decide=i.status == FOUND_PENDING and allows(manage_ids, i.profile_id), can_confirm=i.status == FOUND_PENDING and allows(confirm_ids, i.profile_id))
            for i in items
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


async def _decidable(
    session: AsyncSession, request: Request, context: ScienceContext, found_id: int, *, action: str = "edit"
) -> FoundPublication:
    item = await session.get(FoundPublication, found_id)
    view_ids, manage_ids = await _scopes(request, context)
    if item is None or item.confidence_score < MIN_CONFIDENCE or not allows(view_ids, item.profile_id):
        raise HTTPException(status_code=404, detail="Найденная статья не найдена")
    action_ids = await _confirmation_ids(request, context) if action == "confirm" else manage_ids
    if not allows(action_ids, item.profile_id):
        raise HTTPException(status_code=403, detail="Подтвердить статью может заведующий кафедрой, дирекция или администратор" if action == "confirm" else "Изменять эту находку вы не можете")
    if item.status != FOUND_PENDING:
        raise HTTPException(status_code=409, detail="По этой статье уже принято решение")
    return item


def _audit(context: ScienceContext, action: str, item: FoundPublication, summary: str) -> None:
    get_app_logger().action(
        actor_type="user",
        actor_id=context.actor_id,
        actor_name=context.actor_name,
        action=action,
        entity_type="science_found",
        entity_id=item.id,
        summary=summary,
        details_json={
            "found_id": item.id,
            "profile_id": item.profile_id,
            "doi": item.doi,
            "publication_id": item.publication_id,
        },
    )


@router.post("/{found_id}/confirm")
async def confirm(
    found_id: int,
    request: Request,
    context: ScienceContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    item = await _decidable(session, request, context, found_id, action="confirm")
    publication = await confirm_item(session, found_id, decided_by=context.actor_id)
    if publication is None:
        raise HTTPException(status_code=409, detail="По этой статье уже принято решение")
    await session.refresh(item)
    _audit(context, "science_found_confirm", item, f"Подтверждена статья «{item.title[:120]}» ({item.full_name})")
    return {"found": found_dict(item), "publication": publication_dict(publication)}


@router.post("/{found_id}/reject")
async def reject(
    found_id: int,
    request: Request,
    context: ScienceContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    item = await _decidable(session, request, context, found_id)
    if not await reject_item(session, found_id, decided_by=context.actor_id):
        raise HTTPException(status_code=409, detail="По этой статье уже принято решение")
    await session.refresh(item)
    _audit(context, "science_found_reject", item, f"Отклонена статья «{item.title[:120]}» ({item.full_name})")
    return {"found": found_dict(item)}


class FoundUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=2000)
    authors: str = Field(default="", max_length=5000)
    doi: str = Field(default="", max_length=200)
    journal: str = Field(default="", max_length=500)
    year: int | None = Field(default=None, ge=1900, le=2100)


@router.put("/{found_id}")
async def update_found(
    found_id: int,
    body: FoundUpdate,
    request: Request,
    context: ScienceContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    """Исправить данные находки до подтверждения (как «Исправить» в портале)."""
    item = await _decidable(session, request, context, found_id)
    doi = clean_doi(body.doi)
    if doi and not DOI_RE.match(doi):
        raise HTTPException(status_code=400, detail="Укажите DOI в виде 10.1234/название")
    item.title = sanitize_title(body.title)
    item.authors = body.authors.strip()
    item.doi = doi
    raw = dict(item.raw_data or {})
    raw.pop("journal_title", None)
    raw["journal"] = body.journal.strip()
    raw.pop("publication_year", None)
    if body.year is not None:
        raw["year"] = body.year
    else:
        raw.pop("year", None)
    item.raw_data = raw
    await session.flush()
    _audit(context, "science_found_update", item, f"Исправлена найденная статья «{item.title[:120]}»")
    confirm_ids = await _confirmation_ids(request, context)
    return {"found": found_dict(item, can_decide=True, can_confirm=allows(confirm_ids, item.profile_id))}


class BulkDecision(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=200)
    action: Literal["confirm", "reject"]


@router.post("/bulk")
async def bulk(
    body: BulkDecision,
    request: Request,
    context: ScienceContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    """Групповое подтверждение или отклонение выбранных находок."""
    view_ids, manage_ids = await _scopes(request, context)
    decision_ids = await _confirmation_ids(request, context) if body.action == "confirm" else manage_ids
    done: list[int] = []
    skipped: list[int] = []
    for found_id in dict.fromkeys(body.ids):
        item = await session.get(FoundPublication, found_id)
        if (
            item is None
            or item.confidence_score < MIN_CONFIDENCE
            or item.status != FOUND_PENDING
            or not allows(view_ids, item.profile_id)
            or not allows(decision_ids, item.profile_id)
        ):
            skipped.append(found_id)
            continue
        if body.action == "confirm":
            ok = await confirm_item(session, found_id, decided_by=context.actor_id) is not None
        else:
            ok = await reject_item(session, found_id, decided_by=context.actor_id)
        if ok:
            done.append(found_id)
            await session.refresh(item)
            _audit(
                context,
                "science_found_confirm" if body.action == "confirm" else "science_found_reject",
                item,
                ("Подтверждена" if body.action == "confirm" else "Отклонена") + f" статья «{item.title[:120]}»",
            )
        else:
            skipped.append(found_id)
    return {"done": done, "skipped": skipped}
