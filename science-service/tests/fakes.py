"""Заглушки соседей: users-service и внешних научных источников."""

from __future__ import annotations

from typing import Any

from src.services.sources import OrcidWork, SourceError
from src.services.users_client import UsersServiceError


# Снимок авторизации users-service: права в нём -- надмножество, итог даёт их
# пересечение с заголовками шлюза, поэтому тесты по-прежнему управляют правами
# через заголовки. Роли и подразделения заведующих задаются в ACCESS.
SCIENCE_PERMISSIONS = [
    "accounts.manage.self",
    "science.publications.manage.own",
    "science.publications.view.unit",
    "science.publications.manage.unit",
    "science.publications.view.global",
    "science.publications.manage.global",
    "science.publications.search.global",
    "system.admin",
]


class FakeUsersClient:
    def __init__(
        self,
        staff: list[dict[str, Any]],
        names: dict[int, str],
        access: dict[int, dict[str, list[Any]]] | None = None,
    ) -> None:
        self.staff = staff
        self.names = names
        # profile_id -> {"roles": [...], "managed": [...], "confirm": [...]}
        self.access = access or {}
        self.down = False

    async def close(self) -> None:
        return None

    async def get_authorization_context(self, profile_id: int) -> dict[str, Any]:
        subdivisions = sorted(
            {s for p in self.staff if p["profile_id"] == profile_id for s in p["subdivision_ids"]}
        )
        access = self.access.get(profile_id, {})
        return {
            "profile_id": profile_id,
            "found": True,
            "is_active": True,
            "full_name": self.names.get(profile_id, ""),
            "permissions": SCIENCE_PERMISSIONS,
            "role_codes": list(access.get("roles", [])),
            "subdivision_ids": subdivisions,
            "science_view_subdivision_ids": list(access.get("managed", [])),
            "science_confirm_subdivision_ids": list(access.get("confirm", [])),
        }

    async def list_staff(self, *, subdivision_ids=None, profile_ids=None) -> list[dict[str, Any]]:
        if self.down:
            raise UsersServiceError("down")
        people = self.staff
        if subdivision_ids is not None:
            wanted = set(subdivision_ids)
            people = [p for p in people if wanted & set(p["subdivision_ids"])]
        if profile_ids is not None:
            people = [p for p in people if p["profile_id"] in set(profile_ids)]
        return [dict(p) for p in people]


class FakeOpenAlex:
    def __init__(self, works: list[dict[str, Any]] | None = None) -> None:
        self.works = works or []
        self.calls: list[tuple[str, int]] = []

    async def search_works(self, query: str, *, candidate=None):
        self.calls.append((query, 1))
        for work in self.works:
            yield work

    async def search_publications(self, query: str):
        from src.services.sources import ExternalWork
        for work in self.works:
            yield ExternalWork(work.get("title") or "", [], work.get("doi") or "", work.get("publication_year"))

    async def fetch_recent_institution_works(self, since_date: str, page: int, per_page: int = 50):
        self.calls.append((since_date, page))
        start = (page - 1) * per_page
        return {"meta": {"count": len(self.works)}, "results": self.works[start:start + per_page]}


class FakeOrcid:
    def __init__(self, works: dict[str, list[OrcidWork]] | None = None) -> None:
        self.works = works or {}

    async def search_people(self, query: str):
        return
        yield

    async def fetch_works_summary(self, orcid: str) -> list[OrcidWork]:
        if orcid not in self.works:
            raise SourceError(f"orcid: ORCID {orcid} not found")
        return self.works[orcid]


class FakeCrossRef:
    def __init__(self, works: dict[str, dict[str, Any]] | None = None) -> None:
        self.works = works or {}

    async def search_works(self, query: str, *, author=True, limit=None):
        return
        yield

    async def fetch_by_doi(self, doi: str) -> dict[str, Any]:
        if doi not in self.works:
            raise SourceError(f"crossref: DOI {doi} not found")
        return self.works[doi]


class FakeCyberLeninka:
    def __init__(self, works=None):
        self.works = works or []
        self.calls = []

    async def search_works(self, query: str, *, author=True, limit=None):
        self.calls.append(query)
        for work in self.works[:limit]:
            yield work


class FakeSources:
    def __init__(self, openalex=None, orcid=None, crossref=None, cyberleninka=None) -> None:
        self.openalex = openalex or FakeOpenAlex()
        self.orcid = orcid or FakeOrcid()
        self.crossref = crossref or FakeCrossRef()
        self.cyberleninka = cyberleninka or FakeCyberLeninka()

    async def close(self) -> None:
        return None


def openalex_work(
    *,
    oa_id: str,
    title: str,
    doi: str = "",
    year: int = 2026,
    authors: list[tuple[str, bool]] | None = None,
    journal: str = "Russian Technological Journal",
) -> dict[str, Any]:
    """Работа OpenAlex; authors -- (имя, из МИРЭА?)."""
    authorships = []
    for name, mirea in authors or []:
        institutions = (
            [{"ror": "https://ror.org/04qrtgy16", "display_name": "MIREA - Russian Technological University"}]
            if mirea
            else [{"ror": "https://ror.org/010pmpe69", "display_name": "Lomonosov Moscow State University"}]
        )
        authorships.append({"author": {"display_name": name, "orcid": ""}, "institutions": institutions})
    return {
        "id": f"https://openalex.org/{oa_id}",
        "doi": f"https://doi.org/{doi}" if doi else "",
        "title": title,
        "publication_year": year,
        "type": "article",
        "cited_by_count": 0,
        "authorships": authorships,
        "primary_location": {"source": {"display_name": journal, "issn": ["2500-316X"], "is_in_doaj": True}},
        "biblio": {"volume": "14", "issue": "3", "first_page": "10", "last_page": "20"},
    }
