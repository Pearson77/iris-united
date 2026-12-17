from __future__ import annotations

from tests.conftest import DEPUTY, STUDENT, STUDENT_2, TEACHER

PDF = b"%PDF-1.4 test"


def _category(client) -> dict:
    return next(item for item in client.get("/meta", headers=STUDENT).json()["categories"] if item["code"] == "community")


def _submit(client, headers=STUDENT, category_id=None, files=(("gramota.pdf", PDF, "application/pdf"),)):
    data = {"title": "Волонтёр на форуме", "description": "Два дня", "activity_date": "2026-10-05"}
    data["category_id"] = str(category_id or _category(client)["id"])
    data["level_code"] = "university"
    data["involvement_code"] = "volunteer"
    return client.post(
        "/achievements",
        data=data,
        files=[("files", item) for item in files] or None,
        headers=headers,
    )


def test_submit_needs_active_semester(client):
    assert _submit(client).status_code == 409


def test_submit_and_approve_with_category_points(client, semester, files, sender):
    category = _category(client)
    created = _submit(client, category_id=category["id"])
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "pending"
    assert body["full_name"] == "Иванов Пётр Сергеевич"
    assert body["study_group_title"] == "БИСО-01-24"
    assert body["suggested_points"] is None
    assert body["can_withdraw"] is True
    assert {item["category"] for item in files.files.values()} == {"proactive"}
    assert {item["folder"] for item in files.files.values()} == {f"achievement-{body['id']}"}

    queue = client.get("/achievements?status=pending", headers=DEPUTY).json()
    assert [item["id"] for item in queue["items"]] == [body["id"]]

    review = client.post(
        f"/achievements/{body['id']}/review", json={"decision": "approve"}, headers=DEPUTY
    )
    assert review.status_code == 200, review.text
    assert review.json()["status"] == "approved"
    assert review.json()["awarded_points"] == 3.38
    assert client.get("/me", headers=STUDENT).json()["balance"]["earned"] == 3.38
    assert sender.messages[-1]["profile_id"] == 11
    assert "засчитано: +3.38 балла" in sender.messages[-1]["text"]
    assert f"https://portal.test/proactive/achievements/{body['id']}" in sender.messages[-1]["text"]


def test_calculated_points_can_be_overridden_and_re_review(client, semester):
    body = _submit(client).json()
    no_points = client.post(
        f"/achievements/{body['id']}/review", json={"decision": "approve"}, headers=DEPUTY
    )
    assert no_points.status_code == 200
    override = client.post(
        f"/achievements/{body['id']}/review",
        json={"decision": "approve", "points": 40},
        headers=DEPUTY,
    )
    assert override.status_code == 200
    assert client.get("/me", headers=STUDENT).json()["balance"]["earned"] == 40
    reject = client.post(
        f"/achievements/{body['id']}/review",
        json={"decision": "reject", "comment": "Нет подписи"},
        headers=DEPUTY,
    )
    assert reject.json()["status"] == "rejected"
    assert client.get("/me", headers=STUDENT).json()["balance"]["earned"] == 0


def test_reject_needs_a_reason(client, semester):
    body = _submit(client).json()
    response = client.post(
        f"/achievements/{body['id']}/review", json={"decision": "reject"}, headers=DEPUTY
    )
    assert response.status_code == 422


def test_students_see_only_their_own(client, semester):
    body = _submit(client).json()
    assert client.get(f"/achievements/{body['id']}", headers=STUDENT_2).status_code == 404
    assert client.get("/achievements", headers=STUDENT_2).json()["items"] == []
    assert client.get(f"/achievements/{body['id']}", headers=DEPUTY).status_code == 200
    review = client.post(
        f"/achievements/{body['id']}/review", json={"decision": "approve"}, headers=TEACHER
    )
    assert review.status_code == 403


def test_attachment_is_required_and_typed(client, semester):
    assert _submit(client, files=()).status_code == 422
    bad = _submit(client, files=(("virus.exe", b"MZ", "application/x-msdownload"),))
    assert bad.status_code == 422


def test_withdraw_only_pending(client, semester):
    body = _submit(client).json()
    assert client.post(f"/achievements/{body['id']}/withdraw", headers=STUDENT).json()["status"] == "withdrawn"
    again = client.post(
        f"/achievements/{body['id']}/review", json={"decision": "approve"}, headers=DEPUTY
    )
    assert again.status_code == 409


def test_attachment_streams_to_owner(client, semester):
    body = _submit(client).json()
    url = body["attachments"][0]["url"].removeprefix("/api/proactive")
    response = client.get(url, headers=STUDENT)
    assert response.status_code == 200
    assert response.content == PDF
    assert client.get(url, headers=STUDENT_2).status_code == 404


def test_files_are_cleaned_when_storage_fails(client, semester, files):
    files.fail_after = 1
    response = _submit(
        client,
        files=(("a.pdf", PDF, "application/pdf"), ("b.pdf", PDF, "application/pdf")),
    )
    assert response.status_code == 502
    assert files.deleted == [1]
    assert client.get("/achievements", headers=STUDENT).json()["items"] == []


def test_queue_counts_by_status(client, semester):
    first = _submit(client).json()
    _submit(client, headers=STUDENT_2)
    client.post(
        f"/achievements/{first['id']}/review", json={"decision": "approve"}, headers=DEPUTY
    )
    listing = client.get("/achievements?status=pending", headers=DEPUTY).json()
    assert listing["status_counts"] == {"pending": 1, "approved": 1}
    assert listing["total"] == 1
    mine = client.get("/achievements", headers=STUDENT).json()
    assert mine["status_counts"] == {"approved": 1}
