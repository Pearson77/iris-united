"""Список участников: правка фактического состава после служебной записки.

Сам список приходит из служебной записки (см. `test_documents.py`), а здесь —
ручной разбор и правка. Здесь живёт единственная цифра, ради которой всё
затевалось, — «уникальные студенты института». Её ломают тихо: повтором
строки, приписанным однофамильцем или потерянным человеком, и в интерфейсе всё
это выглядит правдоподобно.
"""

from __future__ import annotations

from tests.conftest import HEAD, OFFICE
from tests.test_documents import add_memo
from tests.test_events_api import make_event


def seed_students(users):
    users.add_student(1001, "Иванов Иван Иванович", "ИКБО-01-24", group_id=100)
    users.add_student(1002, "Петрова Анна Сергеевна", "ИКБО-04-24", group_id=101)
    users.add_student(1003, "Сидоров Сидор Сидорович", "ИКБО-01-24", group_id=100)


# Строки так, как их видно в записке: №, ФИО, Группа.
DEFAULT_ROWS = [
    [1, "Иванов Иван Иванович", "ИКБО-01-24"],
    [2, "Петрова Анна Сергеевна", "ИКБО-04-24"],
    [3, "Сидоров Сидор Сидорович", "ИКБО-01-24"],
]


def make_list(rows) -> list[tuple[str, str]]:
    """Строки записки «№ | ФИО | Группа» (или «ФИО | Группа») -> (ФИО, группа)."""
    return [tuple(row[-2:]) for row in rows]


def upload_list(client, event_id, rows, *, headers=HEAD):
    """Список участников через служебную записку, подтверждённый как есть."""
    from src.main import app

    return add_memo(client, app.state.ai_client, event_id, rows, headers=headers)


def event_with(client, ai, users, rows=DEFAULT_ROWS, headers=HEAD) -> int:
    seed_students(users)
    event_id = make_event(client).json()["id"]
    add_memo(client, ai, event_id, make_list(rows), headers=headers)
    return event_id


class TestManualResolution:
    def test_a_person_can_be_picked_for_an_unmatched_row(self, client, users, ai):
        event_id = event_with(client, ai, users, [("Иванв Иван Иванович", "ИКБО-99-99")])
        listing = client.get(f"/events/{event_id}/participants", headers=HEAD).json()
        assert listing["resolved"] == 0
        participant_id = listing["unresolved"][0]["id"]

        payload = client.put(
            f"/events/{event_id}/participants/{participant_id}",
            json={
                "profile_id": 1001,
                "full_name": "Иванов Иван Иванович",
                "study_group_id": 100,
                "study_group_title": "ИКБО-01-24",
            },
            headers=HEAD,
        ).json()
        # `manual` — чтобы в отчётах было видно, что связь поставлена руками.
        assert payload["match_status"] == "manual"
        assert payload["profile_id"] == 1001

        listing = client.get(f"/events/{event_id}/participants", headers=HEAD).json()
        assert listing["resolved"] == 1

    def test_the_same_student_cannot_be_picked_twice(self, client, users, ai):
        event_id = event_with(
            client,
            ai,
            users,
            [("Иванов Иван Иванович", "ИКБО-01-24"), ("Иванв Иван Иванович", "ИКБО-99-99")],
        )
        listing = client.get(f"/events/{event_id}/participants", headers=HEAD).json()
        participant_id = listing["unresolved"][0]["id"]
        response = client.put(
            f"/events/{event_id}/participants/{participant_id}",
            json={"profile_id": 1001},
            headers=HEAD,
        )
        assert response.status_code == 409

    def test_a_row_can_be_left_unresolved_on_purpose(self, client, users, ai):
        event_id = event_with(client, ai, users, DEFAULT_ROWS[:1])
        listing = client.get(f"/events/{event_id}/participants", headers=HEAD).json()
        participant_id = listing["items"][0]["id"]
        payload = client.put(
            f"/events/{event_id}/participants/{participant_id}",
            json={"profile_id": None},
            headers=HEAD,
        ).json()
        assert payload["match_status"] == "not_found"
        assert payload["profile_id"] is None


class TestManualAdd:
    def test_someone_who_came_beyond_the_list_can_be_added(self, client, users, ai):
        event_id = event_with(client, ai, users, DEFAULT_ROWS[:1])
        payload = client.post(
            f"/events/{event_id}/participants",
            json={"full_name": "Петрова Анна Сергеевна", "group_title": "ИКБО-04-24"},
            headers=HEAD,
        ).json()
        assert payload["profile_id"] == 1002
        assert payload["source"] == "manual"

    def test_adding_a_duplicate_is_refused(self, client, users, ai):
        event_id = event_with(client, ai, users, DEFAULT_ROWS[:1])
        response = client.post(
            f"/events/{event_id}/participants",
            json={"full_name": "Иванов Иван Иванович", "group_title": "ИКБО-01-24"},
            headers=HEAD,
        )
        assert response.status_code == 409


class TestAccess:
    def test_a_reader_cannot_add(self, client, users, ai):
        event_id = event_with(client, ai, users)
        response = client.post(
            f"/events/{event_id}/participants",
            json={"full_name": "Кто-то", "group_title": ""},
            headers=OFFICE,
        )
        assert response.status_code == 403

    def test_a_reader_can_see_the_list(self, client, users, ai):
        event_id = event_with(client, ai, users)
        assert (
            client.get(f"/events/{event_id}/participants", headers=OFFICE).status_code
            == 200
        )


class TestBulkRemoval:
    def _seeded(self, client, users, ai):
        rows = DEFAULT_ROWS + [("Неизвестный Никто", "ИКБО-99-24")]
        event_id = event_with(client, ai, users, rows)
        return event_id, client.get(f"/events/{event_id}", headers=HEAD).json()["participants"]

    def test_selected_rows_go_including_unmatched(self, client, users, ai):
        event_id, participants = self._seeded(client, users, ai)
        unmatched = next(p for p in participants if p["profile_id"] is None)
        matched = next(p for p in participants if p["profile_id"] is not None)
        payload = client.post(
            f"/events/{event_id}/participants/delete",
            json={"ids": [unmatched["id"], matched["id"]]},
            headers=HEAD,
        ).json()
        left = {p["id"] for p in payload["participants"]}
        assert unmatched["id"] not in left and matched["id"] not in left
        assert payload["participants_total"] == 2
        assert payload["participants_unresolved"] == 0
        # Ответ заменяет карточку на экране — права в нём обязаны быть.
        assert payload["can_manage"] is True

    def test_a_reader_cannot_remove(self, client, users, ai):
        event_id, participants = self._seeded(client, users, ai)
        response = client.post(
            f"/events/{event_id}/participants/delete",
            json={"ids": [participants[0]["id"]]},
            headers=OFFICE,
        )
        assert response.status_code == 403

    def test_foreign_ids_are_not_found(self, client, users, ai):
        event_id, _ = self._seeded(client, users, ai)
        response = client.post(
            f"/events/{event_id}/participants/delete", json={"ids": [999999]}, headers=HEAD
        )
        assert response.status_code == 404
