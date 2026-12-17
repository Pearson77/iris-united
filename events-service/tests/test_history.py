"""История мероприятия и ФИО вместо логинов."""

from __future__ import annotations

from tests.conftest import DIRECTOR, HEAD, OTHER_HEAD
from tests.test_documents import held_event, upload
from tests.test_events_api import make_event


def test_history_is_read_from_the_journal_with_full_names(client, users, logs):
    event_id = make_event(client).json()["id"]
    users.names[10] = "Крылов Владимир Валерьевич"
    logs.rows = [
        {"id": 2, "created_at": "2026-09-24T10:00:00", "actor_id": 10, "actor_name": "zuev",
         "action": "event_hold", "entity_id": event_id, "summary": "проведено"},
        {"id": 3, "created_at": "2026-09-23T11:00:00", "actor_id": 99, "actor_name": "ghost",
         "action": "event_cancel", "entity_id": event_id, "summary": "отменено"},
        {"id": 1, "created_at": "2026-09-23T10:00:00", "actor_id": None, "actor_name": "system",
         "action": "unknown_action", "entity_id": event_id, "summary": "что-то"},
    ]
    payload = client.get(f"/events/{event_id}/history", headers=HEAD).json()
    assert payload["available"] is True
    first, unknown, second = payload["items"]
    # Профиля в users-service нет — остаётся то, что записано в журнале.
    assert unknown["actor_name"] == "ghost"
    assert first["actor_name"] == "Крылов Владимир Валерьевич"
    assert first["action_title"] == "Отмечено проведённым"
    assert second["actor_name"] == "system"
    assert second["action_title"] == "unknown_action"


def test_history_follows_event_visibility(client):
    event_id = make_event(client).json()["id"]
    assert client.get(f"/events/{event_id}/history", headers=OTHER_HEAD).status_code == 404


def test_an_unavailable_journal_does_not_break_the_card(client, logs):
    event_id = make_event(client).json()["id"]
    logs.fail = True
    payload = client.get(f"/events/{event_id}/history", headers=HEAD).json()
    assert payload == {"items": [], "available": False}


def test_uploader_is_stored_by_full_name(client, users):
    users.names[10] = "Крылов Владимир Валерьевич"
    event_id = held_event(client)
    document = upload(client, event_id, "order").json()["event"]["documents"][0]
    assert document["uploaded_by_name"] == "Крылов Владимир Валерьевич"


def test_old_login_names_are_replaced_when_the_card_opens(client, users):
    event_id = held_event(client)
    upload(client, event_id, "order")  # ФИО ещё неизвестно — записан логин
    users.names[10] = "Крылов Владимир Валерьевич"
    card = client.get(f"/events/{event_id}", headers=DIRECTOR).json()
    assert card["documents"][0]["uploaded_by_name"] == "Крылов Владимир Валерьевич"
