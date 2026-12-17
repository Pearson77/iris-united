"""Staff publication discovery by full name and initials across four sources."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings
from src.db.models import (
    FOUND_CONFIRMED,
    FOUND_PENDING,
    SOURCE_OPENALEX,
    SOURCE_ORCID,
    FoundPublication,
    Publication,
    PublicationAuthor,
    StaffIdentifiers,
    now_utc,
)
from src.matching.fuzzy import (
    AUTO_CONFIRM_THRESHOLD,
    CONFIDENCE_ORCID,
    DEFAULT_AFFILIATION_KEYWORDS,
    MIN_CONFIDENCE,
    CandidateProfile,
    ExternalAuthor,
    match_author,
)
from src.matching.queries import author_queries
from src.services.search_policy import (
    CROSSREF_PERSON_LIMIT,
    CYBERLENINKA_PERSON_LIMIT,
    SEARCH_START_DATE,
    is_searchable_year,
)
from src.services.sources import SourceError, Sources
from src.services.text_utils import (
    clean_doi,
    norm_title_key,
    raw_year,
    sanitize_title,
    strip_openalex_prefix,
    truncate,
)
from src.services.users_client import UsersClient

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class Staff:
    candidates: list[CandidateProfile] = field(default_factory=list)
    names: dict[int, str] = field(default_factory=dict)


async def load_staff(
    session: AsyncSession, users: UsersClient, subdivision_ids: list[int] | None = None
) -> Staff:
    """Кандидаты для сопоставления: ФИО из users-service + научные ID отсюда."""
    people = await users.list_staff(subdivision_ids=subdivision_ids)
    ids = {int(p["profile_id"]) for p in people}
    identifiers: dict[int, StaffIdentifiers] = {}
    if ids:
        rows = await session.execute(
            select(StaffIdentifiers).where(StaffIdentifiers.profile_id.in_(ids))
        )
        identifiers = {row.profile_id: row for row in rows.scalars()}
    staff = Staff()
    for person in people:
        pid = int(person["profile_id"])
        surname = (person.get("surname") or "").strip()
        first = (person.get("first_name") or "").strip()
        patronymic = (person.get("patronymic") or "").strip()
        full_name = (person.get("full_name") or "").strip()
        if not surname and full_name:
            parts = full_name.split()
            surname = parts[0]
            first = first or (parts[1] if len(parts) > 1 else "")
            patronymic = patronymic or " ".join(parts[2:])
        if not surname:
            continue
        ident = identifiers.get(pid)
        staff.candidates.append(
            CandidateProfile(
                id=pid,
                last_name=surname,
                first_name=first,
                patronymic=patronymic,
                orcid=ident.orcid if ident else "",
                scopus_author_id=ident.scopus_author_id if ident else "",
            )
        )
        staff.names[pid] = full_name or " ".join(
            p for p in (surname, first, patronymic) if p
        )
    return staff


# --- Дедуп --------------------------------------------------------------------


async def _profile_already_has(
    session: AsyncSession,
    profile_id: int,
    *,
    doi: str,
    openalex_id: str,
    title: str,
    year: int | None,
) -> bool:
    """Есть ли у сотрудника эта работа -- статьёй или находкой (в любом статусе).

    Отклонённая находка тоже считается: отклонённое человеком не возвращается
    в «Найденные» следующим прогоном.
    """
    ident = []
    if doi:
        ident.append(Publication.doi == doi)
    if openalex_id:
        ident.append(Publication.openalex_id == openalex_id)
    if ident:
        hit = (
            await session.execute(
                select(Publication.id)
                .join(
                    PublicationAuthor,
                    PublicationAuthor.publication_id == Publication.id,
                )
                .where(PublicationAuthor.profile_id == profile_id, or_(*ident))
                .limit(1)
            )
        ).first()
        if hit is not None:
            return True
    found_ident = []
    if doi:
        found_ident.append(FoundPublication.doi == doi)
    if openalex_id:
        found_ident.append(FoundPublication.openalex_id == openalex_id)
    if found_ident:
        hit = (
            await session.execute(
                select(FoundPublication.id)
                .where(
                    FoundPublication.profile_id == profile_id,
                    or_(*found_ident),
                    or_(
                        FoundPublication.status != FOUND_PENDING,
                        FoundPublication.confidence_score >= MIN_CONFIDENCE,
                    ),
                )
                .limit(1)
            )
        ).first()
        if hit is not None:
            return True
    return await _title_year_duplicate(session, profile_id, title, year)


async def _title_year_duplicate(
    session: AsyncSession, profile_id: int, title: str, year: int | None
) -> bool:
    """Третий рубеж: расщеплённые записи OpenAlex -- то же название и год."""
    key = norm_title_key(title)
    if not key or not year:
        return False
    pubs = await session.execute(
        select(Publication.title, Publication.title_en)
        .join(PublicationAuthor, PublicationAuthor.publication_id == Publication.id)
        .where(PublicationAuthor.profile_id == profile_id, Publication.year == year)
    )
    for row in pubs:
        if norm_title_key(row.title) == key or norm_title_key(row.title_en) == key:
            return True
    items = await session.execute(
        select(FoundPublication.title, FoundPublication.raw_data).where(
            FoundPublication.profile_id == profile_id,
            FoundPublication.status != FOUND_CONFIRMED,
            or_(
                FoundPublication.status != FOUND_PENDING,
                FoundPublication.confidence_score >= MIN_CONFIDENCE,
            ),
        )
    )
    for row in items:
        if raw_year(row.raw_data) == year and norm_title_key(row.title) == key:
            return True
    return False


# --- OpenAlex -----------------------------------------------------------------


@dataclass(slots=True)
class SyncResult:
    total_fetched: int = 0
    new_items: int = 0
    skipped: int = 0
    errors: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "total_fetched": self.total_fetched,
            "new_items": self.new_items,
            "skipped": self.skipped,
            "errors": self.errors,
        }


def _openalex_raw(work: dict[str, Any]) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "openalex_id": work.get("id") or "",
        "publication_year": work.get("publication_year") or 0,
        "type": work.get("type") or "",
        "cited_by_count": work.get("cited_by_count") or 0,
    }
    source = (work.get("primary_location") or {}).get("source") or None
    if source:
        raw["journal"] = source.get("display_name") or ""
        if source.get("issn"):
            raw["issn"] = list(source.get("issn") or [])
        if source.get("is_in_doaj"):
            raw["in_doaj"] = True
    biblio = work.get("biblio") or None
    if biblio:
        raw["volume"] = biblio.get("volume") or ""
        raw["issue"] = biblio.get("issue") or ""
        raw["first_page"] = biblio.get("first_page") or ""
        raw["last_page"] = biblio.get("last_page") or ""
    return raw


async def process_openalex_work(
    session: AsyncSession,
    work: dict[str, Any],
    staff: Staff,
    *,
    ror: str,
    affiliation_keywords: tuple[str, ...] = DEFAULT_AFFILIATION_KEYWORDS,
) -> int:
    """Заводит находки по работе. Возвращает число созданных находок."""
    doi = clean_doi(work.get("doi") or "")
    oa_id = strip_openalex_prefix(work.get("id") or "")
    title = sanitize_title(work.get("title") or work.get("display_name") or "")
    if not title:
        return 0
    year = raw_year(work)
    if not is_searchable_year(year):
        return 0
    if work.get("publication_date"):
        try:
            if date.fromisoformat(work["publication_date"]) < date.fromisoformat(
                SEARCH_START_DATE
            ):
                return 0
        except (ValueError, TypeError):
            return 0

    authorships = work.get("authorships") or []
    authors_str = "; ".join(
        ((a.get("author") or {}).get("display_name") or "") for a in authorships
    )

    best = None
    matched: dict[int, tuple[float, str]] = {}
    for authorship in authorships:
        institutions = authorship.get("institutions") or []
        affiliations = [inst.get("display_name") or "" for inst in institutions]
        author = authorship.get("author") or {}
        result = match_author(
            ExternalAuthor(
                name=author.get("display_name") or "",
                orcid=author.get("orcid") or "",
                affiliations=affiliations,
            ),
            staff.candidates,
            affiliation_keywords,
        )
        if result is None or result.confidence < MIN_CONFIDENCE:
            continue
        previous = matched.get(result.candidate_id)
        if previous is None or result.confidence > previous[0]:
            matched[result.candidate_id] = (result.confidence, result.match_method)
        if best is None or result.confidence > best.confidence:
            best = result

    # Работа без сопоставленного сотрудника не релевантна: OpenAlex ищет по ROR
    # всего вуза, и чужие подразделения засорили бы «Найденные».
    if best is None:
        return 0

    targets = [best.candidate_id] + sorted(
        pid
        for pid, (conf, _) in matched.items()
        if pid != best.candidate_id and conf >= MIN_CONFIDENCE
    )
    raw = _openalex_raw(work)
    created = 0
    for pid in targets:
        if await _profile_already_has(
            session, pid, doi=doi, openalex_id=oa_id, title=title, year=year
        ):
            continue
        conf, method = matched[pid]
        session.add(
            FoundPublication(
                profile_id=pid,
                full_name=staff.names.get(pid, ""),
                title=title,
                authors=authors_str,
                doi=doi,
                openalex_id=oa_id,
                source=SOURCE_OPENALEX,
                confidence_score=conf,
                match_method=method,
                raw_data=raw,
                status=FOUND_PENDING,
            )
        )
        await session.flush()
        created += 1
    return created


async def sync_openalex(
    session: AsyncSession,
    sources: Sources,
    staff: Staff,
    settings: Settings,
    *,
    today: date | None = None,
) -> SyncResult:
    result = SyncResult()
    ror = settings.openalex_ror.strip().removeprefix("https://ror.org/")
    keywords = DEFAULT_AFFILIATION_KEYWORDS + ((ror,) if ror else ())
    seen = set()
    succeeded = 0
    for candidate in staff.candidates:
        for query in author_queries(candidate):
            try:
                async for work in sources.openalex.search_works(
                    query, candidate=candidate
                ):
                    key = work.get("id") or (
                        work.get("title"),
                        work.get("publication_year"),
                    )
                    if key in seen:
                        continue
                    seen.add(key)
                    result.total_fetched += 1
                    created = await process_openalex_work(
                        session, work, staff, ror=ror, affiliation_keywords=keywords
                    )
                    result.new_items += created
                    result.skipped += not bool(created)
                succeeded += 1
            except SourceError:
                result.errors += 1
                logger.exception("openalex author query failed")
    if result.errors and not succeeded:
        raise SourceError("openalex: all author queries failed")
    logger.info("sync openalex completed: %s", result.as_dict())
    return result


# --- ORCID --------------------------------------------------------------------


async def sync_orcid(
    session: AsyncSession, sources: Sources, profile_id: int, orcid: str, full_name: str
) -> SyncResult:
    """Работы сотрудника по его ORCID: уверенность максимальная (идентификатор его)."""
    result = SyncResult()
    works = await sources.orcid.fetch_works_summary(orcid)
    result.total_fetched = len(works)
    for work in works:
        if not work.doi:
            result.skipped += 1
            continue
        doi = clean_doi(work.doi)
        title = sanitize_title(work.title)
        year = raw_year({"year": work.year})
        if (
            not is_searchable_year(year)
            or not title
            or await _profile_already_has(
                session, profile_id, doi=doi, openalex_id="", title=title, year=year
            )
        ):
            result.skipped += 1
            continue
        session.add(
            FoundPublication(
                profile_id=profile_id,
                full_name=full_name,
                title=title,
                doi=doi,
                source=SOURCE_ORCID,
                confidence_score=CONFIDENCE_ORCID,
                match_method="orcid",
                raw_data={
                    "orcid_put_code": work.put_code,
                    "type": work.type,
                    "year": work.year,
                    "journal_title": work.journal_title,
                    "external_ids": work.external_ids,
                },
                status=FOUND_PENDING,
            )
        )
        await session.flush()
        result.new_items += 1
    logger.info("sync orcid %s completed: %s", orcid, result.as_dict())
    return result


async def sync_all_orcids(
    session: AsyncSession, sources: Sources, staff: Staff
) -> dict[str, int]:
    profiles = 0
    new_items = 0
    failed = 0
    for cand in staff.candidates:
        if not cand.orcid:
            continue
        profiles += 1
        try:
            res = await sync_orcid(
                session, sources, cand.id, cand.orcid, staff.names.get(cand.id, "")
            )
        except SourceError as exc:
            logger.warning("sync orcid failed for profile=%s: %s", cand.id, exc)
            failed += 1
            continue
        new_items += res.new_items
    return {"profiles": profiles, "new_items": new_items, "failed": failed}


async def process_external_work(session, work, staff: Staff, source: str) -> int:
    if not is_searchable_year(work.year):
        return 0
    title = sanitize_title(work.title)
    if not title:
        return 0
    matches = {}
    for author in work.authors:
        match = match_author(ExternalAuthor(author), staff.candidates)
        if match is not None and match.confidence >= MIN_CONFIDENCE:
            previous = matches.get(match.candidate_id)
            if previous is None or match.confidence > previous.confidence:
                matches[match.candidate_id] = match
    created = 0
    for pid, match in matches.items():
        doi = clean_doi(work.doi)
        if await _profile_already_has(
            session, pid, doi=doi, openalex_id="", title=title, year=work.year
        ):
            continue
        session.add(
            FoundPublication(
                profile_id=pid,
                full_name=staff.names.get(pid, ""),
                title=title,
                authors="; ".join(work.authors),
                doi=doi,
                source=source,
                confidence_score=match.confidence,
                match_method=match.match_method,
                raw_data={**work.raw, "year": work.year, "journal": work.journal},
                status=FOUND_PENDING,
            )
        )
        await session.flush()
        created += 1
    return created


async def sync_name_source(
    session, sources: Sources, staff: Staff, source: str
) -> dict:
    result = SyncResult()
    seen = set()
    succeeded = 0
    client = getattr(sources, source)
    for candidate in staff.candidates:
        # A single budget for the person, shared by every FIO/transliteration query.
        remaining = (
            CYBERLENINKA_PERSON_LIMIT
            if source == "cyberleninka"
            else CROSSREF_PERSON_LIMIT
        )
        for query in author_queries(candidate):
            if remaining == 0:
                break
            try:
                works = client.search_works(query, limit=remaining)
                async for work in works:
                    if remaining is not None:
                        remaining -= 1
                    key = (clean_doi(work.doi), norm_title_key(work.title), work.year)
                    if key not in seen:
                        seen.add(key)
                        result.total_fetched += 1
                        count = await process_external_work(
                            session, work, staff, source.upper()
                        )
                        result.new_items += count
                        result.skipped += not bool(count)
                    if remaining == 0:
                        break
                succeeded += 1
            except SourceError:
                result.errors += 1
                logger.exception("%s author query failed", source)
    if result.errors and not succeeded:
        raise SourceError(f"{source}: all author queries failed")
    return result.as_dict()


# --- CrossRef -----------------------------------------------------------------


async def sync_crossref(
    session: AsyncSession, sources: Sources, doi: str
) -> dict[str, Any]:
    """Дозаполняет пустые выходные данные статьи с этим DOI."""
    doi = clean_doi(doi)
    work = await sources.crossref.fetch_by_doi(doi)
    result: dict[str, Any] = {"doi": doi, "found": True, "updated": False}
    pubs = (
        (await session.execute(select(Publication).where(Publication.doi == doi)))
        .scalars()
        .all()
    )
    for pub in pubs:
        updated = False
        if not pub.publisher and work.get("publisher"):
            pub.publisher = truncate(str(work["publisher"]), 500)
            updated = True
        if not pub.volume and work.get("volume"):
            pub.volume = truncate(str(work["volume"]), 20)
            updated = True
        if not pub.issue and work.get("issue"):
            pub.issue = truncate(str(work["issue"]), 20)
            updated = True
        if not pub.issn and work.get("ISSN"):
            pub.issn = truncate(str(work["ISSN"][0]), 9)
            updated = True
        if not pub.isbn and work.get("ISBN"):
            pub.isbn = truncate(str(work["ISBN"][0]), 20)
            updated = True
        if updated:
            pub.last_synced_at = now_utc()
            result["updated"] = True
    await session.flush()
    return result


# --- Авто-подтверждение (выключено по умолчанию) ------------------------------


async def auto_confirm_matched(session: AsyncSession) -> int:
    from src.services.found import confirm_item  # локально: избегаем цикла

    ids = (
        (
            await session.execute(
                select(FoundPublication.id).where(
                    FoundPublication.status == FOUND_PENDING,
                    FoundPublication.confidence_score >= AUTO_CONFIRM_THRESHOLD,
                )
            )
        )
        .scalars()
        .all()
    )
    confirmed = 0
    for found_id in ids:
        if await confirm_item(session, found_id, decided_by=None):
            confirmed += 1
    return confirmed
