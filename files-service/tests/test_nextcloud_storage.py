"""Бэкенд NextCloud: WebDAV и публичные ссылки.

Настоящего cloud.mirea.ru здесь нет и не нужно: проверяется, какие запросы
сервис шлёт и как понимает ответы. Именно это и ломается при обновлении чужого
облака, а не наша арифметика.
"""

from __future__ import annotations

import json

import httpx
import pytest

from src.repositories.nextcloud_storage import (
    NextCloudError,
    NextCloudStorage,
    sanitize_path,
)


class FakeDav:
    """Минимальный WebDAV: помнит папки, файлы и все запросы."""

    def __init__(self) -> None:
        self.folders: set[str] = set()
        self.files: dict[str, bytes] = {}
        self.calls: list[tuple[str, str]] = []
        self.share_status = 200
        self.auth: tuple[str, str] | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append((request.method, path))
        if request.headers.get("authorization"):
            self.auth = ("basic", request.headers["authorization"])

        if path.startswith("/ocs/"):
            if self.share_status >= 300:
                return httpx.Response(self.share_status, text="nope")
            return httpx.Response(
                200,
                json={
                    "ocs": {
                        "meta": {"status": "ok"},
                        "data": {"url": "https://cloud.mirea.ru/s/TOKEN"},
                    }
                },
            )

        key = path
        for prefix in ("/remote.php/dav/files/zuev/", "/public.php/webdav/"):
            if path.startswith(prefix):
                key = path[len(prefix):]
        if request.method == "MKCOL":
            if key in self.folders:
                return httpx.Response(405)
            self.folders.add(key)
            return httpx.Response(201)
        if request.method == "PUT":
            created = key not in self.files
            if not created and request.headers.get('If-None-Match') == '*':
                return httpx.Response(412)
            self.files[key] = request.content
            return httpx.Response(201 if created else 204)
        if request.method == "PROPFIND":
            return httpx.Response(207 if key in self.folders or key in self.files else 404)
        if request.method == "DELETE":
            if key in self.folders:
                self.folders = {p for p in self.folders if p != key and not p.startswith(key+'/')}
                self.files = {p:content for p,content in self.files.items() if not p.startswith(key+'/')}
                return httpx.Response(204)
            if key in self.files:
                del self.files[key]
                return httpx.Response(204)
            return httpx.Response(404)
        if request.method == "GET":
            if key in self.files:
                return httpx.Response(200, content=self.files[key])
            return httpx.Response(404)
        return httpx.Response(501)


@pytest.fixture
def dav():
    return FakeDav()


@pytest.fixture
def cloud(dav):
    client = httpx.AsyncClient(transport=httpx.MockTransport(dav.handler))
    return NextCloudStorage(
        base_url="https://cloud.mirea.ru",
        username="zuev",
        app_password="app-password",
        root_path="IRIS/Meropriyatiya",
        client=client,
    )


class TestPaths:
    def test_traversal_segments_are_dropped(self):
        # Имя папки приходит из названия мероприятия, то есть от человека.
        assert sanitize_path("a/../../etc/passwd") == "a/etc/passwd"
        assert sanitize_path("./x/.") == "x"

    def test_control_characters_are_dropped(self):
        assert sanitize_path("nor\x00mal/ok") == "ok"

    def test_root_prefixes_every_path(self, cloud):
        assert cloud.full_path("2026-2027/cat/0001-x") == (
            "IRIS/Meropriyatiya/2026-2027/cat/0001-x"
        )


class TestFolders:
    @pytest.mark.asyncio
    async def test_intermediate_folders_are_created_top_down(self, cloud, dav):
        # WebDAV не умеет mkdir -p: MKCOL создаёт ровно один уровень.
        await cloud.ensure_folder("2026-2027/cat/0001-kruglyy-stol")
        mkcols = [path for method, path in dav.calls if method == "MKCOL"]
        assert len(mkcols) == 3

    @pytest.mark.asyncio
    async def test_an_existing_folder_is_not_an_error(self, cloud, dav):
        await cloud.ensure_folder("2026-2027/cat")
        # Вторая папка ниже той же ветки: верхние уровни уже есть и отвечают 405.
        await cloud.ensure_folder("2026-2027/cat/0002-ekskursiya")
        assert "IRIS/Meropriyatiya/2026-2027/cat/0002-ekskursiya" in dav.folders

    @pytest.mark.asyncio
    async def test_known_folders_are_not_recreated(self, cloud, dav):
        await cloud.ensure_folder("2026-2027/cat")
        before = len([m for m, _ in dav.calls if m == "MKCOL"])
        await cloud.ensure_folder("2026-2027/cat")
        after = len([m for m, _ in dav.calls if m == "MKCOL"])
        assert before == after


class TestUpload:
    @pytest.mark.asyncio
    async def test_concurrent_same_name_uploads_preserve_both_versions(self):
        import asyncio
        saved = {}
        arrived = asyncio.Event()
        first_attempts = 0
        async def handle(request):
            nonlocal first_attempts
            if request.method == 'MKCOL':
                return httpx.Response(201)
            if request.method == 'PUT':
                if request.url.path.endswith('/order.pdf'):
                    first_attempts += 1
                    if first_attempts == 2:
                        arrived.set()
                    await arrived.wait()
                assert request.headers.get('If-None-Match') == '*'
                if request.url.path in saved:
                    return httpx.Response(412)
                saved[request.url.path] = request.content
                return httpx.Response(201)
            return httpx.Response(500)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            cloud = NextCloudStorage(base_url='https://cloud.mirea.ru',username='zuev',app_password='test',client=http)
            paths = await asyncio.gather(*(cloud.upload(folder='event',filename='order.pdf',content=content,keep_existing=True) for content in (b'first',b'second')))
        assert len(set(paths)) == 2
        assert set(saved.values()) == {b'first',b'second'}

    @pytest.mark.asyncio
    async def test_a_file_lands_inside_its_event_folder(self, cloud, dav):
        path = await cloud.upload(
            folder="2026-2027/cat/0001-x",
            filename="sluzhebnaya-zapiska.pdf",
            content=b"%PDF-1.4",
            content_type="application/pdf",
        )
        assert path.endswith("0001-x/sluzhebnaya-zapiska.pdf")
        assert dav.files["IRIS/Meropriyatiya/" + path.split("IRIS/Meropriyatiya/")[-1]]

    @pytest.mark.asyncio
    async def test_reupload_overwrites_instead_of_duplicating(self, cloud, dav):
        for _ in range(2):
            await cloud.upload(
                folder="2026-2027/cat/0001-x",
                filename="order.pdf",
                content=b"data",
            )
        assert len(dav.files) == 1

    @pytest.mark.asyncio
    async def test_a_silent_cloud_raises_instead_of_pretending(self, dav):
        def dead(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route to host")

        cloud = NextCloudStorage(
            base_url="https://cloud.mirea.ru",
            username="zuev",
            app_password="secret",
            client=httpx.AsyncClient(transport=httpx.MockTransport(dead)),
        )
        with pytest.raises(NextCloudError):
            await cloud.upload(folder="a", filename="b.pdf", content=b"x")


class TestShares:
    @pytest.mark.asyncio
    async def test_a_public_link_is_requested_through_the_ocs_api(self, cloud, dav):
        link = await cloud.public_link("2026-2027/cat/0001-x/order.pdf")
        assert link == "https://cloud.mirea.ru/s/TOKEN"
        assert any(path.startswith("/ocs/") for _, path in dav.calls)

    @pytest.mark.asyncio
    async def test_a_refused_share_does_not_undo_the_upload(self, cloud, dav):
        # Файл уже в облаке. Отказ шаринга — повод показать документ без кнопки
        # «открыть», а не повод потерять загрузку.
        dav.share_status = 403
        assert await cloud.public_link("a/b.pdf") == ""

    @pytest.mark.asyncio
    async def test_sharing_can_be_switched_off_entirely(self, dav):
        cloud = NextCloudStorage(
            base_url="https://cloud.mirea.ru",
            username="zuev",
            app_password="secret",
            public_share=False,
            client=httpx.AsyncClient(transport=httpx.MockTransport(dav.handler)),
        )
        assert await cloud.public_link("a/b.pdf") == ""
        assert not any(path.startswith("/ocs/") for _, path in dav.calls)


class TestDelete:
    @pytest.mark.asyncio
    async def test_deleting_a_missing_file_is_not_an_error(self, cloud):
        # Файл могли убрать руками прямо из облака.
        await cloud.delete("2026-2027/cat/0001-x/gone.pdf")


class TestConfiguration:
    @pytest.mark.asyncio
    async def test_an_unconfigured_cloud_refuses_clearly(self):
        cloud = NextCloudStorage(base_url="", username="", app_password="")
        assert cloud.configured is False
        with pytest.raises(NextCloudError, match="не настроен"):
            await cloud.ensure_folder("x")


@pytest.fixture
def shared(dav):
    """Публичная папка с правом записи, как `!МЕРОПРИЯТИЯ` дирекции."""
    client = httpx.AsyncClient(transport=httpx.MockTransport(dav.handler))
    return NextCloudStorage(
        base_url="https://cloud.mirea.ru",
        username="",
        app_password="",
        root_path="!МЕРОПРИЯТИЯ",
        share_token="SHARETOKEN",
        client=client,
    )


class TestPublicShare:
    def test_a_share_token_is_enough(self, shared):
        assert shared.configured

    @pytest.mark.asyncio
    async def test_files_go_through_the_public_webdav_as_the_token(self, shared, dav):
        path = await shared.upload(
            folder="Слежубные_Записки", filename="0042 Хакатон.pdf", content=b"pdf"
        )
        assert path == "Слежубные_Записки/0042 Хакатон.pdf"
        assert dav.files[f"!МЕРОПРИЯТИЯ/{path}"] == b"pdf"
        assert all(url.startswith("/public.php/webdav/") for _, url in dav.calls)
        # Логин — токен ссылки, пароль ссылки пуст.
        assert dav.auth == ("basic", httpx.BasicAuth("SHARETOKEN", "")._auth_header)

    @pytest.mark.asyncio
    async def test_an_existing_name_is_kept_and_the_new_file_goes_beside_it(
        self, shared, dav
    ):
        first = await shared.upload(
            folder="Распоряжения", filename="0042 Хакатон.pdf", content=b"1",
            keep_existing=True,
        )
        second = await shared.upload(
            folder="Распоряжения", filename="0042 Хакатон.pdf", content=b"2",
            keep_existing=True,
        )
        assert second.endswith("/0042 Хакатон (2).pdf")
        assert dav.files[f"!МЕРОПРИЯТИЯ/{first}"] == b"1"
        assert dav.files[f"!МЕРОПРИЯТИЯ/{second}"] == b"2"

    @pytest.mark.asyncio
    async def test_a_file_link_downloads_that_file_from_the_share(self, shared, dav):
        link = await shared.public_link("Слежубные_Записки/0042 Хакатон.pdf")
        assert link == (
            "https://cloud.mirea.ru/index.php/s/SHARETOKEN/download"
            "?path=%2F%21%D0%9C%D0%95%D0%A0%D0%9E%D0%9F%D0%A0%D0%98%D0%AF%D0%A2%D0%98%D0%AF"
            "%2F%D0%A1%D0%BB%D0%B5%D0%B6%D1%83%D0%B1%D0%BD%D1%8B%D0%B5_"
            "%D0%97%D0%B0%D0%BF%D0%B8%D1%81%D0%BA%D0%B8"
            "&files=0042%20%D0%A5%D0%B0%D0%BA%D0%B0%D1%82%D0%BE%D0%BD.pdf"
        )
        # Ссылка собирается, а не запрашивается: OCS без учётки недоступен.
        assert not any(url.startswith("/ocs/") for _, url in dav.calls)

    @pytest.mark.asyncio
    async def test_a_folder_link_opens_the_folder_page(self, shared):
        link = await shared.public_link("Распоряжения", folder=True)
        assert link.startswith("https://cloud.mirea.ru/index.php/s/SHARETOKEN?path=%2F")
        assert "/download" not in link
