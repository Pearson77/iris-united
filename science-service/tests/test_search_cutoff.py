import asyncio

import httpx
import pytest

from src.db.models import JOB_ORCID_ALL, Publication
from src.services.sources import CrossRefClient, ExternalWork, OrcidWork
from tests.conftest import DIRECTOR, HEAD, TEACHER
from tests.fakes import (
    FakeCyberLeninka,
    FakeOpenAlex,
    FakeOrcid,
    FakeSources,
    openalex_work,
)
from tests.helpers import run_worker


def test_openalex_excludes_old_and_undated_works(client, users):
    works = [
        openalex_work(
            oa_id=f"W{i}",
            title=f"Paper {i}",
            year=year,
            authors=[("Ivan Ivanovich Ivanov", True)],
        )
        for i, year in enumerate([2025, 2026, 2027, None])
    ]
    run_worker(
        FakeSources(openalex=FakeOpenAlex(works)), users, enqueue=[("openalex", {})]
    )
    items = client.get("/found", headers=DIRECTOR).json()["items"]
    assert {item["title"] for item in items} == {"Paper 1", "Paper 2"}


@pytest.mark.parametrize(
    "source,kind", [("crossref", "crossref_search"), ("cyberleninka", "cyberleninka")]
)
def test_name_discovery_excludes_old_and_undated_works(client, users, source, kind):
    adapter = FakeCyberLeninka(
        [
            ExternalWork(f"Paper {i}", ["Иванов Иван Иванович"], year=year)
            for i, year in enumerate([2025, 2026, 2027, None])
        ]
    )
    run_worker(FakeSources(**{source: adapter}), users, enqueue=[(kind, {})])
    items = client.get("/found", headers=DIRECTOR).json()["items"]
    assert {item["title"] for item in items} == {"Paper 1", "Paper 2"}


def test_saved_orcid_excludes_old_and_undated_works(client, users):
    orcid = "0000-0002-1825-0097"
    client.put("/identifiers/me", json={"orcid": orcid}, headers=TEACHER)
    adapter = FakeOrcid(
        {
            orcid: [
                OrcidWork(i, title=f"Paper {i}", doi=f"10.2222/work{i}", year=year)
                for i, year in enumerate(["2025", "2026", "2027", ""])
            ]
        }
    )
    run_worker(FakeSources(orcid=adapter), users, enqueue=[(JOB_ORCID_ALL, {})])
    items = client.get("/found", headers=TEACHER).json()["items"]
    assert {item["title"] for item in items} == {"Paper 1", "Paper 2"}


def test_confirmation_is_persisted_outside_inbox(client, users, database):
    adapter = FakeCyberLeninka(
        [ExternalWork("Confirm me", ["Иванов Иван Иванович"], year=2026)]
    )
    run_worker(FakeSources(cyberleninka=adapter), users, enqueue=[("cyberleninka", {})])
    item = client.get("/found", headers=TEACHER).json()["items"][0]
    pub = client.post(f"/found/{item['id']}/confirm", headers=HEAD).json()[
        "publication"
    ]

    async def confirmed():
        async with database.session() as session:
            return (await session.get(Publication, pub["id"])).is_confirmed

    assert client.portal.call(confirmed) is True


def test_openalex_uses_actual_publication_date_at_the_boundary(client, users):
    works = []
    for i, published in enumerate(["2025-12-31", "2026-01-01"]):
        work = openalex_work(
            oa_id=f"W{i}",
            title=f"Paper {i}",
            year=2026,
            authors=[("Ivan Ivanovich Ivanov", True)],
        )
        work["publication_date"] = published
        works.append(work)
    run_worker(
        FakeSources(openalex=FakeOpenAlex(works)), users, enqueue=[("openalex", {})]
    )
    assert [
        item["title"] for item in client.get("/found", headers=DIRECTOR).json()["items"]
    ] == ["Paper 1"]


def test_crossref_uses_publication_year_not_indexing_and_keeps_manual_lookup_unrestricted():
    queries = []

    def respond(request):
        queries.append(dict(request.url.params))
        return httpx.Response(
            200,
            json={
                "message": {
                    "items": [
                        {
                            "title": ["Old online paper"],
                            "published": {"date-parts": [[2026, 1, 1]]},
                            "published-online": {"date-parts": [[2025, 12, 31]]},
                            "indexed": {"date-parts": [[2026, 10, 25]]},
                        }
                    ]
                }
            },
        )

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            adapter = CrossRefClient(http)
            assert [
                work.year async for work in adapter.search_works("Иванов И. И.")
            ] == [2025]
            assert [
                work.year
                async for work in adapter.search_works("Old paper", author=False)
            ] == [2025]

    asyncio.run(go())
    assert queries[0]["filter"] == "from-pub-date:2026-01-01"
    assert "filter" not in queries[1]
