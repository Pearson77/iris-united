"""Рейтинг, категории активности, итоги семестра и ручные начисления."""

from __future__ import annotations

from base64 import b64decode

from tests.conftest import DEPUTY, STUDENT, STUDENT_2, TEACHER


def _give(client, profile_id: int, points: int, title="Помощь кафедре"):
    response = client.post(
        "/transactions",
        json={"profile_id": profile_id, "points": points, "title": title},
        headers=DEPUTY,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_rating_orders_and_ties(client, semester):
    _give(client, 11, 50)
    _give(client, 12, 50)
    _give(client, 13, 90)
    rating = client.get("/rating", headers=STUDENT).json()
    assert [(item["place"], item["profile_id"]) for item in rating["items"]] == [
        (1, 13),
        (2, 11),
        (2, 12),
    ]
    assert rating["me"]["place"] == 2
    assert {group["title"] for group in rating["groups"]} == {"БИСО-01-24", "БИСО-02-24"}
    only_group = client.get("/rating?study_group_id=6", headers=STUDENT).json()
    assert [item["profile_id"] for item in only_group["items"]] == [12]
    # Категории — для преподавателей; студенту в чужих строках они не видны.
    assert all(item["level_title"] == "" for item in rating["items"])


def test_no_category_or_progress_before_classification(client, semester):
    _give(client, 11, 40)
    me = client.get("/me", headers=STUDENT).json()
    assert me["level"] is None
    assert me["next_level"] is None
    assert me["points_to_next_level"] is None
    assert me["place"] == 1


def test_manual_award_notifies_and_can_be_cancelled(client, semester, sender):
    row = _give(client, 11, 10, title="Организация субботника")
    assert row["full_name"] == "Иванов Пётр Сергеевич"
    assert sender.messages[-1]["profile_id"] == 11
    assert "+10 баллов — Организация субботника" in sender.messages[-1]["text"]
    assert client.delete(f"/transactions/{row['id']}", headers=DEPUTY).status_code == 204
    assert client.get("/me", headers=STUDENT).json()["balance"]["earned"] == 0


def test_manual_award_needs_reviewer_and_known_student(client, semester):
    body = {"profile_id": 11, "points": 5, "title": "x"}
    assert client.post("/transactions", json=body, headers=TEACHER).status_code == 403
    assert client.post("/transactions", json={**body, "profile_id": 999}, headers=DEPUTY).status_code == 404
    assert client.post("/transactions", json={**body, "points": 0}, headers=DEPUTY).status_code == 422


def test_student_search(client):
    response = client.get("/students/search?full_name=Иванов", headers=DEPUTY)
    assert response.json()["items"][0]["profile_id"] == 11
    assert client.get("/students/search?full_name=Иванов", headers=STUDENT).status_code == 403


def test_report_for_teachers(client, semester):
    _give(client, 11, 90)
    _give(client, 12, 35)
    _give(client, 13, 10)
    assert client.get("/reports/semester", headers=STUDENT).status_code == 403
    report = client.get("/reports/semester", headers=TEACHER).json()
    assert [(item["profile_id"], item["level_title"]) for item in report["items"]] == [
        (11, "Без категории"),
        (12, "Без категории"),
        (13, "Без категории"),
    ]
    assert report["levels"] == [
        {"title": "Умеренная", "count": 0},
        {"title": "Высокая", "count": 0},
        {"title": "Наивысшая", "count": 0},
        {"title": "Без категории", "count": 3},
    ]
    high = client.get("/reports/semester?level=Высокая", headers=TEACHER).json()
    assert high["items"] == []
    export = client.get("/reports/semester/export", headers=TEACHER).json()
    assert export["file_name"].endswith(".xlsx")
    assert b64decode(export["content_base64"])[:2] == b"PK"
    card = client.get("/students/11", headers=TEACHER).json()
    assert card["balance"]["earned"] == 90
    assert card["level"] is None


def test_closing_semester_freezes_results_and_resets(client, semester):
    _give(client, 11, 90)
    closed = client.post(f"/semesters/{semester['id']}/close", headers=DEPUTY)
    assert closed.status_code == 200
    assert closed.json()["students"] == 1
    # No clustering yet: closing saves the points but does not invent a category.
    report = client.get(f"/reports/semester?semester_id={semester['id']}", headers=TEACHER).json()
    assert report["items"][0]["level_title"] == "Без категории"
    assert client.get(f"/me?semester_id={semester['id']}", headers=STUDENT).json()["level"] is None
    # Закрытый семестр больше не меняется.
    assert client.post(
        "/transactions", json={"profile_id": 11, "points": 5, "title": "x"}, headers=DEPUTY
    ).status_code == 409

    spring = client.post(
        "/semesters",
        json={"title": "Весна 2027", "starts_on": "2027-02-01", "ends_on": "2027-06-30"},
        headers=DEPUTY,
    )
    assert spring.status_code == 201
    me = client.get("/me", headers=STUDENT).json()
    assert me["semester"]["title"] == "Весна 2027"
    assert me["balance"] == {"earned": 0, "held": 0, "spent": 0, "available": 0}
    previous = client.get(f"/me?semester_id={semester['id']}", headers=STUDENT).json()
    assert previous["balance"]["earned"] == 90
    assert client.get("/rating", headers=STUDENT_2).json()["items"] == []
