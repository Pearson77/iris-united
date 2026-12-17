from __future__ import annotations

import hashlib

from tests.conftest import MANAGER, OTHER_STAFF, STAFF, upload


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_upload_stores_object_and_metadata(client, storage):
    response = upload(client, content=b"payload", name="отчёт.txt")
    assert response.status_code == 201
    body = response.json()
    assert body["original_filename"] == "отчёт.txt"
    assert body["size_bytes"] == len(b"payload")
    assert body["checksum_sha256"] == hashlib.sha256(b"payload").hexdigest()
    assert body["category"] == "general"
    assert body["owner_profile_id"] == 1

    assert storage.objects[body["object_key"]][0] == b"payload"


def test_upload_requires_identity(client):
    assert upload(client, headers={}).status_code == 401


def test_upload_rejects_unknown_category_and_empty_file(client):
    assert upload(client, category="nonsense").status_code == 400
    assert upload(client, content=b"").status_code == 400


def test_download_streams_content_with_etag(client):
    created = upload(client, content=b"streamed bytes").json()
    response = client.get(f"/files/{created['id']}/content", headers=MANAGER)
    assert response.status_code == 200
    assert response.content == b"streamed bytes"
    assert response.headers["etag"].strip('"') == created["checksum_sha256"]
    assert response.headers["content-disposition"].startswith("attachment")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, no-store"
    attachment = client.get(
        f"/files/{created['id']}/content?download=1", headers=MANAGER
    )
    assert attachment.headers["content-disposition"].startswith("attachment")


def test_cyrillic_filename_survives_content_disposition(client):
    created = upload(client, name="справка.pdf").json()
    response = client.get(f"/files/{created['id']}/content", headers=MANAGER)
    assert "filename*=UTF-8''" in response.headers["content-disposition"]


def test_only_passive_images_are_rendered_inline(client):
    image = upload(
        client, name="photo.png", content=b"png", content_type="image/png"
    ).json()
    html = upload(
        client,
        name="payload.html",
        content=b"<script>alert(1)</script>",
        content_type="text/html",
    ).json()
    svg = upload(
        client,
        name="payload.svg",
        content=b"<svg onload='alert(1)'></svg>",
        content_type="image/svg+xml",
    ).json()

    assert client.get(
        f"/files/{image['id']}/content", headers=MANAGER
    ).headers["content-disposition"].startswith("inline")
    for file_id in (html["id"], svg["id"]):
        response = client.get(f"/files/{file_id}/content", headers=MANAGER)
        assert response.headers["content-disposition"].startswith("attachment")
        assert response.headers["x-content-type-options"] == "nosniff"


def test_owner_may_read_own_file_and_stranger_may_not(client):
    created = upload(client, headers=STAFF).json()
    assert client.get(f"/files/{created['id']}", headers=STAFF).status_code == 200
    assert client.get(f"/files/{created['id']}", headers=OTHER_STAFF).status_code == 403
    assert (
        client.get(f"/files/{created['id']}/content", headers=OTHER_STAFF).status_code
        == 403
    )
    assert (
        client.delete(f"/files/{created['id']}", headers=OTHER_STAFF).status_code == 403
    )

    assert client.get(f"/files/{created['id']}", headers=MANAGER).status_code == 200


def test_listing_without_files_manage_is_forced_to_own_uploads(client):
    upload(client, headers=STAFF, name="mine.txt")
    upload(client, headers=OTHER_STAFF, name="theirs.txt")

    scoped = client.get("/files?owner_profile_id=3", headers=STAFF).json()
    assert [item["original_filename"] for item in scoped["items"]] == ["mine.txt"]
    assert scoped["total"] == 1

    everything = client.get("/files", headers=MANAGER).json()
    assert everything["total"] == 2


def test_list_filters_by_category_and_query(client):
    upload(client, name="avatar.png", category="avatar", content_type="image/png")
    upload(client, name="report.txt")

    by_category = client.get("/files?category=avatar", headers=MANAGER).json()
    assert [item["original_filename"] for item in by_category["items"]] == [
        "avatar.png"
    ]
    by_query = client.get("/files?q=repo", headers=MANAGER).json()
    assert [item["original_filename"] for item in by_query["items"]] == ["report.txt"]


def test_list_cursor_avoids_offset_and_exact_count(client):
    for name in ("one.txt", "two.txt", "three.txt"):
        upload(client, name=name)

    first = client.get("/files", params={"limit": 2}, headers=MANAGER).json()
    cursor = first["next_cursor"]
    second = client.get(
        "/files",
        params={
            "limit": 2,
            "offset": 999,
            "cursor_created_at": cursor["created_at"],
            "cursor_id": cursor["id"],
        },
        headers=MANAGER,
    ).json()

    assert first["total"] == 3
    assert second["total"] is None
    assert len(first["items"]) == 2
    assert [item["original_filename"] for item in second["items"]] == ["one.txt"]


def test_rename_keeps_the_object_untouched(client, storage):
    created = upload(client).json()
    renamed = client.put(
        f"/files/{created['id']}",
        json={"original_filename": "renamed.txt"},
        headers=MANAGER,
    ).json()
    assert renamed["original_filename"] == "renamed.txt"
    assert renamed["object_key"] == created["object_key"]
    assert storage.deleted == []


def test_replace_content_writes_new_key_and_drops_the_old_object(client, storage):
    created = upload(client, content=b"v1").json()
    response = client.put(
        f"/files/{created['id']}/content",
        files={"file": ("v2.txt", b"version two", "text/plain")},
        headers=MANAGER,
    )
    assert response.status_code == 200
    updated = response.json()
    assert updated["object_key"] != created["object_key"]
    assert updated["size_bytes"] == len(b"version two")
    assert created["object_key"] in storage.deleted
    assert created["object_key"] not in storage.objects
    assert storage.objects[updated["object_key"]][0] == b"version two"


def test_delete_removes_row_and_object(client, storage):
    created = upload(client).json()
    assert client.delete(f"/files/{created['id']}", headers=MANAGER).json() == {
        "status": "deleted"
    }
    assert created["object_key"] not in storage.objects
    assert client.get(f"/files/{created['id']}", headers=MANAGER).status_code == 404
