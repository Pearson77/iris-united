from decimal import Decimal
from itertools import product

import pytest

from tests.conftest import ADMIN, DEPUTY, STUDENT, STUDENT_2, TEACHER, _headers
from tests.test_achievements import _submit, PDF
from src.main import app
from src.services.achievement_scoring import CATEGORIES, LEVELS, INVOLVEMENTS, score
from src.services.users_client import UsersServiceError


def test_all_90_weighted_tariffs_are_exact():
    for category, level, involvement in product([c for c in CATEGORIES if c[0] in {"competitions", "community", "sport_creativity"}], LEVELS, INVOLVEMENTS):
        assert score(category[2], level[0], involvement[0])[2] == (
            Decimal(category[2]) * Decimal(level[2]) * Decimal(involvement[2]))
    assert score(2, "university", "volunteer")[2] == Decimal("3.38")
    assert score(5, "university", "organizer")[2] == Decimal("9.75")


def test_catalog_and_required_criteria(client, semester):
    meta = client.get("/meta", headers=DEPUTY).json()
    assert [(c["title"], c["default_points"]) for c in meta["categories"]] == [(c[1], c[2]) for c in CATEGORIES]
    assert len(meta["achievement_levels"]) == 6
    assert len(meta["involvements"]) == 5
    valid = {"title": "Сертификат", "category_id": str(next(c for c in meta["categories"] if c["code"] == "community")["id"]),
             "level_code": "university", "involvement_code": "organizer"}
    for missing in ["title", "category_id", "level_code", "involvement_code"]:
        data = {k: v for k, v in valid.items() if k != missing}
        assert client.post("/achievements", data=data, files=[("files", ("a.pdf", PDF, "application/pdf"))], headers=STUDENT).status_code == 422
    for key in ["level_code", "involvement_code"]:
        assert client.post("/achievements", data={**valid, key: "invented"}, files=[("files", ("a.pdf", PDF, "application/pdf"))], headers=STUDENT).status_code == 422


def test_fractional_award_snapshot_balance_report_and_history(client, semester):
    first = _submit(client).json()
    second = _submit(client).json()
    assert first["calculated_points"] is None
    assert client.get(f"/achievements/{first['id']}", headers=DEPUTY).json()["calculated_points"] == 3.38
    assert first["level_title"] == "Университетский"
    assert client.patch(f"/categories/{first['category_id']}", json={"default_points": 10}, headers=DEPUTY).status_code == 200
    for achievement in [first, second]:
        decision = client.post(f"/achievements/{achievement['id']}/review", json={"decision": "approve"}, headers=DEPUTY)
        assert decision.status_code == 200, decision.text
        assert decision.json()["awarded_points"] == 3.38
    assert client.get("/me", headers=STUDENT).json()["balance"]["available"] == 6.76
    assert client.get("/rating", headers=STUDENT).json()["items"][0]["earned"] == 6.76
    assert client.post("/students/summary", json={"profile_ids": [11]}, headers=TEACHER).json()["items"][0]["earned"] == 6.76
    assert client.post("/internal/students/initiative-summary", json={"profile_ids": [11]}).json()["items"][0]["earned"] == 6.76
    assert client.get("/internal/profiles/11/initiative-history").json()["earned"] == 6.76
    prize = client.post("/prizes", json={"title": "Значок", "price": 5}, headers=DEPUTY).json()
    assert client.put("/internal/reservations/1", json={"profile_id": 11, "prize_id": prize["id"], "quantity": 1, "state": "held"}).status_code == 200
    assert client.get("/me", headers=STUDENT).json()["balance"]["available"] == 1.76
    assert client.post(f"/semesters/{semester['id']}/close", headers=DEPUTY).status_code == 200
    assert client.get("/reports/semester", headers=TEACHER).json()["items"][0]["earned"] == 6.76
    assert client.post(f"/achievements/{first['id']}/review", json={"decision": "reject", "comment": "Поздно"}, headers=DEPUTY).status_code == 409


@pytest.mark.parametrize("role", ["department_head", "deputy_department_head", "educational_work_responsible"])
def test_department_review_scope_including_attachments_and_transfer(client, semester, role):
    people = app.state.users_client.people
    people[11]["study_group_subdivision_id"] = 101
    people[12]["study_group_subdivision_id"] = 102
    people[30]["subdivision_ids"] = [101]
    reviewer = _headers(30, "reviewer", role, "proactive.achievements.review.unit")
    mine = _submit(client).json()
    foreign = _submit(client, headers=STUDENT_2).json()
    listing = client.get("/achievements?scope=all", headers=reviewer).json()
    assert listing["total"] == 1
    assert listing["status_counts"] == {"pending": 1}
    assert listing["items"][0]["id"] == mine["id"]
    assert client.get(f"/achievements/{mine['id']}", headers=reviewer).json()["can_review"] is True
    assert client.get(f"/achievements/{foreign['id']}", headers=reviewer).status_code == 404
    foreign_file = foreign["attachments"][0]["url"].removeprefix("/api/proactive")
    assert client.get(foreign_file, headers=reviewer).status_code == 404
    own_file = mine["attachments"][0]["url"].removeprefix("/api/proactive")
    assert client.get(own_file, headers=reviewer).status_code == 200
    assert client.post(f"/achievements/{foreign['id']}/review", json={"decision": "approve"}, headers=reviewer).status_code == 404
    assert client.post(f"/achievements/{mine['id']}/review", json={"decision": "approve"}, headers=reviewer).status_code == 200
    assert client.post("/transactions", json={"profile_id": 12, "points": 10, "title": "Обход"}, headers=reviewer).status_code == 403
    people[11]["study_group_subdivision_id"] = 102
    assert client.get(f"/achievements/{mine['id']}", headers=reviewer).status_code == 404
    assert client.get("/achievements", headers=reviewer).json()["total"] == 0
    for headers in [ADMIN, DEPUTY]:
        assert client.get(f"/achievements/{foreign['id']}", headers=headers).status_code == 200


def test_department_lookup_failure_never_grants_review(client, semester, monkeypatch):
    people = app.state.users_client.people
    people[30]["subdivision_ids"] = [101]
    body = _submit(client).json()
    reviewer = _headers(30, "head", "department_head", "proactive.achievements.review.unit")
    async def broken(*args, **kwargs):
        raise UsersServiceError("offline")
    monkeypatch.setattr(app.state.users_client, "scope_info", broken)
    assert client.get("/achievements?scope=all", headers=reviewer).status_code == 503
    assert client.post(f"/achievements/{body['id']}/review", json={"decision": "approve"}, headers=reviewer).status_code == 503
