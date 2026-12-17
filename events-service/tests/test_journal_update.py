"""Правка мероприятия пишется в журнал конкретными событиями."""

from __future__ import annotations

from src.app_logger import set_app_logger
from tests.conftest import DIRECTOR, HEAD
from tests.test_events_api import make_event


class RecordingLogger:
    def __init__(self) -> None:
        self.actions: list[dict] = []

    def action(self, **kwargs) -> None:
        self.actions.append(kwargs)

    def close(self) -> None:
        return None


def _record(event_id: int, logger: RecordingLogger) -> list[tuple[str, str]]:
    return [
        (item["action"], item["summary"])
        for item in logger.actions
        if item.get("entity_id") == event_id and item["action"] != "event_create"
    ]


def test_news_url_changes_are_their_own_events(client):
    logger = RecordingLogger()
    set_app_logger(logger)
    try:
        event_id = make_event(client).json()["id"]
        url = "https://mirea.ru/news/42"
        client.put(f"/events/{event_id}", json={"news_url": url}, headers=HEAD)
        client.put(f"/events/{event_id}", json={"news_url": url}, headers=HEAD)
        client.put(f"/events/{event_id}", json={"news_url": url + "/"}, headers=HEAD)
        client.put(f"/events/{event_id}", json={"news_url": ""}, headers=HEAD)
        assert _record(event_id, logger) == [
            ("event_news_update", f"Добавлена ссылка на новость: {url}"),
            ("event_news_update", f"Ссылка на новость изменена: {url}/"),
            ("event_news_update", "Ссылка на новость удалена"),
        ]
    finally:
        set_app_logger(None)


def test_other_fields_are_listed_by_name(client):
    logger = RecordingLogger()
    set_app_logger(logger)
    try:
        event_id = make_event(client).json()["id"]
        client.put(
            f"/events/{event_id}",
            json={"venue": "Актовый зал", "target_headcount": 80},
            headers=DIRECTOR,
        )
        assert _record(event_id, logger) == [
            ("event_update", "Изменено: целевая численность, место проведения"),
        ]
    finally:
        set_app_logger(None)
