"""Превращение подтверждённой находки в статью.

Перенос `materializePublication` / `findOrCreatePublication` портала:
дедуп DOI -> OpenAlex ID -> точное название того же года (
только без DOI), иначе новая статья с полями из находки. Отличие: к статье
привязывается ровно тот сотрудник, чья находка подтверждена; соавторы
подтверждают свои находки сами.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    FoundPublication,
    Publication,
    PublicationAuthor,
    now_utc,
)
from src.matching.samename import same_author_as_profile
from src.services.text_utils import (
    author_count_of,
    map_publication_type,
    norm_title_key,
    raw_first_issn,
    raw_int,
    raw_string,
    raw_year,
    sanitize_title,
    split_authors,
    strip_openalex_prefix,
    truncate,
)


async def find_existing_publication(
    session: AsyncSession, *, doi: str, openalex_id: str, title: str, year: int | None
) -> Publication | None:
    if doi:
        found = (
            await session.execute(select(Publication).where(Publication.doi == doi).limit(1))
        ).scalar_one_or_none()
        if found is not None:
            return found
    if openalex_id:
        found = (
            await session.execute(
                select(Publication).where(Publication.openalex_id == openalex_id).limit(1)
            )
        ).scalar_one_or_none()
        if found is not None:
            return found
    if not doi and title:
        clean = sanitize_title(title)
        query = select(Publication)
        if year is not None:
            query = query.where(Publication.year == year)
        for candidate in (await session.execute(query)).scalars():
            # Год известен у нас, но не у кандидата -- совпадение года не
            # подтвердить, не склеиваем.
            if year is not None and candidate.year is None:
                continue
            if norm_title_key(clean) == norm_title_key(candidate.title):
                return candidate
    return None


def _split_fio(full_name: str) -> tuple[str, str, str]:
    parts = (full_name or "").split()
    return (
        parts[0] if parts else "",
        parts[1] if len(parts) > 1 else "",
        " ".join(parts[2:]) if len(parts) > 2 else "",
    )


def authors_with_profile(authors: str, full_name: str) -> str:
    """Если источник не упомянул сотрудника, его ФИО ставится первым."""
    authors = (authors or "").strip()
    last, first, patronymic = _split_fio(full_name)
    if not last:
        return authors
    for name in split_authors(authors):
        if same_author_as_profile(name, last, "", first, patronymic):
            return authors
    full = full_name.strip()
    if not authors:
        return full
    if ";" in authors:
        return f"{full}; {authors}"
    return f"{full}, {authors}"


async def ensure_author(
    session: AsyncSession, publication: Publication, profile_id: int, full_name: str
) -> PublicationAuthor:
    for link in publication.authors_links:
        if link.profile_id == profile_id:
            return link
    link = PublicationAuthor(profile_id=profile_id, full_name=full_name)
    publication.authors_links.append(link)
    await session.flush()
    return link


async def materialize(session: AsyncSession, item: FoundPublication) -> Publication:
    raw = item.raw_data or {}
    openalex_id = strip_openalex_prefix(item.openalex_id or raw_string(raw, "openalex_id"))
    year = raw_year(raw)
    publication = await find_existing_publication(
        session, doi=item.doi, openalex_id=openalex_id, title=item.title, year=year
    )
    if publication is None:
        authors = authors_with_profile(item.authors, item.full_name)
        journal = raw_string(raw, "journal") or raw_string(raw, "journal_title")
        publication = Publication(
            title=sanitize_title(item.title),
            publication_type=map_publication_type(raw_string(raw, "type")),
            authors=authors,
            author_count=author_count_of(authors),
            year=year,
            journal=truncate(journal, 500),
            issn=truncate(raw_first_issn(raw), 9),
            volume=truncate(raw_string(raw, "volume"), 20),
            issue=truncate(raw_string(raw, "issue"), 20),
            pages_from=raw_int(raw, "first_page"),
            pages_to=raw_int(raw, "last_page"),
            doi=item.doi,
            openalex_id=truncate(openalex_id, 30),
            indexing=["DOAJ"] if raw.get("in_doaj") is True else [],
            data_source=item.source,
            confidence_score=item.confidence_score,
            needs_review=item.confidence_score < 0.90,
            raw_data=dict(raw),
            last_synced_at=now_utc(),
            authors_links=[],
        )
        session.add(publication)
        await session.flush()
    await ensure_author(session, publication, item.profile_id, item.full_name)
    return publication
