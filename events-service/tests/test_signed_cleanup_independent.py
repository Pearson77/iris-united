"""Independent lifecycle checks after a committed signed scan."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as Obj

import pytest
from sqlalchemy import select

from src.config import get_settings
from src.db.models import Event, EventDocument, EventIntegrationJob
from src.main import app
from src.services.event_templates import cleanup_signed_templates, ensure_event_templates, sync_memo_requisites
from src.services.files_client import FilesServiceError
from src.services.integration_jobs import IntegrationWorker, queue_integration
from tests.conftest import HEAD
from tests.test_document_workflow_v2 import event_fixture, prepare
from tests.test_documents import make_pdf
from tests.test_events_api import make_event


METADATA = {"directive": {"file_id": 11, "version": 2},
    "archived_directive_9": {"file_id": 9, "version": 1},
    "memo": {"file_id": 12, "version": 2},
    "archived_memo_8": {"file_id": 8, "version": 1}}


class Session:
    def __init__(self): self.deleted = []
    async def delete(self, row): self.deleted.append(row)


class Files:
    def __init__(self): self.calls = []; self.fail = False; self.uploads = []
    async def cleanup_signed_projects(self, folder, scan, ids):
        self.calls.append((folder, scan, ids))
        if self.fail:
            raise FilesServiceError("423: editor locked")
    async def upload(self, **values):
        self.uploads.append(values)
        return {"id": 100 + len(self.uploads)}


def fixture(**values):
    return event_fixture(**({"id": 1, "status": "planned", "templates_json": json.dumps(METADATA),
        "cloud_folder_path": "НЭ/2026 Экскурсия", "created_by_profile_id": 185,
        "subdivision_id": 15, "subdivisions": [], "documents": []} | values))


@pytest.mark.asyncio
@pytest.mark.parametrize("order_type", ["directive", "decree"])
async def test_signed_order_retires_only_order_projects_and_word_snapshots(order_type):
    word = Obj(kind="order_draft", file_id=21, file_name="Snapshot.DOCX")
    legacy = Obj(kind="order_draft", file_id=22, file_name="Legacy.doc")
    preserved_pdf = Obj(kind="order_draft", file_id=23, file_name="Reference.pdf")
    scan = Obj(id=51, file_id=99, kind="order", order_type=order_type)
    event = fixture(latest_documents={"order": scan}, documents=[word, legacy, preserved_pdf, scan])
    session, files = Session(), Files()
    await cleanup_signed_templates(session, event, files)
    assert files.calls == [(event.cloud_folder_path, 99, [9, 11, 21, 22])]
    metadata = json.loads(event.templates_json)
    assert metadata["directive"]["retired"] is True
    assert metadata["directive"]["signed_document_id"] == 51
    assert "archived_directive_9" not in metadata
    assert metadata["memo"] == METADATA["memo"]
    assert metadata["archived_memo_8"] == METADATA["archived_memo_8"]
    assert session.deleted == [word, legacy]


@pytest.mark.asyncio
async def test_signed_memo_retires_only_memo_and_preserves_other_materials():
    scan = Obj(id=52, file_id=100, kind="memo")
    draft = Obj(kind="order_draft", file_id=21, file_name="Snapshot.docx")
    event = fixture(latest_documents={"memo": scan}, documents=[draft, scan])
    session, files = Session(), Files()
    await cleanup_signed_templates(session, event, files)
    assert files.calls == [(event.cloud_folder_path, 100, [8, 12])]
    metadata = json.loads(event.templates_json)
    assert metadata["memo"]["retired"] is True
    assert metadata["directive"] == METADATA["directive"]
    assert metadata["archived_directive_9"] == METADATA["archived_directive_9"]
    assert not session.deleted


@pytest.mark.asyncio
async def test_failed_cloud_cleanup_keeps_metadata_and_document_rows():
    word = Obj(kind="order_draft", file_id=21, file_name="Snapshot.docx")
    event = fixture(latest_documents={"order": Obj(id=51, file_id=99)}, documents=[word])
    session, files = Session(), Files()
    files.fail = True
    before = event.templates_json
    with pytest.raises(FilesServiceError):
        await cleanup_signed_templates(session, event, files)
    assert event.templates_json == before
    assert not session.deleted
    files.fail = False
    await cleanup_signed_templates(session, event, files)
    assert json.loads(event.templates_json)["directive"]["retired"] is True
    assert session.deleted == [word]


@pytest.mark.asyncio
@pytest.mark.parametrize("scan", [None, Obj(id=7, file_id=None)])
async def test_no_successfully_stored_scan_means_no_cleanup(scan):
    event = fixture(latest_documents={"order": scan} if scan else {})
    session, files = Session(), Files()
    before = event.templates_json
    await cleanup_signed_templates(session, event, files)
    assert event.templates_json == before
    assert not files.calls and not session.deleted


@pytest.mark.asyncio
async def test_already_signed_templates_are_not_recreated_or_resynchronized():
    event = fixture(latest_documents={"order": Obj(id=51, file_id=99), "memo": Obj(id=52, file_id=100)})
    files = Files()
    await cleanup_signed_templates(Session(), event, files)
    retired = event.templates_json
    await ensure_event_templates(event, files, None, upgrade_legacy=True)
    await sync_memo_requisites(event, files)  # Files has no editor API: any call fails.
    assert not files.uploads
    assert event.templates_json == retired


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "values", [{"status": "cancelled"}, {"status": "held", "review_status": "accepted"}]
)
async def test_closed_events_do_not_get_new_templates(values):
    # Отменённое мероприятие и мероприятие с принятым отчётом шаблоны не получают.
    event = fixture(templates_json="{}", **values)
    files = Files()
    await ensure_event_templates(event, files, None, upgrade_legacy=True)
    assert not files.uploads
    assert event.templates_json == "{}"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["held", "materials_pending", "ready", "accepted"])
async def test_unaccepted_nonplanned_events_still_get_templates(status):
    # Пока отчёт не принят, проекты документов догоняют и проведённые мероприятия.
    event = fixture(status=status, templates_json="{}")
    files = Files()
    await ensure_event_templates(event, files, None, upgrade_legacy=True)
    assert files.uploads


@pytest.mark.asyncio
async def test_planned_backfill_only_creates_missing_unsigned_kind():
    event = fixture(templates_json="{}", latest_documents={"order": Obj(id=51, file_id=99, has_requisites=False)})
    files = Files()
    await ensure_event_templates(event, files, None, upgrade_legacy=True)
    assert [u["filename"] for u in files.uploads] == ["Проект_служебной_записки.docx"]
    await ensure_event_templates(event, files, None, upgrade_legacy=True)
    assert len(files.uploads) == 1


@pytest.mark.parametrize("order_type", ["directive", "decree"])
def test_successful_scan_upload_queues_cleanup_for_both_order_types(client, files, monkeypatch, order_type):
    event_id, event = prepare(client, files, monkeypatch)
    response = client.post(f"/events/{event_id}/documents", headers=HEAD,
        data={"kind": "order", "order_type": order_type},
        files={"file": ("signed.pdf", make_pdf(), "application/pdf")})
    assert response.status_code == 201, response.text
    async def jobs():
        async with app.state.database.session(readonly=True) as session:
            return [json.loads(j.payload_json) for j in await session.scalars(select(EventIntegrationJob))]
    queued = [j for j in client.portal.call(jobs) if j["kind"] == "order"]
    assert len(queued) == 1 and queued[0]["cleanup_templates"] and queued[0]["update_memo"]
    stored = response.json()["event"]["documents"][0]
    assert files.files[stored["file_id"]]["folder"] == files.folders[0]


def test_failed_scan_upload_never_queues_cleanup_or_removes_drafts(client, files, monkeypatch):
    event_id, event = prepare(client, files, monkeypatch)
    before = event["templates"]
    original = files.upload
    async def fail_scan(**values):
        if values["filename"] == "signed.pdf":
            raise FilesServiceError("upload failed")
        return await original(**values)
    files.upload = fail_scan
    response = client.post(f"/events/{event_id}/documents", headers=HEAD,
        data={"kind": "order", "order_type": "directive"},
        files={"file": ("signed.pdf", make_pdf(), "application/pdf")})
    assert response.status_code == 502
    after = client.get(f"/events/{event_id}", headers=HEAD).json()
    assert after["templates"] == before
    assert not any(d["kind"] == "order" for d in after["documents"])
    async def jobs():
        async with app.state.database.session(readonly=True) as session:
            return [json.loads(j.payload_json) for j in await session.scalars(select(EventIntegrationJob))]
    assert not any(j["cleanup_templates"] for j in client.portal.call(jobs))


def test_worker_persists_retry_then_retirement_and_following_generate_does_not_restore_word(client, files, users):
    event_id = make_event(client).json()["id"]
    initial = {"directive": {"file_id": 11, "version": 2}, "memo": {"file_id": 12, "version": 2}}
    async def enqueue():
        async with app.state.database.session() as session:
            event = await session.get(Event, event_id)
            event.subdivision_short_name = "НЭ"
            event.cloud_folder_path = "НЭ/2026 Экскурсия"
            event.templates_json = json.dumps(initial)
            event.documents.append(EventDocument(kind="order", order_type="decree", file_id=99,
                file_name="Подписанное.pdf", content_type="application/pdf"))
            queue_integration(session, event, kind="order", cleanup_templates=True)
    client.portal.call(enqueue)
    calls = []
    async def retire(folder, scan, ids):
        calls.append((folder, scan, ids))
        if len(calls) == 1:
            raise FilesServiceError("423 locked")
    files.cleanup_signed_projects = retire
    worker = IntegrationWorker(app.state.database, Obj(cloud_folders_enabled=True, notify_profile_id=0), files, users)
    assert client.portal.call(worker.tick)
    async def retry():
        async with app.state.database.session() as session:
            event = await session.get(Event, event_id)
            job = await session.scalar(select(EventIntegrationJob))
            assert job.done_at is None and job.attempts == 1
            assert json.loads(event.templates_json) == initial
            job.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    client.portal.call(retry)
    assert client.portal.call(worker.tick)
    async def next_generation():
        async with app.state.database.session() as session:
            event = await session.get(Event, event_id)
            job = await session.scalar(select(EventIntegrationJob))
            assert job.done_at is not None
            assert json.loads(event.templates_json)["directive"]["retired"]
            queue_integration(session, event, kind="sync", generate_templates=True)
    client.portal.call(next_generation)
    assert client.portal.call(worker.tick)
    assert calls == [("НЭ/2026 Экскурсия", 99, [11])] * 2
    assert not files.files
