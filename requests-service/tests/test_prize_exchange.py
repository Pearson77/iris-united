"""Заявка на обмен баллов «Инициативного студента» на приз."""

from __future__ import annotations

from tests.conftest import ACTIVE_STUDENT, DEPUTY, EMPLOYEE, ISSUER, STUDENT


def _exchange(client, headers=ACTIVE_STUDENT, prize_id=1, quantity=1):
    return client.post(
        "/requests",
        data={"type": "prize_exchange", "prize_id": str(prize_id), "quantity": str(quantity)},
        headers=headers,
    )


def _status(client, request_id, status, headers=ISSUER, comment=""):
    return client.post(
        f"/requests/{request_id}/status",
        json={"status": status, "comment": comment},
        headers=headers,
    )


def test_exchange_type_is_offered_only_to_point_holders(client):
    student_types = [item["code"] for item in client.get("/requests/types", headers=ACTIVE_STUDENT).json()["items"]]
    assert student_types == ["news", "prize_exchange", "appeal"]
    exchange = client.get("/requests/types", headers=ACTIVE_STUDENT).json()["items"][1]
    assert exchange["auto_title"] is True and exchange["reserves_points"] is True
    assert exchange["fields"][0]["kind"] == "prize"
    assert exchange["fields"][0]["options_url"] == "/api/proactive/prizes"
    assert exchange["attachments"]["allowed"] is False
    employee_types = [item["code"] for item in client.get("/requests/types", headers=EMPLOYEE).json()["items"]]
    assert employee_types == ["news"]
    assert _exchange(client, headers=EMPLOYEE).status_code == 403
    assert _exchange(client, headers=STUDENT).status_code == 403


def test_exchange_reserves_points_and_titles_itself(client, proactive, sender):
    proactive.balances[12] = 90
    response = _exchange(client, quantity=2)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["title"] == "Пауэрбанк × 2"
    assert body["type_title"] == "Обмен баллов на приз"
    assert body["fields"] == [
        {"code": "prize_id", "title": "Приз", "kind": "prize", "value": "Пауэрбанк"},
        {"code": "quantity", "title": "Количество", "kind": "number", "value": "2"},
        {"code": "points", "title": "Стоимость, баллов", "kind": "number", "value": "60"},
    ]
    assert proactive.reservations[body["id"]]["state"] == "held"
    assert proactive.available(12) == 30
    assert "создана" in sender.messages[-1]["text"]


def test_not_enough_points_refuses_the_request(client, proactive):
    proactive.balances[12] = 10
    response = _exchange(client)
    assert response.status_code == 409
    assert response.json()["detail"] == "Недостаточно баллов: нужно 30, доступно 10"
    assert client.get("/requests", headers=ACTIVE_STUDENT).json()["items"] == []


def test_points_service_down_refuses_the_request(client, proactive):
    proactive.down = True
    response = _exchange(client)
    assert response.status_code == 503
    assert client.get("/requests", headers=ACTIVE_STUDENT).json()["items"] == []


def test_invalid_quantity(client, proactive):
    proactive.balances[12] = 100
    assert _exchange(client, quantity=0).status_code == 422
    assert _exchange(client, quantity=11).status_code == 422
    response = client.post(
        "/requests", data={"type": "prize_exchange", "quantity": "1"}, headers=ACTIVE_STUDENT
    )
    assert response.status_code == 422


def test_issuer_sees_and_decides_only_exchanges(client, proactive, sender):
    proactive.balances[12] = 90
    exchange = _exchange(client).json()
    news = client.post(
        "/requests", data={"type": "news", "title": "Новость", "text": "Текст"}, headers=EMPLOYEE
    ).json()

    meta = client.get("/requests/meta", headers=ISSUER).json()
    assert meta["can_manage"] is True
    assert meta["manage_types"] == ["prize_exchange"]
    listing = client.get("/requests?scope=all", headers=ISSUER).json()
    assert [item["id"] for item in listing["items"]] == [exchange["id"]]
    assert client.get(f"/requests/{news['id']}", headers=ISSUER).status_code == 404
    assert _status(client, news["id"], "in_progress").status_code == 404

    detail = client.get(f"/requests/{exchange['id']}", headers=ISSUER).json()
    assert detail["can_manage"] is True
    done = _status(client, exchange["id"], "done")
    assert done.status_code == 200, done.text
    assert proactive.reservations[exchange["id"]]["state"] == "committed"
    assert "Баллы списаны — приз можно забрать." in sender.messages[-1]["text"]

    # Дирекция по-прежнему видит всё.
    assert client.get("/requests/meta", headers=DEPUTY).json()["manage_types"] is None


def test_cancel_and_reopen_follow_the_points(client, proactive, sender):
    proactive.balances[12] = 30
    exchange = _exchange(client).json()
    cancelled = _status(client, exchange["id"], "cancelled", comment="Нет в наличии")
    assert cancelled.status_code == 200
    assert proactive.reservations[exchange["id"]]["state"] == "released"
    assert "Зарезервированные баллы вернулись" in sender.messages[-1]["text"]
    # Пока заявка была отменена, баллы ушли на другую — вернуть её в работу нельзя.
    other = _exchange(client).json()
    reopen = _status(client, exchange["id"], "in_progress")
    assert reopen.status_code == 409
    assert client.get(f"/requests/{exchange['id']}", headers=ACTIVE_STUDENT).json()["status"] == "cancelled"
    assert proactive.reservations[other["id"]]["state"] == "held"


def test_withdraw_releases_points(client, proactive):
    proactive.balances[12] = 30
    exchange = _exchange(client).json()
    response = client.post(f"/requests/{exchange['id']}/withdraw", headers=ACTIVE_STUDENT)
    assert response.status_code == 200
    assert proactive.reservations[exchange["id"]]["state"] == "released"
    assert proactive.available(12) == 30
