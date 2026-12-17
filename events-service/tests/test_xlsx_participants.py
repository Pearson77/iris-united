"""Список участников: разбор файла, матчинг и ручной разбор.

Здесь живёт единственная цифра, ради которой всё затевалось, — «уникальные
студенты института». Её ломают тихо: повтором строки, приписанным однофамильцем
или потерянным человеком, и в интерфейсе всё это выглядит правдоподобно.
"""

from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook

from tests.conftest import HEAD, OFFICE
from tests.test_events_api import make_event


def make_list(rows, headers=("№", "ФИО", "Группа"), blank_rows_before=0) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    for _ in range(blank_rows_before):
        sheet.append([])
    sheet.append(list(headers))
    for row in rows:
        sheet.append(list(row))
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def upload_list(client, event_id, content, *, name="uchastniki.xlsx", headers=HEAD):
    return client.post(
        f"/events/{event_id}/participants/import",
        files={
            "file": (
                name,
                content,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        headers=headers,
    )


def seed_students(users):
    users.add_student(1001, "Иванов Иван Иванович", "ИКБО-01-24", group_id=100)
    users.add_student(1002, "Петрова Анна Сергеевна", "ИКБО-04-24", group_id=101)
    users.add_student(1003, "Сидоров Сидор Сидорович", "ИКБО-01-24", group_id=100)


DEFAULT_ROWS = [
    [1, "Иванов Иван Иванович", "ИКБО-01-24"],
    [2, "Петрова Анна Сергеевна", "ИКБО-04-24"],
    [3, "Сидоров Сидор Сидорович", "ИКБО-01-24"],
]


class TestTemplate:
    def test_the_template_is_downloadable(self, client):
        event_id = make_event(client).json()["id"]
        response = client.get(f"/events/{event_id}/participants/template", headers=HEAD)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/vnd.openxml")
        assert len(response.content) > 0

    def test_the_template_round_trips_through_the_parser(self, client, users):
        # Шаблон задаёт формат. Если его собственный файл не разбирается, он
        # бесполезен.
        seed_students(users)
        event_id = make_event(client).json()["id"]
        template = client.get(
            f"/events/{event_id}/participants/template", headers=HEAD
        ).content
        payload = upload_list(client, event_id, template).json()
        assert payload["rows_total"] == 2


class TestParsing:
    def test_a_numbered_list_is_parsed(self, client, users):
        seed_students(users)
        event_id = make_event(client).json()["id"]
        payload = upload_list(client, event_id, make_list(DEFAULT_ROWS)).json()
        assert payload["rows_total"] == 3
        assert payload["resolved"] == 3

    def test_a_list_without_the_number_column_works_too(self, client, users):
        seed_students(users)
        event_id = make_event(client).json()["id"]
        rows = [[row[1], row[2]] for row in DEFAULT_ROWS]
        payload = upload_list(
            client, event_id, make_list(rows, headers=("ФИО", "Группа"))
        ).json()
        assert payload["resolved"] == 3

    def test_a_name_split_into_three_columns_is_reassembled(self, client, users):
        seed_students(users)
        event_id = make_event(client).json()["id"]
        rows = [[1, "Иванов", "Иван", "Иванович", "ИКБО-01-24"]]
        payload = upload_list(
            client,
            event_id,
            make_list(rows, headers=("№", "Фамилия", "Имя", "Отчество", "Группа")),
        ).json()
        assert payload["resolved"] == 1

    def test_the_header_is_found_below_a_title_row(self, client, users):
        seed_students(users)
        event_id = make_event(client).json()["id"]
        payload = upload_list(
            client, event_id, make_list(DEFAULT_ROWS, blank_rows_before=3)
        ).json()
        assert payload["rows_total"] == 3

    def test_csv_is_accepted(self, client, users):
        seed_students(users)
        event_id = make_event(client).json()["id"]
        csv_content = "№;ФИО;Группа\n1;Иванов Иван Иванович;ИКБО-01-24\n".encode("utf-8")
        payload = client.post(
            f"/events/{event_id}/participants/import",
            files={"file": ("list.csv", csv_content, "text/csv")},
            headers=HEAD,
        ).json()
        assert payload["resolved"] == 1

    def test_a_file_without_recognisable_headers_is_refused(self, client):
        event_id = make_event(client).json()["id"]
        response = upload_list(
            client, event_id, make_list([[1, "x"]], headers=("раз", "два"))
        )
        assert response.status_code == 422
        assert "ФИО" in response.json()["detail"]


class TestMatching:
    def test_unknown_people_are_reported_not_invented(self, client, users):
        seed_students(users)
        event_id = make_event(client).json()["id"]
        rows = [*DEFAULT_ROWS, [4, "Неизвестный Некто Никитич", "ИКБО-01-24"]]
        payload = upload_list(client, event_id, make_list(rows)).json()
        assert payload["resolved"] == 3
        assert payload["not_found"] == 1
        assert payload["event"]["participants_unresolved"] == 1

    def test_ambiguous_rows_carry_their_candidates(self, client, users):
        seed_students(users)
        users.ambiguous.add(("иванов и. и.", "икбо-01-24"))
        event_id = make_event(client).json()["id"]
        payload = upload_list(
            client, event_id, make_list([[1, "Иванов И. И.", "ИКБО-01-24"]])
        ).json()
        assert payload["ambiguous"] == 1
        assert payload["resolved"] == 0

    def test_a_repeated_person_is_counted_once(self, client, users):
        # В списках, набранных руками, повторы — обычное дело.
        seed_students(users)
        event_id = make_event(client).json()["id"]
        rows = [*DEFAULT_ROWS, [4, "Иванов Иван Иванович", "ИКБО-01-24"]]
        payload = upload_list(client, event_id, make_list(rows)).json()
        assert payload["duplicates_dropped"] == 1
        assert payload["event"]["participants_resolved"] == 3

    def test_an_unavailable_users_service_does_not_lose_the_list(self, client, users):
        # ФИО и группа — факт, который принёс заведующий. Терять его из-за
        # молчащего соседа нельзя: строки просто останутся неразобранными.
        seed_students(users)
        event_id = make_event(client).json()["id"]
        users.fail = True
        payload = upload_list(client, event_id, make_list(DEFAULT_ROWS)).json()
        assert payload["stored"] == 3
        assert payload["resolved"] == 0
        assert payload["matching_available"] is False


class TestReplacement:
    def test_a_second_upload_replaces_the_list_instead_of_appending(self, client, users):
        seed_students(users)
        event_id = make_event(client).json()["id"]
        upload_list(client, event_id, make_list(DEFAULT_ROWS))
        payload = upload_list(client, event_id, make_list(DEFAULT_ROWS[:1])).json()
        assert payload["event"]["participants_total"] == 1


class TestAccessAndErrors:
    def test_reader_cannot_import(self, client):
        event_id = make_event(client).json()["id"]
        assert upload_list(client, event_id, make_list(DEFAULT_ROWS), headers=OFFICE).status_code == 403

    def test_other_department_cannot_import(self, client):
        from tests.conftest import OTHER_HEAD
        event_id = make_event(client).json()["id"]
        assert upload_list(client, event_id, make_list(DEFAULT_ROWS), headers=OTHER_HEAD).status_code == 404

    def test_template_requires_edit_access(self, client):
        event_id = make_event(client).json()["id"]
        assert client.get(f"/events/{event_id}/participants/template", headers=OFFICE).status_code == 403
        assert client.get("/events/999999/participants/template", headers=HEAD).status_code == 404

    def test_invalid_file_preserves_existing_participants(self, client, users):
        seed_students(users)
        event_id = make_event(client).json()["id"]
        initial = upload_list(client, event_id, make_list(DEFAULT_ROWS)).json()["event"]["participants"]
        assert upload_list(client, event_id, b"not an Excel file").status_code == 422
        assert upload_list(client, event_id, b"").status_code == 422
        assert client.get(f"/events/{event_id}/participants", headers=HEAD).json()["items"] == initial
        assert all(row["source"] == "import" for row in initial)

    def test_upload_limit(self, client, monkeypatch):
        from src.config import get_settings
        event_id = make_event(client).json()["id"]
        monkeypatch.setattr(get_settings(), "max_upload_bytes", 8)
        assert upload_list(client, event_id, b"x" * 9).status_code == 413
