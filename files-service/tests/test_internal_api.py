from __future__ import annotations

from tests.conftest import MANAGER


def test_cloud_file_download_uses_webdav_instead_of_s3(client,storage,monkeypatch):
    import httpx
    from src.main import app
    from src.repositories.nextcloud_storage import NextCloudStorage
    from tests.test_nextcloud_storage import FakeDav
    dav=FakeDav()
    app.state.nextcloud_storage=NextCloudStorage(base_url='https://cloud.mirea.ru',username='zuev',app_password='test',
        client=httpx.AsyncClient(transport=httpx.MockTransport(dav.handler)))
    monkeypatch.setenv('FILES_NEXTCLOUD_CATEGORIES','event')
    response=store(client,name='order.pdf',content=b'%PDF-cloud',category='event',folder='ЦАТ/2609 Тест')
    assert response.status_code==201,response.text
    metadata=response.json()
    result=client.get(f"/internal/files/{metadata['id']}/content")
    assert result.status_code==200 and result.content==b'%PDF-cloud'
    assert not storage.objects


def store(client, *, name="attachment.png", content=b"binary", **fields):
    data = {"owner_service": "sender", **fields}
    return client.post(
        "/internal/files", files={"file": (name, content, "image/png")}, data=data
    )


def test_internal_token_is_enforced_when_configured(client, monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "s3cret")
    assert store(client).status_code == 403
    response = client.post(
        "/internal/files",
        files={"file": ("a.png", b"x", "image/png")},
        headers={"X-Internal-Token": "s3cret"},
    )
    assert response.status_code == 201


def test_store_download_and_delete_round_trip(client, storage):
    created = store(client, content=b"attachment bytes").json()
    assert created["owner_service"] == "sender"
    assert storage.objects[created["object_key"]][0] == b"attachment bytes"

    assert client.get(f"/internal/files/{created['id']}").json()["id"] == created["id"]
    content = client.get(f"/internal/files/{created['id']}/content")
    assert content.content == b"attachment bytes"

    assert client.delete(f"/internal/files/{created['id']}").json() == {
        "status": "deleted"
    }
    assert created["object_key"] not in storage.objects


def test_prefix_preserves_the_historical_broadcast_layout(client):
    created = store(client, category="broadcast", prefix="broadcasts/42").json()
    assert created["object_key"].startswith("broadcasts/42/")
    assert created["category"] == "broadcast"


def test_register_adopts_an_existing_object_and_is_idempotent(client, storage):

    storage.objects["broadcasts/7/legacy.png"] = (b"legacy", "image/png")
    payload = {
        "object_key": "broadcasts/7/legacy.png",
        "original_filename": "legacy.png",
        "content_type": "image/png",
        "size_bytes": 6,
        "category": "broadcast",
        "owner_service": "sender",
    }
    first = client.post("/internal/files/register", json=payload).json()
    second = client.post("/internal/files/register", json=payload).json()
    assert first["id"] == second["id"]
    assert client.get(f"/internal/files/{first['id']}/content").content == b"legacy"


def test_copy_duplicates_server_side(client, storage):
    created = store(client, content=b"original").json()
    copied = client.post(f"/internal/files/{created['id']}/copy").json()
    assert copied["id"] != created["id"]
    assert copied["object_key"] != created["object_key"]
    assert storage.copies == [(created["object_key"], copied["object_key"])]
    assert client.get(f"/internal/files/{copied['id']}/content").content == b"original"


def test_replace_content_through_internal_api(client, storage):
    created = store(client, content=b"old").json()
    updated = client.put(
        f"/internal/files/{created['id']}/content",
        files={"file": ("new.png", b"new", "image/png")},
    ).json()
    assert updated["object_key"] != created["object_key"]
    assert created["object_key"] in storage.deleted


def test_internal_routes_are_separate_from_the_public_crud(client):
    created = store(client).json()
    assert created["owner_profile_id"] is None
    assert client.get(f"/files/{created['id']}", headers=MANAGER).status_code == 200
    assert (
        client.get(
            f"/files/{created['id']}",
            headers={"X-User-Id": "9", "X-User-Permissions": "accounts.manage.self"},
        ).status_code
        == 403
    )


def test_missing_file_is_404(client):
    assert client.get("/internal/files/999").status_code == 404
    assert client.get("/internal/files/999/content").status_code == 404
    assert client.post("/internal/files/999/copy").status_code == 404


def test_event_documents_go_to_s3_under_the_event_folder(client, storage):
    # NextCloud выключен по умолчанию: документы мероприятий — в нашем S3, а
    # папка мероприятия становится префиксом ключа.
    created = store(
        client,
        name="order.pdf",
        content=b"%PDF",
        category="event",
        folder="2026-2027/cat/0001-kruglyy-stol",
    ).json()
    assert created["backend"] == "s3"
    assert created["external_url"] == ""
    assert created["object_key"].startswith("event/2026-2027/cat/0001-kruglyy-stol/")
    assert storage.objects[created["object_key"]][0] == b"%PDF"
    assert client.get(f"/internal/files/{created['id']}/content").content == b"%PDF"


def test_cloud_folders_are_refused_while_nextcloud_is_off(client):
    response = client.post(
        "/internal/files/folders", json={"category": "event", "folder": "2026-2027/cat"}
    )
    assert response.status_code == 400
