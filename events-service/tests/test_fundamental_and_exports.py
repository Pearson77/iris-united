"""Отметка «Фундаментальная дисциплина» и выгрузки в XLSX со списка и карточки."""

from __future__ import annotations

from base64 import b64decode
from io import BytesIO

from openpyxl import load_workbook

from src.app_logger import set_app_logger
from tests.conftest import HEAD, OFFICE, OTHER_HEAD
from tests.test_events_api import make_event
from tests.test_journal_update import RecordingLogger, _record
from tests.test_participants import DEFAULT_ROWS, make_list, seed_students, upload_list


def read_sheet(payload: dict) -> list[list]:
    workbook = load_workbook(BytesIO(b64decode(payload["content_base64"])))
    sheet = workbook.active
    return [[cell.value for cell in row] for row in sheet.iter_rows()]


class TestFundamental:
    def test_a_new_event_is_not_fundamental(self, client):
        assert make_event(client).json()["is_fundamental"] is False

    def test_the_department_toggles_it(self, client):
        logger = RecordingLogger()
        set_app_logger(logger)
        try:
            event_id = make_event(client).json()["id"]
            payload = client.put(
                f"/events/{event_id}", json={"is_fundamental": True}, headers=HEAD
            ).json()
            assert payload["is_fundamental"] is True
            payload = client.put(
                f"/events/{event_id}", json={"is_fundamental": False}, headers=HEAD
            ).json()
            assert payload["is_fundamental"] is False
            # Отметка читается в истории действием, без дубля «Изменено: ...».
            assert _record(event_id, logger) == [
                ("event_update", "Отмечено как фундаментальная дисциплина"),
                ("event_update", "Снята отметка «Фундаментальная дисциплина»"),
            ]
        finally:
            set_app_logger(None)

    def test_an_explicit_null_leaves_it_alone(self, client):
        event_id = make_event(client, is_fundamental=True).json()["id"]
        response = client.put(
            f"/events/{event_id}", json={"is_fundamental": None}, headers=HEAD
        )
        assert response.status_code == 200
        assert response.json()["is_fundamental"] is True

    def test_read_only_viewers_cannot_toggle_it(self, client):
        event_id = make_event(client).json()["id"]
        response = client.put(
            f"/events/{event_id}", json={"is_fundamental": True}, headers=OFFICE
        )
        assert response.status_code == 403

    def test_the_list_filters_by_it(self, client):
        make_event(client, title="Фундаментальное", is_fundamental=True)
        make_event(client, title="Прикладное")

        only = client.get("/events?is_fundamental=true", headers=HEAD).json()
        assert [item["title"] for item in only["items"]] == ["Фундаментальное"]
        assert only["total"] == 1

        rest = client.get("/events?is_fundamental=false", headers=HEAD).json()
        assert [item["title"] for item in rest["items"]] == ["Прикладное"]

        everything = client.get("/events", headers=HEAD).json()
        assert everything["total"] == 2


class TestEventsExport:
    def test_the_export_follows_the_filters_and_the_scope(self, client):
        make_event(client, title="Фундаментальное", is_fundamental=True)
        make_event(client, title="Прикладное")
        make_event(client, OTHER_HEAD, subdivision_id=2, title="Чужое", is_fundamental=True)

        response = client.post("/events/export?is_fundamental=true", headers=HEAD)
        assert response.status_code == 200
        payload = response.json()
        assert payload["format"] == "xlsx"
        assert payload["file_name"].endswith(".xlsx")

        rows = read_sheet(payload)
        header = rows[0]
        assert "Фундаментальная дисциплина" in header
        titles = [row[header.index("Мероприятие")] for row in rows[1:]]
        # Чужая кафедра в файл не попадает — как и на экран.
        assert titles == ["Фундаментальное"]
        assert rows[1][header.index("Фундаментальная дисциплина")] == "да"

    def test_the_export_needs_no_reports_permission(self, client):
        make_event(client)
        assert client.post("/events/export", headers=HEAD).status_code == 200


class TestParticipantsExport:
    def test_participants_are_exported_as_in_the_card(self, client, users):
        seed_students(users)
        event_id = make_event(client).json()["id"]
        upload_list(client, event_id, make_list(DEFAULT_ROWS))

        response = client.post(f"/events/{event_id}/participants/export", headers=OFFICE)
        assert response.status_code == 200
        rows = read_sheet(response.json())
        assert rows[0] == ["№", "ФИО", "Группа", "Сопоставление"]
        assert [row[1] for row in rows[1:]] == [row[1] for row in DEFAULT_ROWS]
        assert rows[1][3] == "автоматически"

    def test_a_foreign_event_is_not_exported(self, client):
        event_id = make_event(client).json()["id"]
        response = client.post(
            f"/events/{event_id}/participants/export", headers=OTHER_HEAD
        )
        assert response.status_code == 404
