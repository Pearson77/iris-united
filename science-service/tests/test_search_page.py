"""«Поиск статей»: источники, запуск, расписание воркера."""

import asyncio
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from src.config import Settings
from src.core.database import Database
from src.db.models import JOB_OPENALEX, JOB_ORCID_ALL, FoundPublication, SearchJob
from src.worker import schedule_due
from tests.conftest import DIRECTOR, HEAD
from tests.fakes import FakeOpenAlex, FakeSources
from tests.helpers import run_worker


def test_status_lists_sources_like_the_portal(client):
    data = client.get("/search/status", headers=DIRECTOR).json()
    by_id = {s["id"]: s for s in data["sources"]}
    assert [s["id"] for s in data["sources"]] == ["openalex", "crossref", "orcid", "cyberleninka"]
    assert by_id["openalex"]["status"] == "connected" and by_id["crossref"]["status"] == "connected"
    assert by_id["cyberleninka"]["status"] == "connected"
    assert data["recent"] == [] and data["last_sync_at"] is None


def test_paid_source_is_not_implemented(client):
    resp = client.post("/search/run", json={"source": "scopus"}, headers=DIRECTOR)
    assert resp.status_code == 422


def test_crossref_needs_valid_doi(client):
    assert client.post("/search/run", json={"source": "crossref", "doi": "bad"}, headers=DIRECTOR).status_code == 400
    ok = client.post("/search/run", json={"source": "crossref", "doi": "https://doi.org/10.1000/x"}, headers=DIRECTOR)
    assert ok.status_code == 202 and ok.json()["job"]["kind"] == "crossref"


def test_same_job_is_not_queued_twice(client):
    first = client.post("/search/run", json={"source": "orcid"}, headers=DIRECTOR).json()["job"]["id"]
    second = client.post("/search/run", json={"source": "orcid"}, headers=DIRECTOR).json()["job"]["id"]
    assert first == second
    # Заведующий поиск не запускает.
    assert client.post("/search/run", json={"source": "orcid"}, headers=HEAD).status_code == 403


def test_failed_job_is_recorded(client, users):
    class Broken(FakeOpenAlex):
        async def search_works(self, *args, **kwargs):
            raise RuntimeError("openalex down")
            yield

    client.post("/search/run", json={"source": "openalex"}, headers=DIRECTOR)
    run_worker(FakeSources(openalex=Broken()), users)
    jobs = client.get("/search/status", headers=DIRECTOR).json()["jobs"]
    assert jobs[0]["status"] == "failed" and "openalex down" in jobs[0]["error"]


def test_status_shows_last_sync_and_recent(client, users):
    from tests.test_found import WORKS

    client.post("/search/run", json={"source": "openalex"}, headers=DIRECTOR)
    run_worker(FakeSources(openalex=FakeOpenAlex(WORKS)), users)
    data = client.get("/search/status", headers=DIRECTOR).json()
    assert data["last_sync_at"] is not None
    assert data["jobs"][0]["result"]["new_items"] == 4
    assert len(data["recent"]) == 4


def test_schedule_due(client):
    async def go():
        database = Database(os.environ["DATABASE_URL"])
        settings = Settings()
        try:
            # 04:59 MSK: no scheduled sources yet.
            early = datetime(2026, 10, 25, 1, 59, tzinfo=timezone.utc)
            first = await schedule_due(database, settings, early)
            # 05:00 MSK: all four sources are due.
            later = datetime(2026, 10, 25, 2, 0, tzinfo=timezone.utc)
            second = await schedule_due(database, settings, later)
            third = await schedule_due(database, settings, later)
            async with database.session() as s:
                kinds = [j.kind for j in (await s.execute(select(SearchJob).order_by(SearchJob.id))).scalars()]
            return first, second, third, kinds
        finally:
            await database.dispose()

    first, second, third, kinds = asyncio.run(go())
    assert first == []
    assert second == ["cyberleninka", JOB_ORCID_ALL, "crossref_search", JOB_OPENALEX]
    assert third == []
    assert kinds == second


def test_status_limits_latest_runs_and_findings_without_losing_last_sync(client, database):
    start = datetime(2026, 10, 26, 0, tzinfo=timezone.utc)

    async def insert():
        async with database.session() as session:
            for i in range(8):
                session.add(SearchJob(
                    kind="openalex", status="done" if i == 0 else "failed",
                    created_at=start + timedelta(minutes=i),
                    finished_at=start if i == 0 else None,
                ))
                session.add(FoundPublication(
                    profile_id=10, full_name="Иванов Иван Иванович", title=f"Paper {i}",
                    source="OPENALEX", confidence_score=0.9,
                    created_at=start + timedelta(minutes=i),
                ))

    client.portal.call(insert)
    data = client.get("/search/status", headers=DIRECTOR).json()
    assert [j["id"] for j in data["jobs"]] == [8, 7, 6, 5, 4]
    assert [f["title"] for f in data["recent"]] == [f"Paper {i}" for i in [7, 6, 5, 4, 3]]
    assert datetime.fromisoformat(data["last_sync_at"]).replace(tzinfo=timezone.utc) == start
    assert client.get("/found", headers=DIRECTOR).json()["total"] == 8
