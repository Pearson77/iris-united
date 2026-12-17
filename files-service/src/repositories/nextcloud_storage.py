"""Хранилище в корпоративном NextCloud (cloud.mirea.ru).

Второй бэкенд рядом с приватным S3, а не замена ему. Разница принципиальная:
S3 приватен и содержимое из него отдаёт сам сервис, а NextCloud — это место,
куда люди ходят сами, глазами, через браузер. Поэтому здесь есть публичные
ссылки, которых у S3 нет и быть не должно.

Учётная запись — личная, сервисной на cloud.mirea.ru нет. Отсюда два правила,
которые нельзя нарушать: подключаемся только по app-password (его можно отозвать
отдельно от самой учётки, и смена основного пароля ничего не ломает), а корневая
папка должна быть расшарена на группу, иначе уход владельца унесёт с собой все
файлы института.

Второй способ подключения — публичная папка с правом редактирования (токен из
ссылки `/s/<токен>`). Им пользуется раздел «Мероприятия»: папку `!МЕРОПРИЯТИЯ`
с подпапками служебных записок и распоряжений дирекция расшарила ссылкой, и
учётка с app-password для этого не нужна. WebDAV тогда живёт на
`/public.php/webdav`, логин — токен, пароль — пароль ссылки (обычно пустой).
Публичную ссылку на отдельный файл в таком режиме создать нельзя (OCS Share
API требует учётку), зато она уже есть: ссылка на общую папку плюс путь к
файлу внутри неё.
"""

from __future__ import annotations

import logging
import posixpath
import re
from collections.abc import AsyncIterator
from urllib.parse import quote, urlsplit
import xml.etree.ElementTree as ET

import httpx

logger = logging.getLogger(__name__)


class NextCloudError(RuntimeError):
    pass


class NextCloudConflict(NextCloudError):
    pass


# Сегменты пути, которые NextCloud примет, а мы — нет: выход вверх и управляющие
# символы. Имя приходит из названия мероприятия, то есть в конечном счёте от
# человека.
_UNSAFE_SEGMENT = re.compile(r"^\.{1,2}$")


def sanitize_path(path: str) -> str:
    """Оставляет от пути только безопасные сегменты."""
    segments: list[str] = []
    for raw in (path or "").replace("\\", "/").split("/"):
        segment = raw.strip()
        if not segment or _UNSAFE_SEGMENT.match(segment):
            continue
        if any(ord(char) < 32 for char in segment):
            continue
        segments.append(segment)
    return "/".join(segments)


class NextCloudStorage:
    def __init__(
        self,
        *,
        base_url: str,
        username: str,
        app_password: str,
        root_path: str = "",
        public_share: bool = True,
        share_token: str = "",
        share_password: str = "",
        client: httpx.AsyncClient | None = None,
        timeout: float = 180.0,
    ) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.username = username or ""
        self.app_password = app_password or ""
        self.root_path = sanitize_path(root_path)
        self.public_share = public_share
        self.share_token = (share_token or "").strip()
        self.share_password = share_password or ""
        self._client = client or httpx.AsyncClient(
            timeout=timeout, follow_redirects=True
        )
        self._owns_client = client is None
        # Папки, которые уже создавали в этом процессе. MKCOL на существующую
        # папку безвреден, но это лишний round-trip к чужому облаку на каждый
        # файл.
        self._known_folders: set[str] = set()

    @property
    def uses_share(self) -> bool:
        """Подключение через публичную папку, а не через учётную запись."""
        return bool(self.share_token)

    @property
    def configured(self) -> bool:
        if self.uses_share:
            return bool(self.base_url)
        return bool(self.base_url and self.username and self.app_password)

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    # ------------------------------------------------------------------ paths
    def _dav_url(self, path: str) -> str:
        full = self.full_path(path)
        encoded = _encode_path(full)
        if self.uses_share:
            return f"{self.base_url}/public.php/webdav/{encoded}"
        return f"{self.base_url}/remote.php/dav/files/{quote(self.username, safe='')}/{encoded}"

    def full_path(self, path: str) -> str:
        """Путь внутри учётной записи: корень раздела плюс то, что просили."""
        return posixpath.join(self.root_path, sanitize_path(path)).strip("/")

    def _auth(self) -> tuple[str, str]:
        if self.uses_share:
            return (self.share_token, self.share_password)
        return (self.username, self.app_password)

    def _require_configured(self) -> None:
        if not self.configured:
            raise NextCloudError(
                "NextCloud не настроен: нужны NEXTCLOUD_BASE_URL и либо "
                "NEXTCLOUD_SHARE_TOKEN, либо NEXTCLOUD_USER с NEXTCLOUD_APP_PASSWORD"
            )

    # ----------------------------------------------------------------- folders
    async def ensure_folder(self, folder: str) -> str:
        """Создаёт папку вместе со всеми промежуточными.

        WebDAV не умеет `mkdir -p`: MKCOL создаёт ровно один уровень и отвечает
        409 на отсутствующего родителя. Поэтому идём сверху вниз.
        """
        self._require_configured()
        clean = sanitize_path(folder)
        if not clean:
            raise NextCloudError("Пустой путь папки")
        if clean in self._known_folders:
            return clean

        segments = clean.split("/")
        for depth in range(1, len(segments) + 1):
            partial = "/".join(segments[:depth])
            if partial in self._known_folders:
                continue
            await self._mkcol(partial)
            self._known_folders.add(partial)
        return clean

    async def _mkcol(self, path: str) -> None:
        try:
            response = await self._client.request(
                "MKCOL", self._dav_url(path), auth=self._auth()
            )
        except httpx.HTTPError as exc:
            raise NextCloudError(f"cloud.mirea.ru не ответил на MKCOL {path}: {exc}") from exc
        # 405 — папка уже есть. Это штатный ответ, а не ошибка: создание папки
        # должно быть идемпотентным, иначе повторная загрузка падала бы.
        if response.status_code in (201, 405):
            return
        raise NextCloudError(
            f"MKCOL {path} вернул {response.status_code}: {response.text[:200]}"
        )

    async def exists(self, path: str) -> bool:
        self._require_configured()
        try:
            response = await self._client.request(
                "PROPFIND",
                self._dav_url(path),
                auth=self._auth(),
                headers={"Depth": "0"},
            )
        except httpx.HTTPError as exc:
            raise NextCloudError(f"cloud.mirea.ru не ответил на PROPFIND: {exc}") from exc
        return response.status_code in (207, 200)

    # ------------------------------------------------------------------- files
    async def upload(
        self,
        *,
        folder: str,
        filename: str,
        content: bytes,
        content_type: str = "application/octet-stream",
        keep_existing: bool = False,
    ) -> str:
        """Кладёт файл и возвращает его путь внутри учётной записи.

        `keep_existing` — не перезаписывать одноимённый файл, а положить рядом
        «имя (2).pdf». Нужно общим папкам, куда складывают документы всех
        мероприятий: перезапись там уничтожила бы чужую служебную записку, а
        прежняя версия своей осталась бы строкой без файла.
        """
        self._require_configured()
        clean_folder = await self.ensure_folder(folder)
        name = sanitize_path(filename).split("/")[-1] or "file"
        stem, dot, extension = name.rpartition('.')
        if not dot or not stem:
            stem, extension = name, ''
        for number in range(1, 1000 if keep_existing else 2):
            candidate = name if number == 1 else (f'{stem} ({number}).{extension}' if extension else f'{stem} ({number})')
            path = f"{clean_folder}/{candidate}"
            headers = {"Content-Type": content_type}
            if keep_existing:
                # Atomic reservation: checking PROPFIND before PUT races with
                # another worker uploading the same original filename.
                headers['If-None-Match'] = '*'
            try:
                response = await self._client.put(self._dav_url(path), auth=self._auth(), content=content, headers=headers)
            except httpx.HTTPError as exc:
                raise NextCloudError(f"cloud.mirea.ru не ответил при загрузке «{candidate}»: {exc}") from exc
            if keep_existing and response.status_code == 412:
                continue
            if response.status_code not in (201, 204):
                raise NextCloudError(f"PUT «{candidate}» вернул {response.status_code}: {response.text[:200]}")
            return path
        raise NextCloudError(f"Не удалось подобрать свободное имя для «{name}»")

    async def _free_name(self, folder: str, name: str) -> str:
        stem, dot, extension = name.rpartition(".")
        if not dot or not stem:
            stem, extension = name, ""
        candidate = name
        for number in range(2, 1000):
            if not await self.exists(f"{folder}/{candidate}"):
                return candidate
            candidate = f"{stem} ({number}).{extension}" if extension else f"{stem} ({number})"
        raise NextCloudError(f"Не удалось подобрать свободное имя для «{name}»")

    async def download(self, path: str) -> bytes:
        self._require_configured()
        try:
            response = await self._client.get(self._dav_url(path), auth=self._auth())
        except httpx.HTTPError as exc:
            raise NextCloudError(f"cloud.mirea.ru не ответил при чтении: {exc}") from exc
        if response.status_code >= 300:
            raise NextCloudError(f"GET {path} вернул {response.status_code}")
        return response.content

    async def read_version(self, path: str) -> tuple[bytes, str]:
        """Read bytes and their exact version for a conditional template update."""
        self._require_configured()
        response = await self._client.get(self._dav_url(path), auth=self._auth())
        if response.status_code >= 300:
            raise NextCloudError(f"Не удалось прочитать проект: HTTP {response.status_code}")
        etag = response.headers.get("etag", "")
        if not etag:
            raise NextCloudError("Облако не вернуло версию проекта; автоматическое изменение отменено")
        return response.content, etag

    async def replace_version(self, path: str, content: bytes, content_type: str, etag: str) -> None:
        self._require_configured()
        if not etag or etag == "*":
            raise NextCloudConflict("Для изменения проекта требуется точная версия файла")
        response = await self._client.put(self._dav_url(path), auth=self._auth(), content=content,
            headers={"Content-Type": content_type, "If-Match": etag})
        if response.status_code in (409, 412, 423):
            raise NextCloudConflict("Проект сейчас редактируется или уже изменён. Обновление реквизитов будет повторено.")
        if response.status_code not in (201, 204):
            raise NextCloudError(f"Не удалось обновить проект: HTTP {response.status_code}")

    async def editor_link(self, path: str, folder_url: str) -> str:
        """Reuse an existing writable folder share; never create broader access."""
        self._require_configured()
        token = self.share_token
        if not token:
            base, folder = urlsplit(self.base_url), urlsplit(folder_url)
            match = re.fullmatch(r"/(?:index\.php/)?s/([A-Za-z0-9]+)", folder.path.rstrip("/"))
            if (base.scheme, base.netloc) != (folder.scheme, folder.netloc) or not match:
                raise NextCloudError("Не найдена редактируемая ссылка папки мероприятия")
            token = match.group(1)
        response = await self._client.request("PROPFIND", self._dav_url(path), auth=self._auth(),
            headers={"Depth": "0", "Content-Type": "application/xml"},
            content=b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"><d:prop><oc:fileid/></d:prop></d:propfind>')
        if response.status_code not in (200, 207):
            raise NextCloudError(f"Не удалось открыть редактор проекта: HTTP {response.status_code}")
        try:
            file_id = ET.fromstring(response.content).findtext(".//{http://owncloud.org/ns}fileid", "")
        except ET.ParseError as exc:
            raise NextCloudError("Облако вернуло некорректное описание проекта") from exc
        if not file_id.isdigit():
            raise NextCloudError("Облако не вернуло идентификатор проекта")
        return f"{self.base_url}/index.php/apps/onlyoffice/s/{quote(token, safe='')}?fileId={file_id}"

    async def stream(self, path: str) -> AsyncIterator[bytes]:
        self._require_configured()
        async with self._client.stream(
            "GET", self._dav_url(path), auth=self._auth()
        ) as response:
            if response.status_code >= 300:
                raise NextCloudError(f"GET {path} вернул {response.status_code}")
            async for chunk in response.aiter_bytes():
                yield chunk

    async def delete(self, path: str) -> None:
        self._require_configured()
        try:
            response = await self._client.delete(self._dav_url(path), auth=self._auth())
        except httpx.HTTPError as exc:
            raise NextCloudError(f"cloud.mirea.ru не ответил при удалении: {exc}") from exc
        # 404 — уже нет. Удаление должно быть идемпотентным: файл могли убрать
        # руками прямо из облака, и падать из-за этого незачем.
        if response.status_code not in (204, 404):
            raise NextCloudError(
                f"DELETE {path} вернул {response.status_code}: {response.text[:200]}"
            )

    # ------------------------------------------------------------------ shares
    def forget_folder(self, folder: str) -> None:
        self._known_folders = {p for p in self._known_folders if p != folder and not p.startswith(folder+'/')}

    async def public_link(self, path: str, *, folder: bool = False) -> str:
        """Публичная ссылка через OCS Share API.

        Пустая строка вместо исключения, когда ссылку получить не удалось: файл
        уже лежит в облаке, и отказ шаринга не должен отменять загрузку. Без
        ссылки карточка просто покажет документ без кнопки «открыть».
        """
        if not self.public_share or not self.configured:
            return ""
        if self.uses_share:
            return self._share_link(path, folder=folder)
        url = f"{self.base_url}/ocs/v2.php/apps/files_sharing/api/v1/shares"
        permissions = 15 if folder else 1
        headers = {"OCS-APIRequest": "true", "Accept": "application/json"}
        try:
            # Reuse the same link on retries and future uploads.
            existing = await self._client.get(url, auth=self._auth(), headers=headers,
                params={'path':f'/{self.full_path(path)}','reshares':'false','subfiles':'false'})
            if existing.status_code == 200:
                shares = existing.json().get('ocs',{}).get('data',[])
                for share in shares if isinstance(shares,list) else []:
                    if int(share.get('share_type',-1)) != 3 or share.get('password'):
                        continue
                    if folder and int(share.get('permissions',0)) & permissions != permissions:
                        changed = await self._client.put(f"{url}/{share['id']}", auth=self._auth(),
                            headers=headers, data={'permissions':str(permissions)})
                        if changed.status_code >= 300 or changed.json().get('ocs',{}).get('meta',{}).get('status') != 'ok':
                            continue
                    if share.get('url'):
                        return str(share['url'])
            response = await self._client.post(
                url,
                auth=self._auth(),
                headers=headers,
                data={
                    "path": f"/{self.full_path(path)}",
                    # 3 — публичная ссылка, 1 — только чтение.
                    "shareType": "3",
                    "permissions": str(permissions),
                },
            )
        except httpx.HTTPError as exc:
            logger.warning("NextCloud share request failed for %s: %s", path, exc)
            return ""
        if response.status_code >= 300:
            logger.warning(
                "NextCloud share for %s returned %s", path, response.status_code
            )
            return ""
        try:
            payload = response.json()
        except ValueError:
            logger.warning("NextCloud share response for %s is not JSON", path)
            return ""
        if payload.get('ocs',{}).get('meta',{}).get('status') not in ('ok',None):
            return ''
        data = (payload.get("ocs") or {}).get("data") or {}
        link = data.get("url") or ""
        return str(link)

    def _share_link(self, path: str, *, folder: bool) -> str:
        """Ссылка на файл или папку внутри публичной папки.

        Папка открывается страницей общей папки, файл — прямым скачиванием: так
        ссылка из отчётной выгрузки ведёт ровно на служебную записку, а не на
        список всех записок института.
        """
        full = self.full_path(path)
        share = f"{self.base_url}/index.php/s/{quote(self.share_token, safe='')}"
        if folder:
            return f"{share}?path={quote('/' + full, safe='')}"
        parent, _, name = full.rpartition("/")
        return (
            f"{share}/download?path={quote('/' + parent, safe='')}"
            f"&files={quote(name, safe='')}"
        )


def _encode_path(path: str) -> str:
    return "/".join(quote(segment, safe="") for segment in path.split("/") if segment)
