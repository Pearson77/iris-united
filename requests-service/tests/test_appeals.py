from tests.conftest import STUDENT, EMPLOYEE, DEPUTY
from tests.fakes import FakeUsersClient


def test_targeted_appeals(client, monkeypatch):
    async def profile(self, profile_id):
        return {"is_active": True, "study_department_id": 7,
                "managed_subdivision_ids": [8 if profile_id == 21 else 7]}

    monkeypatch.setattr(FakeUsersClient, "get_authorization_context", profile)
    form = dict(type="appeal", title="Тема", text="Вопрос", department_id="8")
    assert client.post("/requests", data=dict(form, recipient="other"), headers=STUDENT).status_code == 422
    assert client.post("/requests", data=dict(form, recipient="office"), headers=EMPLOYEE).status_code == 403
    ids = {}
    for recipient in ("department", "office", "directorate"):
        response = client.post("/requests", data=dict(form, recipient=recipient), headers=STUDENT)
        assert response.status_code == 201, response.text
        ids[recipient] = response.json()["id"]
    for role, recipient in [
        ("department_head", "department"), ("deputy_department_head", "department"),
        ("academic_office", "office"), ("academic_office_head", "office"),
        ("director", "directorate"), ("deputy_director", "directorate"),
    ]:
        headers = {**(DEPUTY if recipient == "directorate" else EMPLOYEE), "X-User-Roles": role}
        page = client.get("/requests?scope=all", headers=headers).json()
        assert [row["id"] for row in page["items"]] == [ids[recipient]]
        assert sum(page["status_counts"].values()) == 1
        for target, number in ids.items():
            url = f"/requests/{number}"
            if recipient != target:
                assert client.get(url, headers=headers).status_code == 404
                assert client.post(url + "/status", headers=headers, json={"status": "done", "comment": "no"}).status_code == 404
            else:
                assert client.get(url, headers=headers).json()["can_manage"]
    other = {**EMPLOYEE, "X-User-Id": "21"}
    assert client.get("/requests?scope=all", headers=other).json()["total"] == 0
    url = f"/requests/{ids['department']}"
    assert client.get(url, headers=other).status_code == 404
    assert client.post(url + "/status", headers=EMPLOYEE, json={"status": "done"}).status_code == 422
    answer = {"status": "done", "comment": "Приходите в понедельник"}
    assert client.post(url + "/status", headers=EMPLOYEE, json=answer).status_code == 200
    assert client.get(url, headers=STUDENT).json()["resolution_comment"] == answer["comment"]
