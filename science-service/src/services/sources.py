"""Public HTTP adapters for OpenAlex, CrossRef, ORCID and CyberLeninka."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from html import unescape
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from src.config import Settings
from src.matching.fuzzy import (
    CandidateProfile,
    ExternalAuthor,
    match_author,
)
from src.services.search_policy import (
    CROSSREF_PERSON_LIMIT,
    CYBERLENINKA_PERSON_LIMIT,
    OPENALEX_AUTHOR_MIN_CONFIDENCE,
    SEARCH_START_DATE,
    SEARCH_START_YEAR,
)
from src.services.text_utils import DOI_RE, ORCID_RE


class SourceError(RuntimeError):
    pass


async def _json_request(
    client: httpx.AsyncClient, method: str, url: str, **kwargs
) -> dict:
    try:
        response = await client.request(method, url, **kwargs)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise TypeError("expected JSON object")
        return payload
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise SourceError(f"{url}: {exc}") from exc


@dataclass(slots=True)
class ExternalWork:
    title: str
    authors: list[str] = field(default_factory=list)
    doi: str = ""
    year: int | None = None
    journal: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


def _plain(value: str) -> str:
    return unescape(re.sub(r"<[^>]+>", "", value or "")).strip()


def _user_agent(email: str) -> dict[str, str]:
    headers = {"Accept": "application/json"}
    if email:
        headers["User-Agent"] = f"IRIS-Science/1.0 (mailto:{email})"
    return headers


# --- OpenAlex -----------------------------------------------------------------


class OpenAlexClient:
    BASE_URL = "https://api.openalex.org"

    def __init__(self, client: httpx.AsyncClient, *, ror: str, email: str = "") -> None:
        self.client = client
        self.ror = ror.strip().removeprefix("https://ror.org/")
        self.email = email

    async def search_publications(self, query: str):
        cursor = "*"
        seen = set()
        while cursor and cursor not in seen:
            seen.add(cursor)
            payload = await _json_request(
                self.client,
                "GET",
                f"{self.BASE_URL}/works",
                params={"search": query, "per-page": 200, "cursor": cursor},
                headers=_user_agent(self.email),
            )
            if not isinstance(payload.get("results"), list):
                raise SourceError("openalex: invalid publication search response")
            items = payload.get("results") or []
            for work in items:
                source = (work.get("primary_location") or {}).get("source") or {}
                yield ExternalWork(
                    work.get("title") or "",
                    [
                        (a.get("author") or {}).get("display_name") or ""
                        for a in work.get("authorships") or []
                    ],
                    work.get("doi") or "",
                    work.get("publication_year"),
                    source.get("display_name") or "",
                    work,
                )
            if not items:
                break
            cursor = (payload.get("meta") or {}).get("next_cursor")

    async def search_works(self, query: str, *, candidate: CandidateProfile):
        """Resolve authors first: works full-text search does not search author names."""
        cursor = "*"
        seen = set()
        while cursor and cursor not in seen:
            seen.add(cursor)
            payload = await _json_request(
                self.client,
                "GET",
                f"{self.BASE_URL}/authors",
                params={"search": query, "per-page": 200, "cursor": cursor},
                headers=_user_agent(self.email),
            )
            if not isinstance(payload.get("results"), list):
                raise SourceError("openalex: invalid author search response")
            authors = payload.get("results") or []
            for author in authors:
                # Reject fuzzy author-search hits before fetching their bibliography.
                match = match_author(
                    ExternalAuthor(author.get("display_name") or ""), [candidate]
                )
                if match is None or match.confidence < OPENALEX_AUTHOR_MIN_CONFIDENCE:
                    continue
                work_cursor = "*"
                work_seen = set()
                while work_cursor and work_cursor not in work_seen:
                    work_seen.add(work_cursor)
                    works = await _json_request(
                        self.client,
                        "GET",
                        f"{self.BASE_URL}/works",
                        params={
                            "filter": f"author.id:{author['id']},from_publication_date:{SEARCH_START_DATE}",
                            "per-page": 200,
                            "cursor": work_cursor,
                        },
                        headers=_user_agent(self.email),
                    )
                    if not isinstance(works.get("results"), list):
                        raise SourceError("openalex: invalid works response")
                    for work in works.get("results") or []:
                        yield work
                    if not works.get("results"):
                        break
                    work_cursor = (works.get("meta") or {}).get("next_cursor")
            if not authors:
                break
            cursor = (payload.get("meta") or {}).get("next_cursor")

    async def fetch_recent_institution_works(
        self, since_date: str, page: int, per_page: int = 50
    ) -> dict[str, Any]:
        """Работы организации (ROR) с даты, свежие первыми."""
        if not self.ror:
            return {"meta": {"count": 0}, "results": []}
        per_page = per_page if 1 <= per_page <= 200 else 25
        params = {
            "filter": f"institutions.ror:{self.ror},from_publication_date:{since_date}",
            "sort": "publication_date:desc",
            "page": str(max(page, 1)),
            "per_page": str(per_page),
        }
        try:
            response = await self.client.get(
                f"{self.BASE_URL}/works", params=params, headers=_user_agent(self.email)
            )
        except httpx.HTTPError as exc:
            raise SourceError(f"openalex fetch works: {exc}") from exc
        if response.status_code != 200:
            raise SourceError(
                f"openalex fetch works: status {response.status_code}: {response.text[:300]}"
            )
        try:
            return response.json()
        except ValueError as exc:
            raise SourceError("openalex decode response") from exc


# --- ORCID --------------------------------------------------------------------


@dataclass(slots=True)
class OrcidWork:
    put_code: int
    title: str = ""
    doi: str = ""
    type: str = ""
    year: str = ""
    journal_title: str = ""
    external_ids: dict[str, str] = field(default_factory=dict)


def extract_orcid_works(payload: dict[str, Any] | None) -> list[OrcidWork]:
    """Первая (предпочтительная) сводка каждой группы работ -- как ExtractWorks."""
    if not payload:
        return []
    works: list[OrcidWork] = []
    for group in payload.get("group") or []:
        summaries = group.get("work-summary") or []
        if not summaries:
            continue
        summary = summaries[0]
        work = OrcidWork(
            put_code=int(summary.get("put-code") or 0), type=summary.get("type") or ""
        )
        title = (summary.get("title") or {}).get("title") or {}
        work.title = title.get("value") or ""
        year = ((summary.get("publication-date") or {}).get("year")) or {}
        work.year = year.get("value") or ""
        journal = summary.get("journal-title") or {}
        work.journal_title = journal.get("value") or ""
        for eid in ((group.get("external-ids") or {}).get("external-id")) or []:
            kind = eid.get("external-id-type") or ""
            value = eid.get("external-id-value") or ""
            work.external_ids[kind] = value
            if kind == "doi":
                work.doi = value
        works.append(work)
    return works


def validate_orcid(orcid: str) -> str:
    value = (orcid or "").strip().upper()
    if not ORCID_RE.match(value):
        raise SourceError(f"invalid ORCID iD {orcid!r}")
    return value


class OrcidClient:
    BASE_URL = "https://pub.orcid.org/v3.0"

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def search_people(self, query: str):
        # ORCID indexes family/given names in separate fields; a phrase across
        # the entire FIO would miss records. Prefixes are only for initials,
        # and every result is subsequently checked by the strict matcher.
        parts = query.split(maxsplit=1)
        if len(parts) < 2:
            return
        family, given = parts
        family = family.replace('"', "").replace("\\", "")
        given = given.replace('"', "").replace("\\", "")
        if "." in given:
            initial = given.split()[0].split(".")[0]
            name_query = f'family-name:"{family}" AND given-names:{initial}*'
        else:
            name_query = f'family-name:"{family}" AND given-names:"{given}"'
        start = 0
        while True:
            payload = await _json_request(
                self.client,
                "GET",
                f"{self.BASE_URL}/expanded-search/",
                params={"q": name_query, "start": start, "rows": 100},
                headers={"Accept": "application/json"},
            )
            if "expanded-result" not in payload:
                raise SourceError("orcid: invalid expanded search response")
            people = payload.get("expanded-result") or []
            for person in people:
                yield person
            start += len(people)
            if not people or start >= int(payload.get("num-found") or 0):
                break

    async def fetch_works_summary(self, orcid: str) -> list[OrcidWork]:
        clean = validate_orcid(orcid)
        try:
            response = await self.client.get(
                f"{self.BASE_URL}/{quote(clean, safe='')}/works",
                headers={"Accept": "application/json"},
            )
        except httpx.HTTPError as exc:
            raise SourceError(f"orcid fetch works: {exc}") from exc
        if response.status_code == 404:
            raise SourceError(f"orcid: ORCID {orcid} not found")
        if response.status_code != 200:
            raise SourceError(
                f"orcid fetch works: status {response.status_code}: {response.text[:300]}"
            )
        try:
            return extract_orcid_works(response.json())
        except ValueError as exc:
            raise SourceError("orcid decode response") from exc


# --- CrossRef -----------------------------------------------------------------


def validate_doi(doi: str) -> str:
    value = (doi or "").strip()
    if not DOI_RE.match(value):
        raise SourceError(f"invalid DOI {doi!r}")
    return value


class CrossRefClient:
    BASE_URL = "https://api.crossref.org"

    def __init__(self, client: httpx.AsyncClient, *, email: str = "") -> None:
        self.client = client
        self.email = email

    async def search_works(
        self, query: str, *, author: bool = True, limit: int | None = None
    ):
        limit = min(
            CROSSREF_PERSON_LIMIT, limit if limit is not None else CROSSREF_PERSON_LIMIT
        )
        if limit <= 0:
            return
        payload = await _json_request(
            self.client,
            "GET",
            f"{self.BASE_URL}/works",
            params={
                "query.author" if author else "query.bibliographic": query,
                "rows": limit,
                **({"filter": f"from-pub-date:{SEARCH_START_DATE}"} if author else {}),
            },
            headers=_user_agent(self.email),
        )
        message = payload.get("message") or {}
        if not isinstance(message.get("items"), list):
            raise SourceError("crossref: invalid works search response")
        items = message.get("items") or []
        for work in items[:limit]:
            # Use publication dates, never metadata creation/indexing dates.
            # Online publication may precede the print/issue year.
            years = []
            for kind in (
                "published",
                "published-online",
                "published-print",
                "issued",
            ):
                parts = (work.get(kind) or {}).get("date-parts") or [[]]
                if parts[0] and isinstance(parts[0][0], int):
                    years.append(parts[0][0])
            yield ExternalWork(
                title=(work.get("title") or [""])[0],
                authors=[
                    " ".join(filter(None, [a.get("given"), a.get("family")]))
                    for a in work.get("author") or []
                ],
                doi=work.get("DOI") or "",
                year=min(years) if years else None,
                journal=(work.get("container-title") or [""])[0],
                raw=work,
            )


class CyberLeninkaClient:
    BASE_URL = "https://cyberleninka.ru/api/search"

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def search_works(
        self, query: str, *, author: bool = True, limit: int | None = None
    ):
        limit = min(
            CYBERLENINKA_PERSON_LIMIT,
            limit if limit is not None else CYBERLENINKA_PERSON_LIMIT,
        )
        if limit <= 0:
            return
        offset = 0
        while offset < limit:
            size = limit - offset
            filters = (
                {
                    "year_from": SEARCH_START_YEAR,
                    "year_to": datetime.now(ZoneInfo("Europe/Moscow")).year,
                }
                if author
                else {}
            )
            payload = await _json_request(
                self.client,
                "POST",
                self.BASE_URL,
                json={
                    "mode": "articles",
                    "q": query,
                    "size": size,
                    "from": offset,
                    **filters,
                },
            )
            # A valid zero-hit response omits "articles" entirely.
            if payload.get("found") == 0 and payload.get("articles") is None:
                return
            if "articles" not in payload or not isinstance(payload["articles"], list):
                raise SourceError("cyberleninka: invalid articles response")
            articles = payload["articles"]
            # Enforce the budget even if the upstream ignores the requested size.
            for article in articles[:size]:
                raw = {
                    k: v for k, v in article.items() if k not in ("ocr", "annotation")
                }
                link = article.get("link") or ""
                raw["url"] = (
                    "https://cyberleninka.ru" + link if link.startswith("/") else link
                )
                yield ExternalWork(
                    title=_plain(article.get("name") or ""),
                    authors=[_plain(a) for a in article.get("authors") or []],
                    doi=article.get("doi") or "",
                    year=article.get("year"),
                    journal=_plain(article.get("journal") or ""),
                    raw=raw,
                )
            offset += min(len(articles), size)
            if not articles or offset >= int(payload.get("found") or 0):
                break

    async def fetch_by_doi(self, doi: str) -> dict[str, Any]:
        clean = validate_doi(doi)
        try:
            response = await self.client.get(
                f"{self.BASE_URL}/works/{quote(clean, safe='')}",
                headers=_user_agent(self.email),
            )
        except httpx.HTTPError as exc:
            raise SourceError(f"crossref fetch by doi: {exc}") from exc
        if response.status_code == 404:
            raise SourceError(f"crossref: DOI {doi} not found")
        if response.status_code != 200:
            raise SourceError(
                f"crossref fetch: status {response.status_code}: {response.text[:300]}"
            )
        try:
            return response.json().get("message") or {}
        except ValueError as exc:
            raise SourceError("crossref decode response") from exc


@dataclass(slots=True)
class Sources:
    openalex: OpenAlexClient
    orcid: OrcidClient
    crossref: CrossRefClient
    cyberleninka: CyberLeninkaClient
    _http: httpx.AsyncClient | None = None

    @classmethod
    def from_settings(
        cls, settings: Settings, client: httpx.AsyncClient | None = None
    ) -> Sources:
        http = client or httpx.AsyncClient(
            timeout=settings.source_timeout_seconds, follow_redirects=True
        )
        return cls(
            openalex=OpenAlexClient(
                http, ror=settings.openalex_ror, email=settings.polite_email
            ),
            orcid=OrcidClient(http),
            crossref=CrossRefClient(http, email=settings.polite_email),
            cyberleninka=CyberLeninkaClient(http),
            _http=None if client is not None else http,
        )

    async def close(self) -> None:
        if self._http is not None:
            await self._http.aclose()
