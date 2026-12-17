"""Состав проведённых мероприятий уходит в «Инициативного студента».

Отправка идёт фоновой задачей после коммита, поэтому тесты ждут её недолго.
"""

from __future__ import annotations

import time

from tests.conftest import HEAD
from tests.test_documents import hold
from tests.test_events_api import make_event
from tests.test_participants import event_with


def _wait_for(proactive, event_id, predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        payload = proactive.last(event_id)
        if payload is not None and predicate(payload):
            return payload
        time.sleep(0.02)
    raise AssertionError(f"no matching sync for event {event_id}: {proactive.calls}")


def _ids(payload) -> list[int]:
    return sorted(item["profile_id"] for item in payload["participants"])


def test_planned_event_sends_no_participants(client, ai, users, proactive):
    event_id = event_with(client, ai, users)
    payload = _wait_for(proactive, event_id, lambda p: True)
    assert payload["participants"] == []


def test_holding_sends_resolved_participants(client, ai, users, proactive):
    event_id = event_with(client, ai, users)
    hold(client, event_id, held_on="2026-10-10")
    payload = _wait_for(proactive, event_id, lambda p: p["participants"])
    assert _ids(payload) == [1001, 1002, 1003]
    assert payload["held_on"] == "2026-10-10"
    assert payload["title"] == "Круглый стол «Погружение в науку»"
    first = next(item for item in payload["participants"] if item["profile_id"] == 1001)
    assert first["study_group_title"] == "ИКБО-01-24"


def test_participant_removal_and_cancel_follow(client, ai, users, proactive):
    event_id = event_with(client, ai, users)
    hold(client, event_id)
    _wait_for(proactive, event_id, lambda p: len(p["participants"]) == 3)

    participants = client.get(f"/events/{event_id}/participants", headers=HEAD).json()
    victim = next(item for item in participants["items"] if item["profile_id"] == 1002)
    client.delete(f"/events/{event_id}/participants/{victim['id']}", headers=HEAD)
    payload = _wait_for(proactive, event_id, lambda p: len(p["participants"]) == 2)
    assert _ids(payload) == [1001, 1003]

    client.post(f"/events/{event_id}/cancel", json={"reason": "Перенос"}, headers=HEAD)
    _wait_for(proactive, event_id, lambda p: p["participants"] == [])


def test_deleted_event_clears_points(client, ai, users, proactive):
    event_id = event_with(client, ai, users)
    hold(client, event_id)
    _wait_for(proactive, event_id, lambda p: p["participants"])
    from tests.conftest import DIRECTOR

    assert client.post(f'/events/{event_id}/cancel',headers=DIRECTOR,json={'reason':'Удаление'}).status_code==200
    response = client.delete(f"/events/{event_id}", headers=DIRECTOR)
    assert response.status_code == 204, response.text
    _wait_for(proactive, event_id, lambda p: p["participants"] == [])


def test_sync_failure_does_not_break_events(client, proactive):
    proactive.fail = True
    event_id = make_event(client).json()["id"]
    assert hold(client, event_id).status_code == 200
    assert client.get(f"/events/{event_id}", headers=HEAD).status_code == 200
