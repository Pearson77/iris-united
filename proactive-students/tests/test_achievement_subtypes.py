import asyncio
from decimal import Decimal

import pytest
from sqlalchemy import update

from src.db.models import SemesterResult
from src.main import app
from src.services.achievement_scoring import prepare_score
from tests.conftest import DEPUTY, STUDENT, TEACHER
from tests.test_achievements import PDF


def submit(client, category_code, subtype_code="", **extra):
    category = next(c for c in client.get("/meta", headers=STUDENT).json()["categories"] if c["code"] == category_code)
    return client.post("/achievements", headers=STUDENT,
        data={"title": "Подтверждённое достижение", "category_id": str(category["id"]), "subtype_code": subtype_code, **extra},
        files=[("files", ("proof.pdf", PDF, "application/pdf"))])


@pytest.mark.parametrize("category,subtype,expected", [
    ("project_work", "internship", 10), ("project_work", "employment", 15),
    ("project_work", "startup", 10), ("project_work", "university_project", 10),
    ("academic", "publication", 3), ("academic", "publication_presentation", 5),
    ("academic", "patent", 5),
])
def test_fixed_subtypes_without_multipliers(client, semester, category, subtype, expected):
    created = submit(client, category, subtype)
    assert created.status_code == 201, created.text
    achievement = created.json()
    assert achievement["scoring_mode"] == "fixed"
    assert achievement["suggested_points"] is None
    assert client.get(f"/achievements/{achievement['id']}", headers=DEPUTY).json()["suggested_points"] == expected
    assert achievement["level_code"] is None
    assert achievement["involvement_code"] is None
    reviewed = client.post(f"/achievements/{achievement['id']}/review", json={"decision": "approve"}, headers=DEPUTY)
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["awarded_points"] == expected
    assert client.get("/me", headers=STUDENT).json()["balance"]["earned"] == expected
    assert submit(client, category, subtype, level_code="international", involvement_code="winner").status_code == 422
    assert client.post(f"/achievements/{achievement['id']}/review", json={"decision": "approve", "points": 999}, headers=DEPUTY).status_code == 200


@pytest.mark.parametrize("category,subtype", [("project_work", "other"), ("academic", "other"), ("other", "")])
def test_other_requires_reviewers_points(client, semester, category, subtype):
    created = submit(client, category, subtype)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["scoring_mode"] == "manual"
    assert body["calculated_points"] is None and body["suggested_points"] is None
    url = f"/achievements/{body['id']}/review"
    assert client.post(url, json={"decision": "approve"}, headers=DEPUTY).status_code == 422
    reviewed = client.post(url, json={"decision": "approve", "points": 12.75}, headers=DEPUTY)
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["awarded_points"] == 12.75
    assert client.get("/me", headers=STUDENT).json()["balance"]["earned"] == 12.75


def test_incompatible_and_missing_criteria_are_rejected(client, semester):
    for category in ["project_work", "academic"]:
        assert submit(client, category).status_code == 422
        assert submit(client, category, "unknown").status_code == 422
    assert submit(client, "community", "employment", level_code="national", involvement_code="participant").status_code == 422
    assert submit(client, "other", level_code="national").status_code == 422
    assert prepare_score("academic", 99, "publication_presentation", "", "")["calculated_points"] == Decimal("5.00")


def test_preserve_historical_categories_without_thresholds(client, semester):
    assert submit(client, "project_work", "employment").status_code == 201
    client.post("/achievements/1/review", json={"decision": "approve"}, headers=DEPUTY)
    assert client.post(f"/semesters/{semester['id']}/close", headers=DEPUTY).status_code == 200
    async def historical_snapshot():
        async with app.state.database.session() as session:
            await session.execute(update(SemesterResult).values(level_title="Историческая категория"))
    asyncio.run(historical_snapshot())
    assert client.get("/me", headers=STUDENT).json()["level"]["title"] == "Историческая категория"
    assert client.get("/students/11", headers=TEACHER).json()["level"]["title"] == "Историческая категория"
    assert client.get("/reports/semester", headers=TEACHER).json()["items"][0]["level_title"] == "Историческая категория"
