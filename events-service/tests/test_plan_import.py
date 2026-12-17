"""Импорт плана мероприятий из XLSX.

Файл плана ведут люди: колонки переставляют, шапку сдвигают, месяц пишут как
придётся. Проверяется, что импорт это переживает — и что он не притворяется
успешным там, где на самом деле не понял.
"""

from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook

from tests.conftest import DIRECTOR, HEAD

HEADERS = [
    "Кафедра организатор",
    "Название программы/проекта, мероприятия",
    "Направленность:",
    "Уровень:",
    "Месяц проведения",
    "Целевая численность СТУДЕНТОВ, чел.",
    "Индустриальный  партнер",
    "Место проведения",
    "ФИО ответственного",
]

ROWS = [
    [
        "Кафедра цифровых и аддитивных технологий",
        'Круглый стол-семинар "Погружение в науку"',
        "обучающее",
        "университетский",
        "Сентябрь 2026",
        70,
        "",
        "РТУ МИРЭА, кафедра цифровых и аддитивных технологий",
        "Крылов Владимир Валерьевич",
    ],
    [
        "Кафедра цифровых и аддитивных технологий",
        "Серия мастер-классов «Виртуальная реальность в Машиностроении»",
        "обучающее",
        "университетский",
        "Март - мая 2027",
        10,
        "",
        "РТУ МИРЭА, кафедра цифровых и аддитивных технологий",
        "Крылов Владимир Валерьевич",
    ],
    [
        "Кафедра цифровых и аддитивных технологий",
        "Экскурсия в «Москабельмет»",
        "обучающее",
        "университетский",
        "Март - мая 2027",
        15,
        'ГК "Москабельмет"',
        "«Москабельмет»",
        "Крылов Владимир Валерьевич",
    ],
]


def make_plan(rows=None, *, headers=None, blank_rows_before=2) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    # Шапка почти никогда не на первой строке: сверху живут заголовок и
    # объединённые ячейки.
    for _ in range(blank_rows_before):
        sheet.append([])
    sheet.append(headers if headers is not None else HEADERS)
    for row in rows if rows is not None else ROWS:
        sheet.append(row)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def upload(client, content: bytes, *, dry_run=True, headers=DIRECTOR, year="2026/2027"):
    return client.post(
        "/plan/import",
        files={
            "file": (
                "plan.xlsx",
                content,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        data={"dry_run": str(dry_run).lower(), "academic_year": year},
        headers=headers,
    )


class TestAccess:
    def test_a_head_cannot_import_the_plan(self, client):
        response = upload(client, make_plan(), headers=HEAD)
        assert response.status_code == 403


class TestDryRun:
    def test_it_reports_without_writing(self, client):
        payload = upload(client, make_plan()).json()
        assert payload["dry_run"] is True
        assert payload["rows_total"] == 3
        assert payload["created"] == 3

        # Ничего не записано: список по-прежнему пуст.
        listing = client.get("/events", headers=DIRECTOR).json()
        assert listing["total"] == 0

    def test_the_header_is_found_below_merged_title_rows(self, client):
        payload = upload(client, make_plan(blank_rows_before=5)).json()
        assert payload["rows_total"] == 3

    def test_columns_are_found_by_name_not_position(self, client):
        # Кафедру и название меняем местами — раскладка должна поехать за
        # заголовками, а не за индексами.
        swapped_headers = [HEADERS[1], HEADERS[0], *HEADERS[2:]]
        swapped_rows = [[row[1], row[0], *row[2:]] for row in ROWS]
        payload = upload(client, make_plan(swapped_rows, headers=swapped_headers)).json()
        titles = [row["title"] for row in payload["rows"]]
        assert titles[0] == 'Круглый стол-семинар "Погружение в науку"'
        assert payload["rows"][0]["subdivision_name"].startswith("Кафедра цифровых")

    def test_a_file_without_a_recognisable_header_is_refused(self, client):
        response = upload(client, make_plan(headers=["раз", "два", "три"]))
        assert response.status_code == 422
        assert "заголовк" in response.json()["detail"].lower()


class TestParsing:
    def test_directory_values_become_codes(self, client):
        rows = upload(client, make_plan()).json()["rows"]
        assert rows[0]["direction"] == "educational"
        assert rows[0]["level"] == "university"

    def test_a_single_month_becomes_a_period(self, client):
        rows = upload(client, make_plan()).json()["rows"]
        assert rows[0]["planned_from"] == "2026-09-01"
        assert rows[0]["planned_to"] == "2026-09-30"

    def test_a_loose_range_is_parsed_too(self, client):
        # «Март - мая 2027» — именно так это и написано в плане.
        rows = upload(client, make_plan()).json()["rows"]
        assert rows[1]["planned_from"] == "2027-03-01"
        assert rows[1]["planned_to"] == "2027-05-31"

    def test_the_academic_year_follows_the_parsed_period(self, client):
        rows = upload(client, make_plan()).json()["rows"]
        assert rows[0]["academic_year"] == "2026/2027"
        assert rows[1]["academic_year"] == "2026/2027"

    def test_headcount_survives_being_written_as_text(self, client):
        rows = upload(client, make_plan([[*ROWS[0][:5], "70 чел.", *ROWS[0][6:]]])).json()
        assert rows["rows"][0]["target_headcount"] == 70


class TestIssues:
    def test_an_unknown_department_is_reported_but_the_name_is_kept(self, client):
        row = [*ROWS[0]]
        row[0] = "Кафедра неизвестных наук"
        payload = upload(client, make_plan([row])).json()
        entry = payload["rows"][0]
        assert entry["subdivision_id"] is None
        assert entry["subdivision_name"] == "Кафедра неизвестных наук"
        assert any("не найдена" in issue for issue in entry["issues"])

    def test_an_unknown_directory_value_is_reported_not_swallowed(self, client):
        row = [*ROWS[0]]
        row[2] = "просветительское"
        payload = upload(client, make_plan([row])).json()
        entry = payload["rows"][0]
        assert entry["direction"] == ""
        assert any("направленность" in issue for issue in entry["issues"])

    def test_an_unparseable_period_is_kept_verbatim_and_flagged(self, client):
        row = [*ROWS[0]]
        row[4] = "в течение года"
        payload = upload(client, make_plan([row])).json()
        entry = payload["rows"][0]
        assert entry["period_text"] == "в течение года"
        assert entry["planned_from"] is None
        assert any("не разобран" in issue for issue in entry["issues"])

    def test_a_row_without_a_title_is_skipped_not_imported(self, client):
        row = [*ROWS[0]]
        row[1] = ""
        payload = upload(client, make_plan([row])).json()
        assert payload["skipped"] == 1
        assert payload["created"] == 0


class TestApply:
    def test_rows_become_events(self, client):
        payload = upload(client, make_plan(), dry_run=False).json()
        assert payload["created"] == 3

        listing = client.get("/events", headers=DIRECTOR).json()
        assert listing["total"] == 3
        titles = {item["title"] for item in listing["items"]}
        assert 'Круглый стол-семинар "Погружение в науку"' in titles

    def test_a_second_run_updates_instead_of_duplicating(self, client):
        upload(client, make_plan(), dry_run=False)
        again = upload(client, make_plan(), dry_run=False).json()
        assert again["created"] == 0
        assert again["updated"] == 3
        assert client.get("/events", headers=DIRECTOR).json()["total"] == 3

    def test_reimport_does_not_erase_the_work_of_the_department(self, client):
        upload(client, make_plan(), dry_run=False)
        listing = client.get("/events", headers=DIRECTOR).json()
        event_id = listing["items"][0]["id"]

        client.post(f"/events/{event_id}/hold", json={"held_on": "2026-09-18"}, headers=DIRECTOR)
        client.put(
            f"/events/{event_id}",
            json={"news_url": "https://mirea.ru/news/42"},
            headers=DIRECTOR,
        )

        # Повторный импорт правит план, а не стирает факт.
        upload(client, make_plan(), dry_run=False)
        event = client.get(f"/events/{event_id}", headers=DIRECTOR).json()
        assert event["held_on"] == "2026-09-18"
        assert event["news_url"] == "https://mirea.ru/news/42"
        assert event["status"] == "held"

    def test_the_import_is_journalled_with_its_issues(self, client):
        row = [*ROWS[0]]
        row[0] = "Кафедра неизвестных наук"
        payload = upload(client, make_plan([row]), dry_run=False).json()
        assert payload["issues_total"] == 1


def test_an_empty_file_is_refused(client):
    response = client.post(
        "/plan/import",
        files={"file": ("plan.xlsx", b"", "application/octet-stream")},
        data={"dry_run": "true"},
        headers=DIRECTOR,
    )
    assert response.status_code == 422
