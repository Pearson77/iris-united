import httpx
import pytest
from src.repositories.nextcloud_storage import NextCloudStorage, NextCloudConflict, NextCloudError


def storage(handler):
    return NextCloudStorage(base_url="https://cloud.mirea.ru", username="owner", app_password="test",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


@pytest.mark.asyncio
async def test_editor_reuses_existing_folder_share_without_creating_access():
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(207, content=b'<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"><d:response><d:propstat><d:prop><oc:fileid>34199291</oc:fileid></d:prop></d:propstat></d:response></d:multistatus>')
    cloud = storage(handler)
    result = await cloud.editor_link("NE/project.docx", "https://cloud.mirea.ru/index.php/s/EXISTING")
    assert result == "https://cloud.mirea.ru/index.php/apps/onlyoffice/s/EXISTING?fileId=34199291"
    assert len(calls) == 1 and calls[0].method == "PROPFIND"
    with pytest.raises(NextCloudError):
        await cloud.editor_link("NE/project.docx", "https://other.example/s/TOKEN")
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_read_and_conditional_write_use_the_same_exact_etag():
    calls = []
    def handler(request):
        calls.append(request)
        if request.method == "GET":
            return httpx.Response(200, content=b"current", headers={"etag": '"original"'})
        assert request.headers["If-Match"] == '"original"'
        return httpx.Response(204)
    cloud = storage(handler)
    data, etag = await cloud.read_version("NE/project.docx")
    assert data == b"current"
    await cloud.replace_version("NE/project.docx", b"updated", "word/docx", etag)
    assert calls[-1].content == b"updated"
    assert calls[-1].url == calls[0].url


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [409, 412, 423])
async def test_concurrent_or_locked_template_does_not_overwrite_a_newer_edit(code):
    cloud = storage(lambda request: httpx.Response(code))
    with pytest.raises(NextCloudConflict):
        await cloud.replace_version("NE/project.docx", b"updated", "word/docx", '"old"')
    with pytest.raises(NextCloudConflict):
        await cloud.replace_version("NE/project.docx", b"updated", "word/docx", "*")


@pytest.mark.asyncio
async def test_missing_etag_refuses_unsafe_automatic_changes():
    cloud = storage(lambda request: httpx.Response(200, content=b"current"))
    with pytest.raises(NextCloudError, match="версию"):
        await cloud.read_version("NE/project.docx")
