"""Статьи: «Мои статьи», «Все статьи», добавление статьи."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.app_logger import get_app_logger
from src.authorization import (
    SCOPE_GLOBAL,
    SCOPE_OWN,
    SCOPE_UNIT,
    ScienceContext,
    require_own,
    require_view_all,
)
from src.db.models import (
    INDEXING_DATABASES,
    JOB_CROSSREF,
    JOB_ENRICH,
    PUBLICATION_TYPES,
    SOURCE_MANUAL,
    Publication,
    PublicationAuthor,
)
from src.dependencies import get_db_session, get_users_client, require_section_access
from src.serialization import publication_dict
from src.services import jobs as job_queue
from src.services.materialize import ensure_author, find_existing_publication
from src.services.scope import allows, profiles_in_scope
from src.services.text_utils import DOI_RE, author_count_of, clean_doi, sanitize_title
from src.services.users_client import UsersServiceError

router = APIRouter(prefix="/publications", tags=["publications"])

PAGE_SIZE_MAX = 100


def _filtered(
    query,
    *,
    search: str,
    year_from: int | None,
    year_to: int | None,
    publication_type: str,
    database: str,
    author_profile_id: int | None,
):
    if search.strip():
        like = f"%{search.strip()}%"
        query = query.where(
            or_(
                Publication.title.ilike(like),
                Publication.authors.ilike(like),
                Publication.doi.ilike(like),
                Publication.journal.ilike(like),
            )
        )
    if year_from is not None:
        query = query.where(Publication.year >= year_from)
    if year_to is not None:
        query = query.where(Publication.year <= year_to)
    if publication_type:
        query = query.where(Publication.publication_type == publication_type)
    if database:
        query = query.where(cast(Publication.indexing, String).like(f'%"{database}"%'))
    if author_profile_id is not None:
        query = query.where(
            Publication.id.in_(
                select(PublicationAuthor.publication_id).where(
                    PublicationAuthor.profile_id == author_profile_id
                )
            )
        )
    return query


async def _page(session: AsyncSession, query, page: int, page_size: int) -> tuple[list[Publication], int]:
    total = (await session.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    # От новых к старым: год публикации, затем момент добавления.
    rows = (
        await session.execute(
            query.order_by(
                Publication.year.is_(None),
                Publication.year.desc(),
                Publication.created_at.desc(),
                Publication.id.desc(),
            )
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).scalars().all()
    return list(rows), int(total)


def _can_delete(context: ScienceContext, pub: Publication, manage_ids: set[int] | None) -> bool:
    """Автор -- всегда (своё авторство); руководство -- если все авторы в его области."""
    authors = {link.profile_id for link in pub.authors_links}
    if context.actor_id in authors:
        return True
    if context.manage_scope not in (SCOPE_UNIT, SCOPE_GLOBAL):
        return False
    if manage_ids is None:
        return True
    return bool(authors) and all(allows(manage_ids, pid) for pid in authors)


@router.get("/mine")
async def my_publications(
    search: str = Query(default="", max_length=400),
    year_from: int | None = Query(default=None, ge=1900, le=2100),
    year_to: int | None = Query(default=None, ge=1900, le=2100),
    publication_type: str = Query(default="", alias="type"),
    database: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=PAGE_SIZE_MAX),
    context: ScienceContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    require_own(context)
    query = _filtered(
        select(Publication),
        search=search,
        year_from=year_from,
        year_to=year_to,
        publication_type=publication_type,
        database=database,
        author_profile_id=context.actor_id,
    )
    rows, total = await _page(session, query, page, page_size)
    return {
        "items": [publication_dict(p, can_delete=True) for p in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("")
async def all_publications(
    request: Request,
    search: str = Query(default="", max_length=400),
    year_from: int | None = Query(default=None, ge=1900, le=2100),
    year_to: int | None = Query(default=None, ge=1900, le=2100),
    publication_type: str = Query(default="", alias="type"),
    database: str = Query(default=""),
    author_profile_id: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=PAGE_SIZE_MAX),
    context: ScienceContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    require_view_all(context)
    users = get_users_client(request)
    view_ids = await profiles_in_scope(context, context.view_scope, users)
    manage_ids = (
        view_ids
        if context.manage_scope == context.view_scope and (context.manage_scope != SCOPE_UNIT or context.confirmation_subdivision_ids == context.subdivision_ids)
        else await profiles_in_scope(context, context.manage_scope, users, for_management=True)
    )
    query = _filtered(
        select(Publication),
        search=search,
        year_from=year_from,
        year_to=year_to,
        publication_type=publication_type,
        database=database,
        author_profile_id=author_profile_id,
    )
    if view_ids is not None:
        query = query.where(
            Publication.id.in_(
                select(PublicationAuthor.publication_id).where(PublicationAuthor.profile_id.in_(view_ids))
            )
        )
    rows, total = await _page(session, query, page, page_size)
    return {
        "items": [publication_dict(p, can_delete=_can_delete(context, p, manage_ids)) for p in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/authors")
async def authors_in_scope(
    request: Request,
    context: ScienceContext = Depends(require_section_access),
):
    """Сотрудники области -- для фильтра «Сотрудник» на «Всех статьях»."""
    require_view_all(context)
    users = get_users_client(request)
    if users is None:
        raise HTTPException(status_code=503, detail="Справочник сотрудников недоступен")
    try:
        if context.view_scope == SCOPE_GLOBAL:
            staff = await users.list_staff()
        else:
            ids = await profiles_in_scope(context, context.view_scope, users)
            staff = await users.list_staff(profile_ids=sorted(ids)) if ids else []
            staff = [item for item in staff if int(item["profile_id"]) in (ids or set())]
    except UsersServiceError as exc:
        raise HTTPException(status_code=503, detail="Справочник сотрудников недоступен, попробуйте позже") from exc
    return {
        "items": sorted(
            ({"profile_id": int(p["profile_id"]), "full_name": p.get("full_name") or ""} for p in staff),
            key=lambda item: item["full_name"],
        )
    }


class PublicationCreate(BaseModel):
    title: str = Field(default="", max_length=2000)
    doi: str = Field(default="", max_length=200)
    authors: str = Field(default="", max_length=5000)
    journal: str = Field(default="", max_length=500)
    year: int | None = Field(default=None, ge=1900, le=2100)
    publication_type: str = Field(default="", max_length=20)
    indexing: list[str] = Field(default_factory=list, max_length=20)
    full_citation: str = Field(default="", max_length=5000)
    annotation: str = Field(default="", max_length=5000)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_publication(
    body: PublicationCreate,
    context: ScienceContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    """Ручное добавление своей статьи (бывш. модалка «Добавить публикацию»)."""
    require_own(context)
    title = sanitize_title(body.title)
    doi = clean_doi(body.doi)
    if not title and not doi and not body.full_citation.strip():
        raise HTTPException(status_code=400, detail="Укажите хотя бы название, DOI или библиографическую ссылку")
    if doi and not DOI_RE.match(doi):
        raise HTTPException(status_code=400, detail="Укажите DOI в виде 10.1234/название или ссылку https://doi.org/…")
    if body.publication_type and body.publication_type not in PUBLICATION_TYPES:
        raise HTTPException(status_code=400, detail="Неизвестный тип публикации")
    indexing: list[str] = []
    for code in body.indexing:
        code = code.strip()[:40]
        if code and code not in indexing:
            indexing.append(code)

    full_name = context.display_name
    existing = await find_existing_publication(
        session, doi=doi, openalex_id="", title=title, year=body.year
    ) if (doi or title) else None
    if existing is not None:
        if any(link.profile_id == context.actor_id for link in existing.authors_links):
            raise HTTPException(status_code=409, detail="Эта статья уже есть в ваших статьях")
        await ensure_author(session, existing, context.actor_id, full_name)
        publication = existing
    else:
        authors = body.authors.strip() or full_name
        publication = Publication(
            title=title or body.full_citation.strip()[:300],
            doi=doi,
            authors=authors,
            author_count=author_count_of(authors),
            journal=body.journal.strip(),
            year=body.year,
            publication_type=body.publication_type or "OTHER",
            indexing=indexing,
            full_citation=body.full_citation.strip(),
            annotation=body.annotation.strip(),
            data_source=SOURCE_MANUAL,
            confidence_score=1.0,
            created_by_profile_id=context.actor_id,
            authors_links=[],
        )
        session.add(publication)
        await session.flush()
        await ensure_author(session, publication, context.actor_id, full_name)
    await job_queue.enqueue(
        session, JOB_ENRICH,
        {
            "publication_id": publication.id,
            "fallback_authors": publication.authors if existing is None and not body.authors.strip() else "",
            "fields": {
                "title": title, "doi": doi, "authors": body.authors.strip(),
                "journal": body.journal.strip(), "year": body.year,
                "full_citation": body.full_citation.strip(),
            },
        },
        requested_by=context.actor_id,
    )
    if doi:
        await job_queue.enqueue(session, JOB_CROSSREF, {"doi": doi}, requested_by=context.actor_id)
    await session.flush()
    get_app_logger().action(
        actor_type="user",
        actor_id=context.actor_id,
        actor_name=context.actor_name,
        action="science_publication_create",
        entity_type="science_publication",
        entity_id=publication.id,
        summary=f"Добавлена статья «{publication.title[:120]}»",
        details_json={"publication_id": publication.id, "doi": publication.doi},
    )
    return publication_dict(publication, can_delete=True)


async def _load(session: AsyncSession, publication_id: int) -> Publication:
    pub = await session.get(Publication, publication_id)
    if pub is None:
        raise HTTPException(status_code=404, detail="Статья не найдена")
    return pub


@router.get("/{publication_id}")
async def get_publication(
    publication_id: int,
    request: Request,
    context: ScienceContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    pub = await _load(session, publication_id)
    authors = {link.profile_id for link in pub.authors_links}
    if context.actor_id not in authors:
        view_ids = await profiles_in_scope(context, context.view_scope, get_users_client(request))
        if context.view_scope in ("", SCOPE_OWN) or not any(allows(view_ids, pid) for pid in authors):
            raise HTTPException(status_code=404, detail="Статья не найдена")
    manage_ids = await profiles_in_scope(context, context.manage_scope, get_users_client(request), for_management=True)
    return publication_dict(pub, can_delete=_can_delete(context, pub, manage_ids))


@router.delete("/{publication_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_publication(
    publication_id: int,
    request: Request,
    context: ScienceContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_db_session),
):
    """Автор снимает своё авторство; руководство своей области -- статью целиком."""
    pub = await _load(session, publication_id)
    authors = {link.profile_id for link in pub.authors_links}
    title = pub.title
    if context.actor_id in authors and len(authors) > 1:
        for link in list(pub.authors_links):
            if link.profile_id == context.actor_id:
                pub.authors_links.remove(link)
        action, summary = "science_authorship_remove", f"Снято авторство статьи «{title[:120]}»"
    else:
        manage_ids = await profiles_in_scope(context, context.manage_scope, get_users_client(request), for_management=True)
        if not _can_delete(context, pub, manage_ids):
            raise HTTPException(status_code=403, detail="Удалить эту статью вы не можете")
        await session.delete(pub)
        action, summary = "science_publication_delete", f"Удалена статья «{title[:120]}»"
    await session.flush()
    get_app_logger().action(
        actor_type="user",
        actor_id=context.actor_id,
        actor_name=context.actor_name,
        action=action,
        entity_type="science_publication",
        entity_id=publication_id,
        summary=summary,
        details_json={"publication_id": publication_id},
    )


def dictionaries() -> dict:
    return {
        "publication_types": [{"code": k, "title": v} for k, v in PUBLICATION_TYPES.items()],
        "indexing_databases": [{"code": k, "title": v} for k, v in INDEXING_DATABASES.items()],
    }

