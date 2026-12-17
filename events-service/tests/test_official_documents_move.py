"""Перенос загруженных раньше СЗ и распоряжений из S3 в облако."""

from __future__ import annotations

import asyncio

import pytest

from src.config import get_settings
from src.core.database import Database
from src.services import official_documents_move as move

from tests.conftest import DIRECTOR
from tests.test_documents import PDF, held_event, upload


def _run(**kwargs):
    async def go():
        database = Database(get_settings().database_url)
        try:
            async with database.session() as session:
                return await move.run(
                    session, kwargs.pop("files"), get_settings(), **kwargs
                )
        finally:
            await database.dispose()

    return asyncio.run(go())


def _legacy_event(client, monkeypatch):
    """Мероприятие с документами, загруженными ещё в S3."""
    monkeypatch.setenv("EVENTS_CLOUD_DOCUMENTS_ENABLED", "false")
    event_id = held_event(client)
    upload(client, event_id, "memo", name="sz.pdf")
    upload(client, event_id, "order", name="rasp.pdf")
    upload(client, event_id, "other", name="foto.pdf")
    monkeypatch.setenv("EVENTS_CLOUD_DOCUMENTS_ENABLED", "true")
    return event_id


def test_a_dry_run_only_lists_memos_and_orders(client, files, monkeypatch):
    _legacy_event(client, monkeypatch)
    results = _run(files=files, apply=False)
    assert sorted(item.kind for item in results) == ["memo", "order"]
    assert len(files.files) == 3


def test_memos_and_orders_move_and_the_export_links_to_the_cloud(
    client, files, monkeypatch
):
    event_id = _legacy_event(client, monkeypatch)
    files.cloud_categories = {"event_official"}
    old_ids = set(files.files)

    results = _run(files=files, apply=True)
    assert all(item.cloud_url.startswith("https://cloud.mirea.ru/") for item in results)
    moved = [f for f in files.files.values() if f["category"] == "event_official"]
    assert sorted(f["folder"] for f in moved) == ["Распоряжения", "Слежубные_Записки"]
    # Прежние файлы остаются, пока не попросили --delete-old.
    assert old_ids <= set(files.files)
    assert files.contents[moved[0]["id"]] == PDF

    rows = client.get("/reports/participation", headers=DIRECTOR).json()["items"]
    documents = client.get(f"/events/{event_id}", headers=DIRECTOR).json()["documents"]
    memo = next(d for d in documents if d["kind"] == "memo")
    assert memo["cloud_url"].startswith("https://cloud.mirea.ru/")
    assert all(row["memo_url"] == memo["cloud_url"] for row in rows)

    # Повторный прогон ничего не находит.
    assert _run(files=files, apply=False) == []


def test_old_files_are_deleted_on_request(client, files, monkeypatch):
    _legacy_event(client, monkeypatch)
    files.cloud_categories = {"event_official"}
    _run(files=files, apply=True, delete_old=True)
    assert len(files.deleted) == 2


def test_it_stops_when_files_service_keeps_them_in_s3(client, files, monkeypatch):
    _legacy_event(client, monkeypatch)
    with pytest.raises(move.MoveAborted):
        _run(files=files, apply=True)
    # Копия, которую успели положить в S3, убрана, документы не тронуты.
    assert len(files.deleted) == 1
    assert len(_run(files=files, apply=False)) == 2
