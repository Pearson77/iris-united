from datetime import date

from src.services.academic_year import (
    academic_year_bounds,
    academic_year_for,
    parse_period,
)


def test_health_is_public_and_names_the_academic_year(client):
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert "/" in payload["academic_year"]


class TestAcademicYear:
    def test_september_opens_the_new_year(self):
        assert academic_year_for(date(2026, 9, 1)) == "2026/2027"

    def test_august_still_belongs_to_the_outgoing_one(self):
        assert academic_year_for(date(2026, 8, 31)) == "2025/2026"

    def test_january_belongs_to_the_year_that_started_in_september(self):
        assert academic_year_for(date(2027, 1, 15)) == "2026/2027"

    def test_bounds_run_from_september_to_august(self):
        begin, end = academic_year_bounds("2026/2027")
        assert begin == date(2026, 9, 1)
        assert end == date(2027, 8, 31)


class TestParsePeriod:
    def test_single_month(self):
        assert parse_period("Сентябрь 2026") == (date(2026, 9, 1), date(2026, 9, 30))

    def test_range_inside_one_year(self):
        # «Март - мая 2027»: год указан один и относится к обеим границам.
        assert parse_period("Март - мая 2027") == (date(2027, 3, 1), date(2027, 5, 31))

    def test_range_across_the_new_year(self):
        assert parse_period("Сентябрь 2026 - январь 2027") == (
            date(2026, 9, 1),
            date(2027, 1, 31),
        )

    def test_range_wrapping_december_with_a_single_year(self):
        assert parse_period("Ноябрь - февраль 2027") == (
            date(2027, 11, 1),
            date(2028, 2, 29),
        )

    def test_unparseable_text_stays_unparsed_instead_of_guessing(self):
        # Выдуманная дата увела бы мероприятие не в тот учебный год, поэтому
        # промолчать здесь правильнее, чем угадать.
        assert parse_period("в течение года") == (None, None)
        assert parse_period("") == (None, None)
        assert parse_period("2027") == (None, None)
