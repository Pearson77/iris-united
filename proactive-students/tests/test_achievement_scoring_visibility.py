import pytest

from tests.conftest import DEPUTY, STUDENT
from tests.test_achievement_subtypes import submit

HIDDEN = ("base_points", "level_coefficient", "involvement_coefficient", "calculated_points", "suggested_points")


def test_student_meta_contains_only_criterion_names(client):
    meta = client.get("/meta", headers=STUDENT).json()
    for category in meta["categories"]:
        assert category["default_points"] is None
        assert all(subtype["points"] is None for subtype in category["subtypes"])
    assert all(item["coefficient"] is None for item in meta["achievement_levels"] + meta["involvements"])
    staff = client.get("/meta", headers=DEPUTY).json()
    assert next(c for c in staff["categories"] if c["code"] == "community")["default_points"] == 2
    assert staff["achievement_levels"][0]["coefficient"] == 1.5
    assert client.get("/categories", headers=STUDENT).status_code == 403


@pytest.mark.parametrize("category,subtype,criteria", [
    ("project_work", "employment", {}),
    ("community", "", {"level_code": "university", "involvement_code": "volunteer"}),
    ("other", "", {}),
])
def test_student_sees_only_final_award_and_reviewer_can_override_every_mode(client, semester, category, subtype, criteria):
    created = submit(client, category, subtype, points="999999", **criteria)
    assert created.status_code == 201, created.text
    achievement = created.json()
    url = f"/achievements/{achievement['id']}"
    for body in [achievement, client.get(url, headers=STUDENT).json(),
                 client.get("/achievements?scope=all", headers=STUDENT).json()["items"][0]]:
        assert all(body.get(key) is None for key in HIDDEN)
        assert body["awarded_points"] is None
    assert client.get("/me", headers=STUDENT).json()["balance"]["earned"] == 0
    assert client.get("/me", headers=STUDENT).json()["transactions"] == []
    # Reviewers may use their own amount even for fixed and weighted criteria.
    approved = client.post(url + "/review", headers=DEPUTY, json={"decision": "approve", "points": 2500.75})
    assert approved.status_code == 200, approved.text
    assert approved.json()["awarded_points"] == 2500.75
    for body in [client.get(url, headers=STUDENT).json(),
                 client.get("/achievements", headers=STUDENT).json()["items"][0]]:
        assert body["awarded_points"] == 2500.75
        assert all(body.get(key) is None for key in HIDDEN)
    assert client.get("/me", headers=STUDENT).json()["balance"]["earned"] == 2500.75
    zero = client.post(url + "/review", headers=DEPUTY, json={"decision": "approve", "points": 0})
    assert zero.status_code == 200, zero.text
    assert client.get(url, headers=STUDENT).json()["awarded_points"] == 0
    assert client.get("/me", headers=STUDENT).json()["balance"]["earned"] == 0
    rejected = client.post(url + "/review", headers=DEPUTY, json={"decision": "reject", "comment": "Решение пересмотрено"})
    assert rejected.status_code == 200
    assert client.get(url, headers=STUDENT).json()["awarded_points"] is None
