"""Отчёты, статистика и мониторинги.

Главное, что здесь проверяется, — честность цифр. Отчёт, который завысил
«уникальных студентов» или спрятал нераспознанные строки, выглядит ровно так же,
как правильный, и поймать это можно только тестом.
"""

from __future__ import annotations

import base64
from datetime import date, timedelta
from io import BytesIO

from openpyxl import load_workbook

from src.services.academic_year import academic_year_for

from tests.conftest import DIRECTOR, HEAD, OFFICE, OTHER_HEAD
from tests.test_events_api import make_event
from tests.test_documents import add_order
from tests.test_participants import make_list, seed_students, upload_list


def close_event(client, event_id, *, headers=HEAD, held_on="2026-09-18"):
    """Доводит мероприятие до «закрыто»: дата, приказ с реквизитами,
    служебная записка с одним участником и новость."""
    client.post(f"/events/{event_id}/hold", json={"held_on": held_on}, headers=headers)
    add_order(client, event_id, headers=headers)
    upload_list(
        client, event_id, make_list([[1, "Иванов Иван Иванович", "ИКБО-01-24"]]), headers=headers
    )
    return client.put(
        f"/events/{event_id}",
        json={"news_url": "https://mirea.ru/news/42"},
        headers=headers,
    ).json()


def seeded_event(client, users, *, rows=None, headers=HEAD, **overrides):
    seed_students(users)
    event_id = make_event(client, headers, **overrides).json()["id"]
    close_event(client, event_id, headers=headers)
    upload_list(
        client,
        event_id,
        make_list(
            rows
            or [
                [1, "Иванов Иван Иванович", "ИКБО-01-24"],
                [2, "Петрова Анна Сергеевна", "ИКБО-04-24"],
            ]
        ),
        headers=headers,
    )
    return event_id


class TestParticipationReport:
    def test_it_carries_every_column_the_directorate_asked_for(
        self, client, users, monkeypatch
    ):
        monkeypatch.setenv("EVENTS_PUBLIC_BASE_URL", "https://portal.example/")
        event_id = seeded_event(client, users)
        payload = client.get("/reports/participation", headers=DIRECTOR).json()
        assert payload["total"] == 2
        row = payload["items"][0]
        assert row["full_name"] == "Иванов Иван Иванович"
        assert row["study_group_title"] == "ИКБО-01-24"
        assert row["event_title"].startswith("Круглый стол")
        assert row["held_on"] == "2026-09-18"
        assert row["news_url"] == "https://mirea.ru/news/42"
        # Файл в приватном S3: ссылка ведёт на портал, который проверит права.
        assert row["memo_url"].startswith(
            f"https://portal.example/api/events/events/{event_id}/documents/"
        )
        assert row["memo_url"].endswith("/content")
        # Реквизиты — распорядительного документа, подтверждённые человеком.
        assert row["order_type_title"] == "Приказ"
        assert row["order_number"] == "1234-р"
        assert row["order_date"] == "2026-10-12"

    def test_the_memo_link_comes_from_the_cloud(self, client, users, files):
        files.cloud_categories = {"event_official"}
        seeded_event(client, users)
        rows = client.get("/reports/participation", headers=DIRECTOR).json()["items"]
        assert rows and all(
            row["memo_url"].startswith("https://cloud.mirea.ru/") for row in rows
        )

    def test_unresolved_rows_stay_visible_and_counted_apart(self, client, users):
        event_id = seeded_event(
            client,
            users,
            rows=[
                [1, "Иванов Иван Иванович", "ИКБО-01-24"],
                [2, "Неизвестный Некто Никитич", "ИКБО-01-24"],
            ],
        )
        payload = client.get("/reports/participation", headers=DIRECTOR).json()
        assert payload["total"] == 2
        assert payload["unresolved"] == 1

    def test_a_head_cannot_read_the_institute_report(self, client, users):
        seeded_event(client, users)
        assert client.get("/reports/participation", headers=HEAD).status_code == 403

    def test_the_academic_office_can(self, client, users):
        seeded_event(client, users)
        assert client.get("/reports/participation", headers=OFFICE).status_code == 200


class TestUniqueStudents:
    def test_a_student_on_two_events_is_counted_once(self, client, users):
        # Это и есть та цифра, ради которой всё затевалось.
        seeded_event(client, users)
        second = make_event(client, HEAD, title="Экскурсия в ЦНИИТМАШ").json()["id"]
        close_event(client, second, held_on="2026-10-10")
        upload_list(
            client, second, make_list([[1, "Иванов Иван Иванович", "ИКБО-01-24"]])
        )

        payload = client.get("/reports/students", headers=DIRECTOR).json()
        assert payload["total"] == 2
        ivanov = next(i for i in payload["items"] if i["full_name"].startswith("Иванов"))
        assert ivanov["events_count"] == 2

    def test_unresolved_rows_do_not_inflate_the_count(self, client, users):
        seeded_event(
            client,
            users,
            rows=[
                [1, "Иванов Иван Иванович", "ИКБО-01-24"],
                [2, "Неизвестный Некто Никитич", "ИКБО-01-24"],
            ],
        )
        payload = client.get("/reports/students", headers=DIRECTOR).json()
        assert payload["total"] == 1
        assert payload["unresolved_rows"] == 1

    def test_a_cancelled_event_does_not_contribute(self, client, users):
        event_id = seeded_event(client, users)
        client.post(
            f"/events/{event_id}/cancel", json={"reason": "не состоялось"}, headers=HEAD
        )
        payload = client.get("/reports/students", headers=DIRECTOR).json()
        assert payload["total"] == 0


class TestSubdivisionStats:
    def test_departments_are_counted_separately(self, client, users):
        seeded_event(client, users)
        other = make_event(
            client, OTHER_HEAD, subdivision_id=2,
            subdivision_name="Кафедра информационных систем",
            title="Экскурсия",
        ).json()["id"]
        close_event(client, other, headers=OTHER_HEAD, held_on="2026-10-01")

        payload = client.get("/stats/subdivisions", headers=DIRECTOR).json()
        assert payload["total"] == 2
        names = {item["subdivision_name"] for item in payload["items"]}
        assert "Кафедра информационных систем" in names

    def test_plan_versus_fact_is_a_ratio_not_a_guess(self, client, users):
        # 2 участника при плане 70 — доля, а не «почти выполнено».
        seeded_event(client, users)
        payload = client.get("/stats/subdivisions", headers=DIRECTOR).json()
        item = payload["items"][0]
        assert item["target_headcount"] == 70
        assert item["participations"] == 2
        assert item["plan_ratio"] == round(2 / 70, 3)

    def test_a_missing_target_leaves_the_ratio_undefined(self, client, users):
        # Ноль в знаменателе — не «ноль процентов», а «неизвестно».
        seed_students(users)
        event_id = make_event(client, HEAD, target_headcount=0).json()["id"]
        close_event(client, event_id)
        payload = client.get("/stats/subdivisions", headers=DIRECTOR).json()
        assert payload["items"][0]["plan_ratio"] is None

    def test_a_head_cannot_see_the_institute_breakdown(self, client, users):
        seeded_event(client, users)
        assert client.get("/stats/subdivisions", headers=HEAD).status_code == 403


class TestOverview:
    def test_it_answers_the_four_questions_of_the_front_page(self, client, users):
        seeded_event(client, users)
        payload = client.get("/stats/overview", headers=DIRECTOR).json()
        assert payload["events_planned"] == 1
        assert payload["events_held"] == 1
        assert payload["events_closed"] == 1
        assert payload["unique_students"] == 2
        assert payload["review_pending"] == 1

    def test_a_head_sees_the_overview_of_their_own_department(self, client, users):
        # Своя сводка — это те же мероприятия, что человек и так видит, только
        # посчитанные. Отдельного права за ней нет.
        seeded_event(client, users)
        payload = client.get("/stats/overview", headers=HEAD).json()
        assert payload["scope"] == "unit"
        assert payload["events_closed"] == 1


class TestCompleteness:
    def test_a_stale_event_without_documents_is_reported(self, client, users):
        # Учебный год считается по фактической дате, поэтому мероприятие
        # трёхмесячной давности может относиться к прошлому году — отчёт
        # спрашиваем именно за него.
        stale = date.today() - timedelta(days=90)
        event_id = make_event(client).json()["id"]
        client.post(
            f"/events/{event_id}/hold", json={"held_on": stale.isoformat()}, headers=HEAD
        )

        payload = client.get(
            "/stats/completeness",
            params={"academic_year": academic_year_for(stale)},
            headers=DIRECTOR,
        ).json()
        assert len(payload["overdue_documents"]) == 1
        entry = payload["overdue_documents"][0]
        assert entry["days_since"] >= 90
        assert set(entry["missing"]) == {"order", "participants", "memo", "news_url"}

    def test_a_fresh_event_is_not_nagged_about(self, client, users):
        yesterday = date.today() - timedelta(days=1)
        event_id = make_event(client).json()["id"]
        client.post(
            f"/events/{event_id}/hold",
            json={"held_on": yesterday.isoformat()},
            headers=HEAD,
        )
        payload = client.get(
            "/stats/completeness",
            params={"academic_year": academic_year_for(yesterday)},
            headers=DIRECTOR,
        ).json()
        assert payload["overdue_documents"] == []

    def test_a_closed_event_is_never_overdue(self, client, users):
        long_ago = date.today() - timedelta(days=200)
        event_id = make_event(client).json()["id"]
        close_event(client, event_id, held_on=long_ago.isoformat())
        payload = client.get(
            "/stats/completeness",
            params={"academic_year": academic_year_for(long_ago)},
            headers=DIRECTOR,
        ).json()
        assert payload["overdue_documents"] == []

    def test_an_expired_plan_period_is_a_separate_list(self, client, users):
        # «Не провели по плану» и «провели, но не оформили» — разные разговоры.
        make_event(
            client, HEAD, planned_from="2020-09-01", planned_to="2020-09-30"
        )
        payload = client.get(
            "/stats/completeness",
            params={"academic_year": "2020/2021"},
            headers=DIRECTOR,
        ).json()
        assert len(payload["overdue_plan"]) == 1
        assert payload["overdue_documents"] == []

    def test_a_head_sees_their_own_debts(self, client, users):
        stale = date.today() - timedelta(days=90)
        event_id = make_event(client).json()["id"]
        client.post(
            f"/events/{event_id}/hold", json={"held_on": stale.isoformat()}, headers=HEAD
        )
        payload = client.get(
            "/stats/completeness",
            params={"academic_year": academic_year_for(stale)},
            headers=HEAD,
        ).json()
        assert len(payload["overdue_documents"]) == 1


class TestExports:
    def test_participation_export_matches_the_agreed_columns(self, client, users):
        seeded_event(client, users)
        payload = client.post("/exports/participation", headers=DIRECTOR).json()
        assert payload["format"] == "xlsx"
        assert payload["file_name"].startswith("participation-")

        workbook = load_workbook(BytesIO(base64.b64decode(payload["content_base64"])))
        sheet = workbook["Участие"]
        headers = [cell.value for cell in sheet[1]]
        assert headers == [
            "ФИО",
            "Группа",
            "Мероприятие",
            "Дата",
            "Новость",
            "Ссылка на СЗ",
            "Распорядительный документ",
            "№ распоряжения/приказа",
            "Дата распоряжения/приказа",
        ]
        assert sheet.max_row == 3  # шапка плюс двое участников

    def test_every_report_exports(self, client, users):
        seeded_event(client, users)
        for report in ("participation", "students", "subdivisions", "events"):
            response = client.post(f"/exports/{report}", headers=DIRECTOR)
            assert response.status_code == 200, report
            assert response.json()["content_base64"]

    def test_an_unknown_report_is_404(self, client):
        assert client.post("/exports/nonsense", headers=DIRECTOR).status_code == 404

    def test_a_head_cannot_export_institute_reports(self, client, users):
        seeded_event(client, users)
        assert client.post("/exports/participation", headers=HEAD).status_code == 403
