from __future__ import annotations

from tests.conftest import ADMIN, DEPUTY, EMPLOYEE, OUTSIDER, STUDENT

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64


def _submit(client, headers, title="День открытых дверей", text="Прошёл день", photos=()):
    files = [("files", (name, content, ctype)) for name, content, ctype in photos]
    return client.post(
        "/requests",
        data={"type": "news", "title": title, "text": text},
        files=files or None,
        headers=headers,
    )


# --------------------------------------------------------------------------
# Доступ к разделу и виды заявок
# --------------------------------------------------------------------------


def test_section_needs_a_request_permission(client):
    assert client.get("/requests", headers=OUTSIDER).status_code == 403
    assert client.get("/requests").status_code == 401


def test_types_describe_the_news_form(client):
    response = client.get("/requests/types", headers=STUDENT)
    assert response.status_code == 200
    payload = response.json()
    news = payload["items"][0]
    assert news["code"] == "news"
    assert news["title"] == "Публикация новости"
    assert [field["code"] for field in news["fields"]] == ["text"]
    assert "image/jpeg" in news["attachments"]["content_types"]
    assert payload["max_attachments"] == 10


def test_meta_tells_who_can_manage(client):
    assert client.get("/requests/meta", headers=EMPLOYEE).json()["can_manage"] is False
    assert client.get("/requests/meta", headers=DEPUTY).json()["can_manage"] is True
    assert client.get("/requests/meta", headers=ADMIN).json()["can_manage"] is True


# --------------------------------------------------------------------------
# Подача
# --------------------------------------------------------------------------


def test_submit_news_with_photos(client, files, sender):
    response = _submit(
        client,
        EMPLOYEE,
        photos=[("a.jpg", JPEG, "image/jpeg"), ("b.png", b"\x89PNG" + b"1" * 10, "image/png")],
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "pending"
    assert body["status_title"] == "В ожидании"
    assert body["author_name"] == "Зуев Иван Петрович"
    assert body["author_kind"] == "employee"
    assert body["fields"] == [
        {"code": "text", "title": "Текст новости", "kind": "textarea", "value": "Прошёл день"}
    ]
    assert len(body["attachments"]) == 2
    assert {item["folder"] for item in files.files.values()} == {str(body["id"])}
    assert {item["category"] for item in files.files.values()} == {"request"}
    assert body["history"][0]["to_status"] == "pending"
    assert body["can_withdraw"] is True

    assert len(sender.messages) == 1
    message = sender.messages[0]
    assert message["profile_id"] == 10
    assert f"Заявка № {body['id']}" in message["text"]
    assert "создана" in message["text"]
    assert f"https://portal.test/requests/{body['id']}" in message["text"]


def test_student_is_marked_as_student(client):
    body = _submit(client, STUDENT).json()
    assert body["author_kind"] == "student"
    assert body["author_kind_title"] == "Студент"


def test_title_and_text_are_required(client, sender):
    assert _submit(client, EMPLOYEE, title="  ").status_code == 422
    response = _submit(client, EMPLOYEE, text="")
    assert response.status_code == 422
    assert "Текст новости" in response.json()["detail"]
    assert sender.messages == []


def test_unknown_type_is_rejected(client):
    response = client.post(
        "/requests", data={"type": "vacation", "title": "x"}, headers=EMPLOYEE
    )
    assert response.status_code == 422


def test_only_images_are_accepted(client, files):
    response = _submit(client, EMPLOYEE, photos=[("doc.pdf", b"%PDF", "application/pdf")])
    assert response.status_code == 422
    assert files.files == {}


def test_storage_failure_leaves_no_request_and_no_orphans(client, files, sender):
    files.fail_after = 1
    response = _submit(
        client,
        EMPLOYEE,
        photos=[("a.jpg", JPEG, "image/jpeg"), ("b.jpg", JPEG, "image/jpeg")],
    )
    assert response.status_code == 502
    assert files.deleted == [1]
    assert client.get("/requests", headers=EMPLOYEE).json()["total"] == 0
    assert sender.messages == []


def test_notification_failure_does_not_fail_the_request(client, sender):
    sender.delivered = False
    assert _submit(client, EMPLOYEE).status_code == 201


# --------------------------------------------------------------------------
# Видимость и фильтры
# --------------------------------------------------------------------------


def test_author_sees_only_own_requests(client):
    mine = _submit(client, EMPLOYEE).json()
    other = _submit(client, STUDENT).json()

    listing = client.get("/requests", headers=EMPLOYEE).json()
    assert [item["id"] for item in listing["items"]] == [mine["id"]]
    # Попросить «всё» без права нельзя: список молча остаётся своим.
    listing = client.get("/requests?scope=all", headers=EMPLOYEE).json()
    assert listing["scope"] == "mine"
    assert [item["id"] for item in listing["items"]] == [mine["id"]]
    # Чужая заявка для автора не существует.
    assert client.get(f"/requests/{other['id']}", headers=EMPLOYEE).status_code == 404


def test_manager_sees_everything_with_filters(client):
    first = _submit(client, EMPLOYEE, title="Олимпиада").json()
    second = _submit(client, STUDENT, title="Хакатон").json()

    listing = client.get("/requests", headers=DEPUTY).json()
    assert listing["scope"] == "all"
    assert listing["total"] == 2
    assert listing["status_counts"] == {"pending": 2}

    students = client.get("/requests?author_kind=student", headers=DEPUTY).json()
    assert [item["id"] for item in students["items"]] == [second["id"]]

    # SQLite сравнивает кириллицу с учётом регистра; в PostgreSQL ILIKE её не различает.
    found = client.get("/requests?search=Олимп", headers=DEPUTY).json()
    assert [item["id"] for item in found["items"]] == [first["id"]]
    by_number = client.get(f"/requests?search=№{second['id']}", headers=DEPUTY).json()
    assert second["id"] in [item["id"] for item in by_number["items"]]

    mine = client.get("/requests?scope=mine", headers=DEPUTY).json()
    assert mine["total"] == 0

    client.post(f"/requests/{first['id']}/status", json={"status": "in_progress"}, headers=DEPUTY)
    pending = client.get("/requests?status=pending", headers=DEPUTY).json()
    assert [item["id"] for item in pending["items"]] == [second["id"]]
    assert client.get("/requests?status=bogus", headers=DEPUTY).status_code == 422


# --------------------------------------------------------------------------
# Статусы и уведомления
# --------------------------------------------------------------------------


def test_only_manager_changes_status(client):
    created = _submit(client, EMPLOYEE).json()
    response = client.post(
        f"/requests/{created['id']}/status", json={"status": "done"}, headers=EMPLOYEE
    )
    assert response.status_code == 403


def test_full_cycle_notifies_the_author(client, sender):
    created = _submit(client, EMPLOYEE).json()
    sender.messages.clear()
    request_id = created["id"]

    taken = client.post(
        f"/requests/{request_id}/status", json={"status": "in_progress"}, headers=DEPUTY
    )
    assert taken.status_code == 200
    assert taken.json()["assignee_name"] == "Смирнова Анна Олеговна"
    assert "взята в работу" in sender.messages[-1]["text"]

    done = client.post(
        f"/requests/{request_id}/status",
        json={
            "status": "done",
            "result_url": "https://www.mirea.ru/news/den-otkrytykh-dverey/",
            "comment": "Опубликовали",
        },
        headers=DEPUTY,
    ).json()
    assert done["status"] == "done"
    assert done["result_url"] == "https://www.mirea.ru/news/den-otkrytykh-dverey/"
    assert done["resolution_comment"] == "Опубликовали"
    assert done["resolved_at"] is not None
    text = sender.messages[-1]["text"]
    assert "выполнена" in text
    assert "Ссылка на опубликованную новость: https://www.mirea.ru/news/" in text
    assert "Комментарий: Опубликовали" in text
    assert all(message["profile_id"] == 10 for message in sender.messages)

    history = [(item["from_status"], item["to_status"]) for item in done["history"]]
    assert history == [("", "pending"), ("pending", "in_progress"), ("in_progress", "done")]
    # Автор видит итог в своей карточке.
    mine = client.get(f"/requests/{request_id}", headers=EMPLOYEE).json()
    assert mine["result_url"].startswith("https://www.mirea.ru/")
    assert mine["can_manage"] is False


def test_cancel_with_reason_and_reopen(client, sender):
    created = _submit(client, EMPLOYEE).json()
    cancelled = client.post(
        f"/requests/{created['id']}/status",
        json={"status": "cancelled", "comment": "Нет фотографий"},
        headers=ADMIN,
    ).json()
    assert cancelled["status"] == "cancelled"
    assert "отменена" in sender.messages[-1]["text"]
    assert "Нет фотографий" in sender.messages[-1]["text"]

    reopened = client.post(
        f"/requests/{created['id']}/status", json={"status": "pending"}, headers=ADMIN
    ).json()
    assert reopened["resolved_at"] is None
    assert reopened["resolution_comment"] == ""
    assert "снова в ожидании" in sender.messages[-1]["text"]


def test_bad_status_and_url_are_rejected(client):
    created = _submit(client, EMPLOYEE).json()
    url = f"/requests/{created['id']}/status"
    assert client.post(url, json={"status": "archived"}, headers=DEPUTY).status_code == 422
    assert (
        client.post(
            url, json={"status": "done", "result_url": "javascript:alert(1)"}, headers=DEPUTY
        ).status_code
        == 422
    )
    assert client.post(url, json={"status": "pending"}, headers=DEPUTY).status_code == 409


# --------------------------------------------------------------------------
# Отзыв автором
# --------------------------------------------------------------------------


def test_author_withdraws_pending_request_silently(client, sender):
    created = _submit(client, EMPLOYEE).json()
    sender.messages.clear()
    response = client.post(f"/requests/{created['id']}/withdraw", headers=EMPLOYEE)
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert response.json()["can_withdraw"] is False
    assert sender.messages == []


def test_withdraw_is_closed_once_taken_and_for_others(client):
    created = _submit(client, EMPLOYEE).json()
    assert client.post(f"/requests/{created['id']}/withdraw", headers=DEPUTY).status_code == 403
    client.post(
        f"/requests/{created['id']}/status", json={"status": "in_progress"}, headers=DEPUTY
    )
    assert client.post(f"/requests/{created['id']}/withdraw", headers=EMPLOYEE).status_code == 409


# --------------------------------------------------------------------------
# Вложения
# --------------------------------------------------------------------------


def test_photo_is_served_inline_to_author_and_manager(client):
    created = _submit(client, EMPLOYEE, photos=[("фото.jpg", JPEG, "image/jpeg")]).json()
    url = created["attachments"][0]["url"]
    assert url.startswith("/api/requests/requests/")
    path = url.removeprefix("/api/requests")

    for headers in (EMPLOYEE, DEPUTY):
        response = client.get(path, headers=headers)
        assert response.status_code == 200
        assert response.content == JPEG
        assert response.headers["content-type"] == "image/jpeg"
        assert response.headers["content-disposition"].startswith("inline")

    assert client.get(path, headers=STUDENT).status_code == 404
    download = client.get(path + "?download=true", headers=EMPLOYEE)
    assert download.headers["content-disposition"].startswith("attachment")
