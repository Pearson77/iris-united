"""Ответственный за мероприятие: ФИО из плана становится ссылкой на профиль.

Совпадение даёт сотруднику право вести мероприятие, поэтому проверяется и то,
что привязка снимается, когда в плане записали другого человека.
"""

from __future__ import annotations

from tests.conftest import DIRECTOR, HEAD
from tests.test_events_api import make_event as generic_make_event
from tests.test_plan_import import ROWS, make_plan, upload


def make_event(client, headers=HEAD, **overrides):
    """Exercise generic name matching in an ordinary department.

    CAT has its own explicit head-exclusion tests; these tests retain the
    original nullable/matching/cache assertions for all other departments.
    """
    from src.main import app
    app.state.users_client.subdivisions[0] = {'id': 1, 'name': 'Кафедра информационных систем',
        'short_name': 'ИС', 'slug': 'is'}
    return generic_make_event(client, headers,
        subdivision_name='Кафедра информационных систем', **overrides)


def test_new_event_links_responsible_to_employee(client, users):
    users.add_employee(40, "Крылов Владимир Валерьевич")
    event = make_event(client, HEAD).json()
    assert event["responsible_profile_id"] == 40


def test_list_links_events_created_before_the_employee_appeared(client, users):
    event_id = make_event(client, HEAD).json()["id"]
    assert client.get(f"/events/{event_id}", headers=HEAD).json()["responsible_profile_id"] is None

    users.add_employee(40, "Крылов Владимир Валерьевич")
    # Промах недавно был — список спросит снова только после паузы.
    from src.services.responsible import clear_miss_cache

    clear_miss_cache()
    items = client.get("/events", headers=HEAD).json()["items"]
    assert items[0]["responsible_profile_id"] == 40


def test_misses_are_not_asked_on_every_page(client, users):
    make_event(client, HEAD)
    calls = len(users.staff_calls)
    client.get("/events", headers=HEAD)
    client.get("/events", headers=HEAD)
    assert len(users.staff_calls) == calls


def test_initials_are_replaced_with_the_profile_name(client, users):
    users.add_employee(40, "Крылов Владимир Валерьевич", "доц. Зуев В.В.")
    event = make_event(client, HEAD, responsible_name="доц. Зуев В.В.").json()
    assert event["responsible_profile_id"] == 40
    assert event["responsible_name"] == "Крылов Владимир Валерьевич"


def test_renaming_the_responsible_drops_the_old_link(client, users):
    users.add_employee(40, "Крылов Владимир Валерьевич")
    event_id = make_event(client, HEAD).json()["id"]
    updated = client.put(
        f"/events/{event_id}", json={"responsible_name": "Петров Пётр Петрович"}, headers=DIRECTOR
    ).json()
    assert updated["responsible_profile_id"] is None
    assert updated["responsible_name"] == "Петров Пётр Петрович"


def test_plan_import_links_and_reports_unknown_responsibles(client, users):
    users.add_employee(40, "Крылов Владимир Валерьевич")
    rows = [list(row) for row in ROWS]
    rows[2][-1] = "Неизвестный Н.Н."

    preview = upload(client, make_plan(rows), dry_run=True).json()
    issues = {row["title"]: row["issues"] for row in preview["rows"]}
    assert any("не найден среди сотрудников" in issue for issue in issues[rows[2][1]])
    assert not issues[rows[0][1]]

    upload(client, make_plan(rows), dry_run=False)
    items = client.get("/events", headers=DIRECTOR).json()["items"]
    linked = {item["title"]: item["responsible_profile_id"] for item in items}
    assert linked[rows[0][1]] == 40
    assert linked[rows[2][1]] is None
