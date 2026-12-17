"""Independent exact-file cleanup checks; cloud and DB are isolated fakes."""
import httpx
import pytest

from src.main import app
from tests.test_event_asset_deletion import cloud_fixture  # noqa: F401
from tests.test_internal_api import store


FOLDER = "НЭ/2026 Экскурсия"


def put(client, name, folder=FOLDER, owner="events", category="event"):
    response = store(client, name=name, content=b"fixture", category=category,
        folder=folder, owner_service=owner)
    assert response.status_code == 201, response.text
    return response.json()


def cleanup(client, scan, ids, folder=FOLDER, headers=None):
    return client.post("/internal/files/event-templates/cleanup-signed",
        json={"folder": folder, "scan_file_id": scan["id"], "file_ids": ids}, headers=headers)


def test_exact_word_ids_only_preserve_pdf_memo_news_and_folder(client, cloud_fixture):
    scan = put(client, "Подписанное.pdf")
    target = put(client, "Проект_распоряжения.docx")
    snapshot = put(client, "Отправлено_на_подписание.docx")
    memo = put(client, "Проект_СЗ.docx")
    news = put(client, "Новость.txt")
    other_pdf = put(client, "Приложение.pdf")
    response = cleanup(client, scan, [target["id"], snapshot["id"]])
    assert response.status_code == 200, response.text
    assert response.json() == {"files_deleted": 2}
    for item in [target, snapshot]:
        assert client.get(f"/internal/files/{item['id']}").status_code == 404
    for item in [scan, memo, news, other_pdf]:
        assert client.get(f"/internal/files/{item['id']}").status_code == 200
        assert "ИРИП/" + item["object_key"] in cloud_fixture.files
    assert "ИРИП/" + FOLDER in cloud_fixture.folders
    deletions = [path for method, path in cloud_fixture.calls if method == "DELETE"]
    assert len(deletions) == 2
    assert all(path.endswith(".docx") for path in deletions)
    assert cleanup(client, scan, [target["id"], snapshot["id"]]).json() == {"files_deleted": 0}


@pytest.mark.parametrize("name", ["Приложение.pdf", "Новость.txt", "Фото.jpg", "Скан.png"])
def test_non_word_in_id_list_rejects_whole_batch_before_deletion(client, cloud_fixture, name):
    scan = put(client, "Подписанное.pdf")
    valid = put(client, "Проект.docx")
    protected = put(client, name)
    assert cleanup(client, scan, [valid["id"], protected["id"]]).status_code == 502
    assert not any(method == "DELETE" for method, path in cloud_fixture.calls)
    assert client.get(f"/internal/files/{valid['id']}").status_code == 200


@pytest.mark.parametrize("folder,owner,category", [
    ("НЭ/2026 Другое мероприятие", "events", "event"),
    ("НЭ/2026 Экскурсия рядом", "events", "event"),
    (FOLDER, "sender", "event"),
    (FOLDER, "events", "general"),
])
def test_other_event_service_or_category_rejects_whole_batch(client, cloud_fixture, folder, owner, category):
    scan = put(client, "Подписанное.pdf")
    valid = put(client, "Проект.docx")
    foreign = put(client, "Чужой_проект.docx", folder, owner, category)
    assert cleanup(client, scan, [valid["id"], foreign["id"]]).status_code == 502
    assert not any(method == "DELETE" for method, path in cloud_fixture.calls)


@pytest.mark.parametrize('scan_category,word_category', [('event_official','event_official'),('event','event_official'),('event_official','event')])
def test_legacy_official_documents_in_exact_event_folder(client, cloud_fixture, scan_category, word_category):
    scan = put(client, 'Подписанное.pdf', category=scan_category)
    word = put(client, 'Проект.docx', category=word_category)
    response = cleanup(client, scan, [word['id']])
    assert response.status_code == 200, response.text
    assert response.json() == {'files_deleted': 1}
    assert client.get(f"/internal/files/{scan['id']}").status_code == 200
    assert client.get(f"/internal/files/{word['id']}").status_code == 404


def test_legacy_official_documents_in_shared_or_other_folder_stay_protected(client, cloud_fixture):
    scan = put(client, 'Подписанное.pdf', category='event_official')
    word = put(client, 'Проект.docx', folder='ЦАТ/2026 Другое', category='event_official')
    assert cleanup(client, scan, [word['id']]).status_code == 502
    assert not any(method == 'DELETE' for method, path in cloud_fixture.calls)


@pytest.mark.parametrize("scan_name", ["Сам_проект.docx", "Новость.txt"])
def test_signed_scan_evidence_must_be_scan_type(client, cloud_fixture, scan_name):
    scan = put(client, scan_name)
    target = put(client, "Проект.docx")
    assert cleanup(client, scan, [target["id"]]).status_code == 502
    assert not any(method == "DELETE" for method, path in cloud_fixture.calls)


def test_scan_from_another_event_cannot_authorize_deletion(client, cloud_fixture):
    scan = put(client, "Подписанное.pdf", "ИП/2026 Чужое")
    target = put(client, "Проект.docx")
    assert cleanup(client, scan, [target["id"]]).status_code == 502
    assert not any(method == "DELETE" for method, path in cloud_fixture.calls)


def test_scan_cannot_be_in_cleanup_list(client, cloud_fixture):
    scan = put(client, "Подписанное.pdf")
    target = put(client, "Проект.docx")
    assert cleanup(client, scan, [target["id"], scan["id"]]).status_code == 502
    assert not any(method == "DELETE" for method, path in cloud_fixture.calls)


@pytest.mark.parametrize("code", [423, 503])
def test_partial_cloud_failure_preserves_registry_then_retry_finishes(client, cloud_fixture, code):
    scan = put(client, "Подписанное.pdf")
    first = put(client, "Первый.docx")
    second = put(client, "Второй.docx")
    dav = cloud_fixture
    deletes = 0
    def blocked(request):
        nonlocal deletes
        if request.method == "DELETE":
            deletes += 1
            if deletes == 2:
                return httpx.Response(code)
        return dav.handler(request)
    app.state.nextcloud_storage._client = httpx.AsyncClient(transport=httpx.MockTransport(blocked))
    response = cleanup(client, scan, [first["id"], second["id"]])
    assert response.status_code == 502, response.text
    assert "повторена" in response.text
    assert client.get(f"/internal/files/{first['id']}").status_code == 200
    assert client.get(f"/internal/files/{second['id']}").status_code == 200
    assert "ИРИП/" + first["object_key"] not in dav.files
    assert "ИРИП/" + second["object_key"] in dav.files
    app.state.nextcloud_storage._client = httpx.AsyncClient(transport=httpx.MockTransport(dav.handler))
    response = cleanup(client, scan, [first["id"], second["id"]])
    assert response.status_code == 200, response.text
    assert response.json() == {"files_deleted": 2}
    assert client.get(f"/internal/files/{scan['id']}").status_code == 200
    assert "ИРИП/" + scan["object_key"] in dav.files
    assert "ИРИП/" + FOLDER in dav.folders


@pytest.mark.parametrize("folder", ["НЭ", "../НЭ/2026 Тест", "/НЭ/2026 Тест", "НЭ/2026 Тест/подпапка", "НЭ/2026 Тест/"])
def test_invalid_folder_rejected_before_io(client, cloud_fixture, folder):
    response = cleanup(client, {"id": 999}, [], folder)
    assert response.status_code == 502
    assert not cloud_fixture.calls


def test_cleanup_requires_internal_token(client, monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "independent-test-token")
    assert cleanup(client, {"id": 99}, [12]).status_code == 403
