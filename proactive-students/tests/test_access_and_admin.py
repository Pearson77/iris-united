from __future__ import annotations

from tests.conftest import ADMIN, DEPUTY, OUTSIDER, STUDENT, TEACHER


def test_health_is_public(client):
    assert client.get("/health").json()["status"] == "ok"


def test_section_needs_a_proactive_permission(client):
    assert client.get("/meta").status_code == 401
    assert client.get("/meta", headers=OUTSIDER).status_code == 403
    assert client.get("/meta", headers=STUDENT).status_code == 200


def test_meta_tells_capabilities(client):
    student = client.get("/meta", headers=STUDENT).json()
    assert student["can_participate"] is True
    assert student["can_review"] is False and student["can_manage"] is False
    teacher = client.get("/meta", headers=TEACHER).json()
    assert teacher["can_view_reports"] is True and teacher["can_participate"] is False
    deputy = client.get("/meta", headers=DEPUTY).json()
    assert deputy["can_review"] and deputy["can_issue"] and deputy["can_manage"]
    admin = client.get("/meta", headers=ADMIN).json()
    assert admin["can_manage"] is True


def test_only_managers_configure_the_section(client):
    body = {"title": "Призёр олимпиады", "default_points": 20}
    assert client.post("/categories", json=body, headers=STUDENT).status_code == 403
    assert client.post("/categories", json=body, headers=TEACHER).status_code == 403
    assert client.post("/categories", json=body, headers=DEPUTY).status_code == 201
    assert client.post("/prizes", json={"title": "Ручка", "price": 5}, headers=STUDENT).status_code == 403


def test_only_one_active_semester(client, semester):
    second = client.post(
        "/semesters",
        json={"title": "Весна 2027", "starts_on": "2027-02-01", "ends_on": "2027-06-30"},
        headers=DEPUTY,
    )
    assert second.status_code == 409
    assert "Осень 2026" in second.json()["detail"]
    meta = client.get("/meta", headers=STUDENT).json()
    assert meta["active_semester"]["title"] == "Осень 2026"


def test_semester_dates_are_validated(client):
    response = client.post(
        "/semesters",
        json={"title": "Ошибка", "starts_on": "2027-02-01", "ends_on": "2026-06-30"},
        headers=DEPUTY,
    )
    assert response.status_code == 422


def test_threshold_categories_are_retired(client):
    assert client.post("/levels", json={"title": "Высокая", "min_points": 80}, headers=DEPUTY).status_code == 409
    assert client.patch("/levels/1", json={"min_points": 100}, headers=DEPUTY).status_code == 409
    assert client.delete("/levels/1", headers=DEPUTY).status_code == 409
    assert client.get("/meta", headers=STUDENT).json()["levels"] == []


def test_settings_have_defaults_and_can_be_changed(client):
    items = {item["key"]: item for item in client.get("/settings", headers=DEPUTY).json()["items"]}
    assert items["event_default_points"]["value"] == 5
    # Баллы за опрос задаёт рассылка, а не настройки раздела.
    assert "survey_points" not in items
    response = client.put("/settings", json={"values": {"event_default_points": 7}}, headers=DEPUTY)
    assert response.status_code == 200
    items = {item["key"]: item for item in response.json()["items"]}
    assert items["event_default_points"]["value"] == 7
    assert client.put("/settings", json={"values": {"survey_points": 1}}, headers=DEPUTY).status_code == 422
    assert client.put("/settings", json={"values": {"nope": 1}}, headers=DEPUTY).status_code == 422


def test_internal_routes_check_the_token(client, monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "secret")
    answer = {"profile_id": 11, "points": 3, "title": "Анкета"}
    response = client.post("/internal/surveys/7/answers", json=answer)
    assert response.status_code == 403
    response = client.post(
        "/internal/surveys/7/answers",
        json=answer,
        headers={"X-Internal-Token": "secret"},
    )
    assert response.status_code == 200
