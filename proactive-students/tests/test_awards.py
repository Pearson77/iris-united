"""Автоначисления: мероприятия из events-service и опрос из users-service."""

from __future__ import annotations

from tests.conftest import DEPUTY, STUDENT, STUDENT_2


def _participants(*ids: int) -> list[dict]:
    return [
        {"profile_id": pid, "full_name": f"Студент {pid}", "study_group_id": 5, "study_group_title": "БИСО-01-24"}
        for pid in ids
    ]


def _sync(client, event_id: int, *ids: int, held_on: str = "2026-10-10", title: str = "Хакатон"):
    response = client.put(
        f"/internal/events/{event_id}/participants",
        json={"title": title, "held_on": held_on, "participants": _participants(*ids)},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _earned(client, headers) -> int:
    return client.get("/me", headers=headers).json()["balance"]["earned"]


def test_event_participants_get_default_points(client, semester):
    result = _sync(client, 100, 11, 12)
    assert result == {"status": "ok", "awarded": 2, "removed": 0, "points": 5}
    me = client.get("/me", headers=STUDENT).json()
    assert me["balance"] == {"earned": 5, "held": 0, "spent": 0, "available": 5}
    assert me["transactions"][0]["title"] == "Участие в мероприятии «Хакатон»"
    assert me["transactions"][0]["source"] == "event"


def test_event_sync_is_idempotent_and_follows_the_roster(client, semester):
    _sync(client, 100, 11, 12)
    _sync(client, 100, 11, 12)
    assert _earned(client, STUDENT) == 5
    result = _sync(client, 100, 12)
    assert result["removed"] == 1
    assert _earned(client, STUDENT) == 0
    assert _earned(client, STUDENT_2) == 5
    # Мероприятие вернули в план — состав пуст, баллы сняты.
    _sync(client, 100)
    assert _earned(client, STUDENT_2) == 0


def test_event_tariff_recomputes_points(client, semester):
    _sync(client, 100, 11)
    response = client.put("/events/100/points", json={"points": 12}, headers=DEPUTY)
    assert response.status_code == 200
    assert response.json()["effective_points"] == 12
    assert _earned(client, STUDENT) == 12
    client.put("/events/100/points", json={"points": 0}, headers=DEPUTY)
    assert _earned(client, STUDENT) == 0
    client.put("/events/100/points", json={"points": None}, headers=DEPUTY)
    assert _earned(client, STUDENT) == 5
    # Новое значение по умолчанию касается мероприятий без своего тарифа.
    client.put("/settings", json={"values": {"event_default_points": 8}}, headers=DEPUTY)
    assert _earned(client, STUDENT) == 8


def test_event_outside_semesters_gives_nothing(client, semester):
    result = _sync(client, 101, 11, held_on="2025-05-01")
    assert result["status"] == "no_semester"
    assert _earned(client, STUDENT) == 0


def test_event_of_closed_semester_is_frozen(client, semester):
    _sync(client, 100, 11)
    client.post(f"/semesters/{semester['id']}/close", headers=DEPUTY)
    result = _sync(client, 100, 11, 12)
    assert result["status"] == "semester_closed"
    rating = client.get(f"/rating?semester_id={semester['id']}", headers=STUDENT).json()
    assert [item["profile_id"] for item in rating["items"]] == [11]


def _answer(client, broadcast_id: int, profile_id: int, points: int = 4, title: str = "Как прошла неделя?"):
    return client.post(
        f"/internal/surveys/{broadcast_id}/answers",
        json={"profile_id": profile_id, "points": points, "title": title},
    )


def test_survey_answer_is_awarded_once_per_broadcast(client, semester):
    first = _answer(client, 501, 11)
    assert first.json() == {"status": "awarded", "points": 4}
    # Второе нажатие — даже другого варианта и с другим числом — ничего не меняет.
    again = _answer(client, 501, 11, points=50)
    assert again.json() == {"status": "already_awarded", "points": 4}
    # Другая рассылка — другой опрос.
    assert _answer(client, 502, 11, points=2).json()["status"] == "awarded"
    me = client.get("/me", headers=STUDENT).json()
    assert me["balance"]["earned"] == 6
    titles = {item["title"] for item in me["transactions"]}
    assert "Ответ на опрос: Как прошла неделя?" in titles
    assert me["transactions"][0]["full_name"] == "Иванов Пётр Сергеевич"
    assert me["transactions"][0]["study_group_title"] == "БИСО-01-24"


def test_survey_answer_of_employee_or_stranger_is_not_awarded(client, semester):
    assert _answer(client, 501, 20).json() == {"status": "not_student", "points": 0}
    assert _answer(client, 501, 999).json() == {"status": "not_found", "points": 0}


def test_survey_answer_points_are_validated(client, semester):
    assert _answer(client, 501, 11, points=0).status_code == 422
    assert _answer(client, 501, 11, points=101).status_code == 422


def test_survey_without_semester_is_skipped(client):
    response = _answer(client, 501, 11)
    assert response.json()["status"] == "no_semester"
