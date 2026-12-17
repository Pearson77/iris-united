"""Regression checks for strict matching, new sources and manual lookup."""

import asyncio
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select

from src.config import Settings
from src.db.models import JOB_DONE, FoundPublication, SearchJob
from src.matching.fuzzy import (
    MIN_CONFIDENCE,
    CandidateProfile,
    ExternalAuthor,
    match_author,
)
from src.matching.queries import author_queries
from src.services.sources import (
    CrossRefClient,
    CyberLeninkaClient,
    ExternalWork,
    OpenAlexClient,
    OrcidClient,
    SourceError,
)
from src.worker import schedule_due
from tests.conftest import DIRECTOR, HEAD, TEACHER
from tests.fakes import FakeCyberLeninka, FakeOrcid, FakeSources, OrcidWork
from tests.helpers import run_worker


@pytest.mark.parametrize(
    "name",
    [
        "Иваноф Иван Иванович",
        "Иванов Игорь Иванович",
        "Иванов Иван Петрович",
        "Иванов И. П.",
        "Иванов",
        "I. Ivanov",
        "Иванов И. И. И.",
        "Иванов Иваан Иванович",
    ],
)
def test_false_matches_never_reach_visibility_threshold(name):
    candidate = CandidateProfile(1, "Иванов", "Иван", "Иванович")
    result = match_author(ExternalAuthor(name, affiliations=["MIREA"]), [candidate])
    assert result is None or result.confidence < MIN_CONFIDENCE


@pytest.mark.parametrize(
    "name",
    [
        "Иванов Иван Иванович",
        "Иванов И.И.",
        "И. И. Иванов",
        "Ivanov Ivan Ivanovich",
        "Ivan Ivanovich Ivanov",
        "I. I. Ivanov",
        "Ivanov, I. I.",
    ],
)
def test_full_names_and_initials_in_both_scripts(name):
    candidate = CandidateProfile(1, "Иванов", "Иван", "Иванович")
    result = match_author(ExternalAuthor(name), [candidate])
    assert result and MIN_CONFIDENCE <= result.confidence <= 0.90


def test_ambiguous_initials_are_hidden():
    people = [
        CandidateProfile(1, "Иванов", "Иван", "Иванович"),
        CandidateProfile(2, "Иванов", "Игорь", "Ильич"),
    ]
    assert (
        match_author(ExternalAuthor("Иванов И.И."), people).confidence < MIN_CONFIDENCE
    )
    assert (
        match_author(ExternalAuthor("Иванов Иван Иванович"), people).candidate_id == 1
    )


def test_queries_keep_transliterated_initials():
    queries = author_queries(CandidateProfile(1, "Иванов", "Иван", "Иванович"))
    assert "Иванов Иван Иванович" in queries and "Иванов И. И." in queries
    assert "Ivanov Ivan Ivanovich" in queries and "Ivanov I. I." in queries
    assert len(queries) == len(set(queries))


def test_cyberleninka_adapter_pagination_and_markup():
    calls = []

    def respond(request):
        body = json.loads(request.content)
        calls.append(body)
        offset = body["from"]
        return httpx.Response(
            200,
            json={
                "found": 2,
                "articles": []
                if offset
                else [
                    {
                        "name": "<b>Научная</b> статья",
                        "authors": ["Иванов <b>И.</b> И."],
                        "year": 2026,
                        "journal": "Журнал",
                        "link": "/article/n/test",
                        "ocr": ["not identity evidence"],
                    }
                ],
            },
        )

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            return [
                w async for w in CyberLeninkaClient(http).search_works("Иванов И. И.")
            ]

    works = asyncio.run(go())
    assert calls[0] == {
        "mode": "articles",
        "q": "Иванов И. И.",
        "size": 20,
        "from": 0,
        "year_from": 2026,
        "year_to": datetime.now(ZoneInfo("Europe/Moscow")).year,
    }
    assert calls[1]["from"] == 1
    assert works[0].title == "Научная статья" and works[0].authors == ["Иванов И. И."]
    assert (
        "ocr" not in works[0].raw
        and works[0].raw["url"] == "https://cyberleninka.ru/article/n/test"
    )


def test_cyberleninka_rejects_invalid_json_and_status():
    async def go():
        for response in (
            httpx.Response(403),
            httpx.Response(200, text="captcha"),
            httpx.Response(200, json={"error": "blocked"}),
        ):
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda request, response=response: response
                )
            ) as http:
                with pytest.raises(SourceError):
                    _ = [w async for w in CyberLeninkaClient(http).search_works("test")]

    asyncio.run(go())


@pytest.mark.parametrize(
    "source,kind", [("cyberleninka", "cyberleninka"), ("crossref", "crossref_search")]
)
def test_discovery_uses_staff_names_and_is_scoped_and_deduplicated(
    client, users, source, kind
):
    adapter = FakeCyberLeninka(
        [
            ExternalWork(
                "Correct", ["Иванов И. И.", "Кузнецов О. П."], "10.2222/correct", 2026
            ),
            ExternalWork("Wrong first name", ["Иванов Игорь Иванович"], year=2026),
            ExternalWork("Mention only", ["Чужой Иван Иванович"], year=2026),
        ]
    )
    # Поиск по кафедре ВМ-3: заведующий его не запускает, задание ставится напрямую.
    assert client.post("/search/run", json={"source": source}, headers=HEAD).status_code == 403
    run_worker(
        FakeSources(**{source: adapter}),
        users,
        enqueue=[(kind, {"subdivision_ids": [1]})],
    )
    found = client.get("/found", headers=DIRECTOR).json()["items"]
    assert [(f["title"], f["profile_id"], f["source"]) for f in found] == [
        ("Correct", 10, source.upper())
    ]
    assert "Иванов Иван Иванович" in adapter.calls and "Ivanov I. I." in adapter.calls
    assert not any("Кузнецов" in q for q in adapter.calls)
    run_worker(
        FakeSources(**{source: adapter}),
        users,
        enqueue=[(kind, {"subdivision_ids": [1]})],
    )
    assert client.get("/found", headers=DIRECTOR).json()["total"] == 1


def test_hidden_legacy_findings_cannot_be_confirmed(client, database):
    async def insert():
        async with database.session() as session:
            item = FoundPublication(
                profile_id=10,
                full_name="Иванов Иван Иванович",
                title="Legacy",
                source="OPENALEX",
                confidence_score=0.74,
            )
            session.add(item)
            await session.flush()
            return item.id

    found_id = client.portal.call(insert)
    assert client.get("/found", headers=TEACHER).json()["total"] == 0
    assert client.get("/search/status", headers=DIRECTOR).json()["recent"] == []
    assert client.post(f"/found/{found_id}/confirm", headers=TEACHER).status_code == 404


def test_orcid_skips_staff_without_stored_identifier(client, users):
    class PublicOrcid(FakeOrcid):
        async def search_people(self, query):
            raise AssertionError("ORCID name discovery must not run")
            yield

        async def fetch_works_summary(self, orcid):
            raise AssertionError("No ORCID was saved for these employees")

    run_worker(FakeSources(orcid=PublicOrcid()), users, enqueue=[("orcid_all", {})])
    assert client.get("/found", headers=DIRECTOR).json()["items"] == []


def test_daily_schedule_survives_restart_and_manual_runs(client, database):
    async def go():
        settings = Settings()
        async with database.session() as session:
            session.add(
                SearchJob(
                    kind="openalex", params={"subdivision_ids": [1]}, status=JOB_DONE
                )
            )
        noon = datetime(2026, 10, 25, 9, tzinfo=timezone.utc)
        first = await schedule_due(database, settings, noon)
        assert len(first) == 4
        assert await schedule_due(database, Settings(), noon) == []
        async with database.session() as session:
            for job in (await session.execute(select(SearchJob))).scalars():
                job.status = JOB_DONE
        assert len(await schedule_due(database, settings, noon.replace(day=26))) == 4
        assert (
            await schedule_due(
                database, Settings(SCIENCE_SCHEDULE_HOUR=-1), noon.replace(day=27)
            )
            == []
        )

    client.portal.call(go)


def test_manual_add_searches_cyberleninka_and_checks_all_fields(client, users):
    response = client.post(
        "/publications",
        json={
            "title": "Точная статья",
            "authors": "Иванов Иван Иванович",
            "year": 2026,
        },
        headers=TEACHER,
    )
    pub = response.json()
    adapter = FakeCyberLeninka(
        [
            ExternalWork(
                "Точная статья",
                ["Иванов Иван Иванович"],
                "10.2222/manual",
                2026,
                "Найденный журнал",
            ),
            ExternalWork(
                "Точная статья",
                ["Иванов Игорь Иванович"],
                "10.2222/wrong",
                2026,
                "Чужой журнал",
            ),
            ExternalWork(
                "Точная статья",
                ["Иванов Иван Иванович"],
                "10.2222/old",
                2025,
                "Старый журнал",
            ),
        ]
    )
    run_worker(FakeSources(cyberleninka=adapter), users)
    actual = client.get(f"/publications/{pub['id']}", headers=TEACHER).json()
    assert actual["doi"] == "10.2222/manual" and actual["journal"] == "Найденный журнал"
    assert actual["authors"] == "Иванов Иван Иванович" and actual["year"] == 2026
    assert all(
        v in adapter.calls[0] for v in ("Точная статья", "Иванов Иван Иванович", "2026")
    )


def test_manual_ambiguous_doi_never_attaches_a_guess(client, users):
    pub = client.post(
        "/publications", json={"title": "Ambiguous", "year": 2026}, headers=TEACHER
    ).json()
    adapter = FakeCyberLeninka(
        [ExternalWork("Ambiguous", [], f"10.2222/{i}", 2026, "J") for i in (1, 2)]
    )
    run_worker(FakeSources(cyberleninka=adapter), users)
    actual = client.get(f"/publications/{pub['id']}", headers=TEACHER).json()
    assert not actual["doi"] and not actual["journal"]


def test_openalex_resolves_exact_author_then_paginates_works():
    calls = []

    def respond(request):
        calls.append(request)
        if request.url.path == "/authors":
            return httpx.Response(
                200,
                json={
                    "meta": {},
                    "results": [
                        {
                            "id": "https://openalex.org/A1",
                            "display_name": "Ivan Ivanovich Ivanov",
                        },
                        {
                            "id": "https://openalex.org/A2",
                            "display_name": "Igor Ivanovich Ivanov",
                        },
                        {
                            "id": "https://openalex.org/A3",
                            "display_name": "I. I. Ivanov",
                        },
                        {
                            "id": "https://openalex.org/A4",
                            "display_name": "Ivan Ivanov",
                        },
                    ],
                },
            )
        assert (
            request.url.params["filter"]
            == "author.id:https://openalex.org/A1,from_publication_date:2026-01-01"
        )
        cursor = request.url.params["cursor"]
        return httpx.Response(
            200,
            json={
                "meta": {"next_cursor": "second" if cursor == "*" else None},
                "results": [{"id": "W1" if cursor == "*" else "W2"}],
            },
        )

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            client = OpenAlexClient(http, ror="")
            return [
                w
                async for w in client.search_works(
                    "Ivanov Ivan Ivanovich",
                    candidate=CandidateProfile(1, "Иванов", "Иван", "Иванович"),
                )
            ]

    assert [w["id"] for w in asyncio.run(go())] == ["W1", "W2"]
    assert len(calls) == 3 and "search" not in calls[1].url.params


def test_crossref_search_limits_results_without_pagination():
    calls = []

    def respond(request):
        assert request.url.params["query.author"] == "Иванов И. И."
        assert request.url.params["rows"] == "25"
        assert "cursor" not in request.url.params
        calls.append(request)
        work = {
            "DOI": "10.2222/test",
            "title": ["Test"],
            "container-title": ["Journal"],
            "published": {"date-parts": [[2026, 1, 1]]},
            "author": [{"given": "I. I.", "family": "Ivanov"}],
        }
        return httpx.Response(
            200,
            json={
                "message": {
                    "items": [work] * 100,
                    "next-cursor": "next",
                }
            },
        )

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            return [w async for w in CrossRefClient(http).search_works("Иванов И. И.")]

    works = asyncio.run(go())
    assert len(works) == 25 and len(calls) == 1
    assert works[0].authors == ["I. I. Ivanov"] and works[0].year == 2026


def test_orcid_name_search_uses_family_and_given_fields():
    calls = []

    def respond(request):
        calls.append(request.url.params["q"])
        return httpx.Response(200, json={"expanded-result": [], "num-found": 0})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            client = OrcidClient(http)
            assert [p async for p in client.search_people("Иванов Иван Иванович")] == []
            assert [p async for p in client.search_people("Ivanov I. I.")] == []

    asyncio.run(go())
    assert calls == [
        'family-name:"Иванов" AND given-names:"Иван Иванович"',
        'family-name:"Ivanov" AND given-names:I*',
    ]


def test_migration_only_invalidates_pending_legacy_matches(monkeypatch):
    import importlib.util
    import sqlite3
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[1]
        / "alembic/versions/20261025_0002_strict_matching.py"
    )
    spec = importlib.util.spec_from_file_location("strict_matching_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with sqlite3.connect(":memory:") as conn:
        conn.execute("ATTACH DATABASE ':memory:' AS science")
        conn.execute(
            "CREATE TABLE science.found_publications (status TEXT, match_method TEXT, confidence_score REAL)"
        )
        rows = [
            ("PENDING", "exact_initials_affiliation", 0.95),
            ("CONFIRMED", "exact_initials", 0.90),
            ("REJECTED", "surname_only", 0.4),
            ("PENDING", "orcid", 1.0),
            ("PENDING", "strict_initials", 0.8),
        ]
        conn.executemany(
            "INSERT INTO science.found_publications VALUES (?, ?, ?)", rows
        )
        monkeypatch.setattr(migration.op, "execute", lambda sql: conn.execute(str(sql)))
        migration.upgrade()
        actual = conn.execute("SELECT * FROM science.found_publications").fetchall()
        assert actual[0] == ("PENDING", "legacy_unverified", 0)
        assert actual[1:] == rows[1:]


def test_migration_graph_has_one_connected_head():
    from pathlib import Path

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    script = ScriptDirectory.from_config(config)
    assert script.get_heads() == ["0006_clear_search_history"]
    assert [rev.revision for rev in script.walk_revisions()] == [
        "0006_clear_search_history",
        "0005_clear_search_history",
        "0004_restart_search",
        "0003_reset_discovery",
        "0002_strict_matching",
        "0001_science_initial",
    ]


@pytest.mark.parametrize("saved_id", [False, True])
def test_manual_orcid_lookup_uses_only_saved_staff_ids(client, users, saved_id):
    orcid = "0000-0002-1825-0097"
    if saved_id:
        assert (
            client.put(
                "/identifiers/me", json={"orcid": orcid}, headers=TEACHER
            ).status_code
            == 200
        )
    pub = client.post(
        "/publications", json={"title": "Saved identity", "year": 2026}, headers=TEACHER
    ).json()

    class SavedOrcid(FakeOrcid):
        def __init__(self, works):
            super().__init__(works)
            self.calls = []

        async def search_people(self, query):
            raise AssertionError("Manual lookup must not discover ORCID by name")
            yield

        async def fetch_works_summary(self, value):
            self.calls.append(value)
            assert value == orcid
            return await super().fetch_works_summary(value)

    adapter = SavedOrcid(
        {
            orcid: [
                OrcidWork(1, title="Saved identity", doi="10.2222/saved", year="2026")
            ]
        }
    )
    run_worker(FakeSources(orcid=adapter), users)
    actual = client.get(f"/publications/{pub['id']}", headers=TEACHER).json()
    assert bool(adapter.calls) is saved_id
    assert actual["doi"] == ("10.2222/saved" if saved_id else "")
