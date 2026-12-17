"""Мероприятия: область видимости, жизненный цикл и приёмка.

Проверяется то, что молча ломается: чужая кафедра, подгонка плана под факт и
статус, который кто-то выставил руками вместо того, чтобы собрать документы.
"""

from __future__ import annotations

from tests.conftest import DIRECTOR, HEAD, OFFICE, OTHER_HEAD, OUTSIDER


def make_event(client, headers=HEAD, **overrides):
    body = {
        "title": "Круглый стол «Погружение в науку»",
        "subdivision_id": 1,
        "subdivision_name": "Кафедра цифровых и аддитивных технологий",
        "direction": "educational",
        "level": "university",
        "period_text": "Сентябрь 2026",
        "planned_from": "2026-09-01",
        "planned_to": "2026-09-30",
        "target_headcount": 70,
        "responsible_name": "Крылов Владимир Валерьевич",
    }
    body.update(overrides)
    # A foreign-department access test must identify that department accurately.
    if body['subdivision_id'] == 2 and 'subdivision_name' not in overrides:
        body['subdivision_name'] = 'Кафедра информационных систем'
    return client.post("/events", json=body, headers=headers)


class TestAccess:
    def test_create_options_limit_departments_for_unit_managers(self, client):
        response = client.get("/events/create-options", headers=HEAD)
        assert response.status_code == 200
        assert response.json()["subdivision_ids"] == [1]
        assert {row["value"] for row in response.json()["directions"]} == {
            "educational", "competitive",
        }
        assert len(response.json()["levels"]) == 4

    def test_create_options_allow_all_departments_for_administration(self, client):
        for headers in (DIRECTOR, {"X-User-Id": "1", "X-User-Permissions": "system.admin"}):
            response = client.get("/events/create-options", headers=headers)
            assert response.status_code == 200
            assert response.json()["subdivision_ids"] is None

    def test_read_only_users_cannot_open_creation_or_create(self, client):
        assert client.get("/events/create-options", headers=OFFICE).status_code == 403
        assert make_event(client, OFFICE).status_code == 403

    def test_section_is_closed_without_permissions(self, client):
        assert client.get("/events", headers=OUTSIDER).status_code == 403

    def test_head_sees_only_their_own_department(self, client):
        assert make_event(client, HEAD, subdivision_id=1).status_code == 201
        assert make_event(
            client, OTHER_HEAD, subdivision_id=2, title="Экскурсия в ЦНИИТМАШ"
        ).status_code == 201

        mine = client.get("/events", headers=HEAD).json()
        assert [item["subdivision_id"] for item in mine["items"]] == [1]

        theirs = client.get("/events", headers=OTHER_HEAD).json()
        assert [item["subdivision_id"] for item in theirs["items"]] == [2]

    def test_director_sees_the_whole_institute(self, client):
        make_event(client, HEAD, subdivision_id=1)
        make_event(client, OTHER_HEAD, subdivision_id=2, title="Экскурсия")
        listing = client.get("/events", headers=DIRECTOR).json()
        assert listing["total"] == 2
        assert listing["scope"] == "global"

    def test_a_foreign_event_answers_404_not_403(self, client):
        # Иначе перебором идентификаторов можно узнать, что есть у соседей.
        event_id = make_event(client, HEAD, subdivision_id=1).json()["id"]
        assert client.get(f"/events/{event_id}", headers=OTHER_HEAD).status_code == 404

    def test_head_cannot_create_for_another_department(self, client):
        assert make_event(client, HEAD, subdivision_id=2).status_code == 403

    def test_office_can_look_but_not_touch(self, client):
        event_id = make_event(client, HEAD).json()["id"]
        assert client.get(f"/events/{event_id}", headers=OFFICE).status_code == 200
        response = client.put(
            f"/events/{event_id}", json={"news_url": "https://mirea.ru/news/1"},
            headers=OFFICE,
        )
        assert response.status_code == 403


class TestLifecycle:
    def test_manual_creation_keeps_all_plan_fields(self, client):
        response = make_event(
            client, HEAD, is_fundamental=True, venue="АО НПО Орион",
            industrial_partner="АО НПО Орион", academic_year="2026/2027",
        )
        assert response.status_code == 201
        event = response.json()
        assert event["title"] == "Круглый стол «Погружение в науку»"
        assert event["direction"] == "educational"
        assert event["level"] == "university"
        assert event["venue"] == event["industrial_partner"] == "АО НПО Орион"
        assert event["period_text"] == "Сентябрь 2026"
        assert event["planned_from"] == "2026-09-01"
        assert event["planned_to"] == "2026-09-30"
        assert event["target_headcount"] == 70
        assert event["subdivision_id"] == 1
        # CAT head retains control/signature; the confirmed curator organizes.
        assert event["responsible_name"] == "Беликова Мариана Станиславовна"
        assert event['responsible_profile_id'] == 190
        assert event["is_fundamental"] is True
        assert event["academic_year"] == "2026/2027"
        assert event["status"] == "planned"

    def test_a_new_event_is_planned(self, client):
        payload = make_event(client).json()
        assert payload["status"] == "planned"
        assert payload["artifacts_present"] == 0
        assert payload["artifacts_required"] == 4

    def test_holding_moves_it_to_held_and_sets_the_academic_year(self, client):
        event_id = make_event(client).json()["id"]
        payload = client.post(
            f"/events/{event_id}/hold", json={"held_on": "2026-09-18"}, headers=HEAD
        ).json()
        assert payload["status"] == "held"
        assert payload["held_on"] == "2026-09-18"
        assert payload["academic_year"] == "2026/2027"

    def test_no_cloud_folder_while_documents_live_in_s3(self, client, files):
        event_id = make_event(client).json()["id"]
        payload = client.post(
            f"/events/{event_id}/hold", json={"held_on": "2026-09-18"}, headers=HEAD
        ).json()
        assert files.folders == []
        assert payload["cloud_folder_url"] == ""

    def test_the_cloud_folder_is_created_on_hold(self, client, files, monkeypatch):
        monkeypatch.setenv("EVENTS_CLOUD_FOLDERS_ENABLED", "true")
        files.cloud = True
        event_id = make_event(client).json()["id"]
        payload = client.post(
            f"/events/{event_id}/hold", json={"held_on": "2026-09-18"}, headers=HEAD
        ).json()
        assert files.folders, "папка мероприятия должна появиться сразу"
        assert payload["cloud_folder_url"].startswith("https://cloud.mirea.ru/")

    def test_an_unreachable_cloud_does_not_lose_the_date(self, client, files, monkeypatch):
        # Дата проведения — факт. Он должен сохраниться даже когда облако молчит:
        # папка досоздастся при первой загрузке документа.
        monkeypatch.setenv("EVENTS_CLOUD_FOLDERS_ENABLED", "true")
        files.fail = True
        event_id = make_event(client).json()["id"]
        payload = client.post(
            f"/events/{event_id}/hold", json={"held_on": "2026-09-18"}, headers=HEAD
        ).json()
        assert payload["held_on"] == "2026-09-18"
        assert payload["status"] == "held"
        assert payload["cloud_folder_url"] == ""

    def test_missing_artifacts_are_named_not_counted(self, client):
        event_id = make_event(client).json()["id"]
        client.post(f"/events/{event_id}/hold", json={"held_on": "2026-09-18"}, headers=HEAD)
        payload = client.get(f"/events/{event_id}", headers=HEAD).json()
        kinds = {item["kind"] for item in payload["missing_artifacts"]}
        assert kinds == {"order", "participants", "memo", "news_url"}

    def test_cancelling_keeps_it_out_of_the_review_queue(self, client):
        event_id = make_event(client).json()["id"]
        payload = client.post(
            f"/events/{event_id}/cancel", json={"reason": "не состоялось"}, headers=HEAD
        ).json()
        assert payload["status"] == "cancelled"
        assert payload["review_status"] == ""

    def test_a_cancelled_event_cannot_be_held_until_restored(self, client):
        event_id = make_event(client).json()["id"]
        client.post(f"/events/{event_id}/cancel", json={"reason": "нет"}, headers=HEAD)
        response = client.post(
            f"/events/{event_id}/hold", json={"held_on": "2026-09-18"}, headers=HEAD
        )
        assert response.status_code == 409
        restored = client.post(f"/events/{event_id}/restore", headers=HEAD).json()
        assert restored["status"] == "planned"


class TestPlanFields:
    def test_a_head_cannot_bend_the_target_headcount(self, client):
        # Иначе план подгонялся бы под факт, и «план против факта» перестал бы
        # что-либо значить.
        event_id = make_event(client).json()["id"]
        response = client.put(
            f"/events/{event_id}", json={"target_headcount": 5}, headers=HEAD
        )
        assert response.status_code == 403
        assert "target_headcount" in response.json()["detail"]

    def test_the_director_can(self, client):
        event_id = make_event(client).json()["id"]
        payload = client.put(
            f"/events/{event_id}", json={"target_headcount": 5}, headers=DIRECTOR
        ).json()
        assert payload["target_headcount"] == 5

    def test_a_head_can_fill_the_facts(self, client):
        event_id = make_event(client).json()["id"]
        payload = client.put(
            f"/events/{event_id}",
            json={"news_url": "https://mirea.ru/news/42"},
            headers=HEAD,
        ).json()
        assert payload["news_url"] == "https://mirea.ru/news/42"

    def test_unknown_directory_values_are_refused(self, client):
        assert make_event(client, HEAD, direction="прочее").status_code == 422
        assert make_event(client, HEAD, level="кафедральный").status_code == 422


class TestReview:
    def test_only_the_directorate_reviews(self, client):
        event_id = make_event(client).json()["id"]
        response = client.post(
            f"/events/{event_id}/review", json={"accepted": True}, headers=HEAD
        )
        assert response.status_code == 403

    def test_an_unfinished_event_cannot_be_accepted(self, client):
        event_id = make_event(client).json()["id"]
        response = client.post(
            f"/events/{event_id}/review", json={"accepted": True}, headers=DIRECTOR
        )
        assert response.status_code == 409

    def test_rework_demands_a_reason(self, client):
        event_id = make_event(client).json()["id"]
        response = client.post(
            f"/events/{event_id}/review",
            json={"accepted": False, "comment": "   "},
            headers=DIRECTOR,
        )
        assert response.status_code == 422

    def test_rework_records_who_and_why(self, client):
        event_id = make_event(client).json()["id"]
        payload = client.post(
            f"/events/{event_id}/review",
            json={"accepted": False, "comment": "СЗ без номера"},
            headers=DIRECTOR,
        ).json()
        assert payload["review_status"] == "rework"
        assert payload["review_comment"] == "СЗ без номера"
        assert payload["reviewed_by_name"] == "director"


class TestDeletion:
    def test_a_head_cannot_delete_a_plan_row(self, client):
        event_id = make_event(client).json()["id"]
        assert client.delete(f"/events/{event_id}", headers=HEAD).status_code == 403

    def test_the_director_can(self, client):
        event_id = make_event(client).json()["id"]
        client.post(f'/events/{event_id}/cancel',json={'reason':'Ошибочная строка плана'},headers=DIRECTOR)
        assert client.delete(f"/events/{event_id}", headers=DIRECTOR).status_code == 204
        assert client.get(f"/events/{event_id}", headers=DIRECTOR).status_code == 404
