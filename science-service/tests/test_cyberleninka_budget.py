import asyncio
import importlib.util
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from src.db.models import SearchJob
from src.matching.fuzzy import CandidateProfile
from src.services.search import Staff, sync_name_source
from src.services.sources import CyberLeninkaClient, ExternalWork
from tests.conftest import DIRECTOR
from tests.fakes import FakeSources


@pytest.mark.parametrize("author", [True, False])
def test_adapter_limits_pagination_and_filters_years_remotely(author):
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        start = body["from"]
        count = 7 if start == 0 else 100  # upstream may ignore size
        return httpx.Response(
            200,
            json={
                "found": 1000,
                "articles": [
                    {"name": f"Paper {i}", "year": 2026, "authors": []}
                    for i in range(start, start + count)
                ],
            },
        )

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            return [
                w
                async for w in CyberLeninkaClient(http).search_works(
                    "Author", author=author
                )
            ]

    works = asyncio.run(go())
    assert len(works) == 20
    assert [work.title for work in works] == [f"Paper {i}" for i in range(20)]
    assert [(r["from"], r["size"]) for r in requests] == [(0, 20), (7, 13)]
    if author:
        assert all(
            r["year_from"] == 2026
            and r["year_to"] == datetime.now(ZoneInfo("Europe/Moscow")).year
            for r in requests
        )
    else:
        assert all("year_from" not in r and "year_to" not in r for r in requests)


@pytest.mark.parametrize("payload", [{"found": 0}, {"found": 0, "articles": None}])
def test_empty_search_is_not_a_source_error(payload):
    async def go():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json=payload))
        ) as http:
            return [
                w async for w in CyberLeninkaClient(http).search_works("Missing Author")
            ]

    assert asyncio.run(go()) == []


@pytest.mark.parametrize("source,budget", [("cyberleninka", 20), ("crossref", 25)])
@pytest.mark.parametrize("first_batch", [100, 12])
def test_results_are_shared_across_all_name_variants(
    client, users, database, source, budget, first_batch
):
    class Adapter:
        def __init__(self):
            self.limits = []

        async def search_works(self, query, *, limit=None):
            self.limits.append(limit)
            count = first_batch if len(self.limits) == 1 else 100
            for i in range(count):
                yield ExternalWork(
                    f"Paper {len(self.limits)}-{i}", ["Иванов Иван Иванович"], year=2026
                )

    adapter = Adapter()

    async def go():
        async with database.session() as session:
            return await sync_name_source(
                session,
                FakeSources(**{source: adapter}),
                Staff(
                    [CandidateProfile(10, "Иванов", "Иван", "Иванович")],
                    {10: "Иванов Иван Иванович"},
                ),
                source,
            )

    result = client.portal.call(go)
    assert adapter.limits == (
        [budget] if first_batch >= budget else [budget, budget - first_batch]
    )
    assert result["total_fetched"] == budget and result["new_items"] == budget
    assert client.get("/found", headers=DIRECTOR).json()["total"] == budget


@pytest.mark.parametrize("revision", ["0005", "0006"])
def test_clear_history_migration_preserves_all_scientific_data(revision):
    path = (
        Path(__file__).resolve().parents[1]
        / f"alembic/versions/20261026_{revision}_clear_search_history.py"
    )
    spec = importlib.util.spec_from_file_location("clear_search_history", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS science")
        SearchJob.__table__.create(connection)
        connection.execute(
            sa.insert(SearchJob.__table__),
            [
                {"kind": "old", "status": status}
                for status in ("queued", "running", "done", "failed")
            ],
        )
        for table in (
            "publications",
            "found_publications",
            "publication_authors",
            "staff_identifiers",
        ):
            connection.exec_driver_sql(f"CREATE TABLE science.{table} (id INTEGER)")
            connection.exec_driver_sql(f"INSERT INTO science.{table} VALUES (1)")
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
        assert (
            connection.execute(
                sa.select(sa.func.count()).select_from(SearchJob.__table__)
            ).scalar_one()
            == 0
        )
        for table in (
            "publications",
            "found_publications",
            "publication_authors",
            "staff_identifiers",
        ):
            assert connection.exec_driver_sql(
                f"SELECT id FROM science.{table}"
            ).all() == [(1,)]
    engine.dispose()
