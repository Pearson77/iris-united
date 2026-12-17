"""Каталог и денежная сторона заявок на обмен баллов."""

from __future__ import annotations

from tests.conftest import DEPUTY, STUDENT, STUDENT_2

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 32


def _prize(client, title="Пауэрбанк", price=30, stock=None) -> dict:
    response = client.post(
        "/prizes", json={"title": title, "price": price, "stock": stock}, headers=DEPUTY
    )
    assert response.status_code == 201, response.text
    return response.json()


def _give(client, profile_id: int, points: int):
    response = client.post(
        "/transactions",
        json={"profile_id": profile_id, "points": points, "title": "Помощь на дне открытых дверей"},
        headers=DEPUTY,
    )
    assert response.status_code == 201, response.text


def _reserve(client, request_id: int, prize_id: int, state="held", quantity=1, profile_id=11):
    return client.put(
        f"/internal/reservations/{request_id}",
        json={"profile_id": profile_id, "prize_id": prize_id, "quantity": quantity, "state": state},
    )


def _balance(client, headers=STUDENT) -> dict:
    return client.get("/me", headers=headers).json()["balance"]


def test_catalog_shows_prices_and_my_balance(client, semester):
    _prize(client)
    hidden = _prize(client, title="Старый блокнот", price=5)
    client.patch(f"/prizes/{hidden['id']}", json={"is_active": False}, headers=DEPUTY)
    _give(client, 11, 40)
    catalog = client.get("/prizes", headers=STUDENT).json()
    assert [item["title"] for item in catalog["items"]] == ["Пауэрбанк"]
    assert catalog["available"] == 40
    assert catalog["exchange_open"] is True
    everything = client.get("/prizes?include_inactive=true", headers=DEPUTY).json()
    assert len(everything["items"]) == 2


def test_reservation_lifecycle(client, semester):
    prize = _prize(client, price=30, stock=2)
    _give(client, 11, 90)

    held = _reserve(client, 501, prize["id"])
    assert held.status_code == 200, held.text
    assert held.json()["state"] == "held"
    assert held.json()["available"] == 60
    assert _balance(client) == {"earned": 90, "held": 30, "spent": 0, "available": 60}
    # Повтор того же вызова ничего не меняет.
    assert _reserve(client, 501, prize["id"]).json()["available"] == 60

    committed = _reserve(client, 501, prize["id"], state="committed")
    assert committed.json()["state"] == "committed"
    # Траты рейтинг не уменьшают.
    assert _balance(client) == {"earned": 90, "held": 0, "spent": 30, "available": 60}
    rating = client.get("/rating", headers=STUDENT_2).json()
    assert rating["items"][0]["earned"] == 90

    released = _reserve(client, 501, prize["id"], state="released")
    assert released.json()["available"] == 90
    stock = client.get("/prizes", headers=STUDENT).json()["items"][0]["stock"]
    assert stock == 2


def test_not_enough_points(client, semester):
    prize = _prize(client, price=30)
    _give(client, 11, 20)
    response = _reserve(client, 502, prize["id"])
    assert response.status_code == 409
    assert response.json()["detail"] == "Недостаточно баллов: нужно 30, доступно 20"


def test_two_requests_cannot_spend_the_same_points(client, semester):
    prize = _prize(client, price=30)
    _give(client, 11, 50)
    assert _reserve(client, 503, prize["id"]).status_code == 200
    second = _reserve(client, 504, prize["id"])
    assert second.status_code == 409
    assert "доступно 20" in second.json()["detail"]


def test_stock_runs_out(client, semester):
    prize = _prize(client, price=1, stock=1)
    _give(client, 11, 10)
    _give(client, 12, 10)
    assert _reserve(client, 505, prize["id"]).status_code == 200
    second = _reserve(client, 506, prize["id"], profile_id=12)
    assert second.status_code == 409
    assert "закончился" in second.json()["detail"]
    catalog = client.get("/prizes", headers=STUDENT).json()["items"][0]
    assert catalog["in_stock"] is False


def test_reopened_request_needs_points_again(client, semester):
    prize = _prize(client, price=30)
    _give(client, 11, 30)
    _reserve(client, 507, prize["id"])
    _reserve(client, 507, prize["id"], state="released")
    _give(client, 11, -10)
    reopened = _reserve(client, 507, prize["id"], state="held")
    assert reopened.status_code == 409


def test_quantity_multiplies_price(client, semester):
    prize = _prize(client, title="Ручка", price=5)
    _give(client, 11, 20)
    response = _reserve(client, 508, prize["id"], quantity=3)
    assert response.json()["points"] == 15
    assert response.json()["prize_title"] == "Ручка"


def test_no_exchange_without_semester(client):
    prize = _prize(client)
    response = _reserve(client, 509, prize["id"])
    assert response.status_code == 409
    assert "нет идущего семестра" in response.json()["detail"]


def test_prize_with_reservations_is_hidden_not_deleted(client, semester, files):
    prize = _prize(client, price=5)
    _give(client, 11, 5)
    _reserve(client, 510, prize["id"])
    assert client.delete(f"/prizes/{prize['id']}", headers=DEPUTY).status_code == 409
    unused = _prize(client, title="Флешка", price=10)
    assert client.delete(f"/prizes/{unused['id']}", headers=DEPUTY).status_code == 204


def test_prize_image_upload_and_stream(client, semester, files):
    prize = _prize(client)
    response = client.post(
        f"/prizes/{prize['id']}/image",
        files={"file": ("p.jpg", JPEG, "image/jpeg")},
        headers=DEPUTY,
    )
    assert response.status_code == 200
    url = response.json()["image_url"].removeprefix("/api/proactive")
    image = client.get(url, headers=STUDENT)
    assert image.status_code == 200 and image.content == JPEG
    # Новое фото заменяет старое, а старое уходит из хранилища.
    client.post(
        f"/prizes/{prize['id']}/image", files={"file": ("q.png", b"\x89PNG", "image/png")}, headers=DEPUTY
    )
    assert files.deleted == [1]
