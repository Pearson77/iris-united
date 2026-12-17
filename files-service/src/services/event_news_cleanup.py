"""Delete only registered temporary assets of one nonce-named news submission."""
from __future__ import annotations
import hashlib,re
from pathlib import PurePosixPath
from urllib.parse import urlsplit,unquote
import xml.etree.ElementTree as ET
import httpx
from sqlalchemy import or_,select
from src.db.models import StoredFile,BACKEND_NEXTCLOUD
from src.repositories.nextcloud_storage import sanitize_path,NextCloudError,NextCloudConflict
from src.services.file_service import FileError

MAX_FILE_BYTES=50*1024*1024
MAX_LISTING_BYTES=1024*1024
DAV='{DAV:}'

def news_folder(folder):
    parts=str(folder or '').split('/')
    if (folder!=sanitize_path(folder)or len(parts)!=4 or parts[2]!='Новость'
            or not re.match(r'^(?:\d{4}|Без срока) .+',parts[1])
            or not re.fullmatch('[a-f0-9]{32}',parts[3])):
        raise FileError('Удалять можно только временную папку одной новости мероприятия')
    return folder

async def listing(cloud,folder):
    cloud._require_configured()
    xml=b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/><d:getetag/><d:getcontentlength/></d:prop></d:propfind>'
    try:
        async with cloud._client.stream('PROPFIND',cloud._dav_url(folder),auth=cloud._auth(),
                headers={'Depth':'1','Content-Type':'application/xml'},content=xml,timeout=20)as response:
            if response.status_code==404:return None
            if response.status_code not in (200,207):raise NextCloudError('Облако не вернуло содержимое временной папки новости')
            chunks=[];size=0
            async for chunk in response.aiter_bytes():
                size+=len(chunk)
                if size>MAX_LISTING_BYTES:raise NextCloudError('Содержимое временной папки слишком велико для безопасной очистки')
                chunks.append(chunk)
    except httpx.HTTPError as exc:raise NextCloudError('Облако недоступно при проверке временных материалов новости')from exc
    try:root=ET.fromstring(b''.join(chunks))
    except ET.ParseError as exc:raise NextCloudError('Некорректное описание временной папки новости')from exc
    base=unquote(urlsplit(cloud._dav_url(folder)).path).rstrip('/')
    result={'etag':'','children':{}};found=False
    for row in root.findall(DAV+'response'):
        href=row.findtext(DAV+'href','');parsed=urlsplit(href)
        if parsed.netloc and parsed.netloc!=urlsplit(cloud.base_url).netloc:raise NextCloudError('Облако вернуло посторонний путь')
        path=unquote(parsed.path).rstrip('/')
        prop=None
        for block in row.findall(DAV+'propstat'):
            status=block.findtext(DAV+'status','')
            if re.search(r'\s200(?:\s|$)',status):prop=block.find(DAV+'prop');break
        if prop is None:raise NextCloudError('Не удалось прочитать свойства временного материала')
        entry={'etag':prop.findtext(DAV+'getetag',''),'collection':prop.find('.//'+DAV+'collection')is not None}
        if path==base:
            if found or not entry['collection']:raise NextCloudError('Временная папка описана неоднозначно')
            found=True;result['etag']=entry['etag'];continue
        if not path.startswith(base+'/'):raise NextCloudError('Облако вернуло путь за пределами временной папки')
        name=path[len(base)+1:]
        if not name or '/'in name or name in result['children']:raise NextCloudError('Облако вернуло неоднозначный вложенный путь')
        result['children'][name]=entry
        if len(result['children'])>128:raise NextCloudError('Во временной папке слишком много посторонних объектов')
    if not found:raise NextCloudError('Облако не подтвердило саму временную папку')
    return result

async def delete_if_match(cloud,path,etag):
    if not etag or etag=='*'or etag.startswith('W/'):raise NextCloudError('Облако не вернуло строгую версию временного объекта')
    try:response=await cloud._client.delete(cloud._dav_url(path),auth=cloud._auth(),headers={'If-Match':etag},timeout=20)
    except httpx.HTTPError as exc:raise NextCloudError('Ответ облака об удалении потерян; состояние будет проверено повторно')from exc
    if response.status_code==412:raise NextCloudConflict('Временные материалы изменились во время очистки')
    if response.status_code not in (204,404):raise NextCloudError('Облако не подтвердило удаление временного объекта')

async def unchanged_file(cloud,stored,etag):
    if not etag or etag=='*'or etag.startswith('W/'):raise NextCloudError('Не определена версия временного файла')
    digest=hashlib.sha256();size=0
    try:
        async with cloud._client.stream('GET',cloud._dav_url(stored.object_key),auth=cloud._auth(),
                headers={'If-Match':etag},timeout=20)as response:
            if response.status_code==404:return False
            if response.status_code==412:raise NextCloudConflict('Временный файл изменился')
            if response.status_code!=200:raise NextCloudError('Не удалось проверить временный файл перед удалением')
            async for chunk in response.aiter_bytes():
                size+=len(chunk)
                if size>stored.size_bytes or size>MAX_FILE_BYTES:raise NextCloudConflict('Размер временного файла изменился')
                digest.update(chunk)
    except httpx.HTTPError as exc:raise NextCloudError('Облако недоступно при проверке временного файла')from exc
    if size!=stored.size_bytes or digest.hexdigest()!=stored.checksum_sha256:
        raise NextCloudConflict('Временный файл изменён вручную; автоматическое удаление остановлено')
    return True

async def cleanup_event_news_assets(service,folder,file_ids=()):
    folder=news_folder(folder)
    if len(file_ids)>100 or any(type(i)is not int or i<=0 for i in file_ids):raise FileError('Некорректный список временных файлов')
    ids=sorted(set(file_ids))
    conditions=[StoredFile.object_key.startswith(folder+'/',autoescape=True)]
    if ids:conditions.append(StoredFile.id.in_(ids))
    rows=list((await service.session.scalars(select(StoredFile).where(or_(*conditions)).with_for_update())).all())
    # Include orphan registry rows after a lost upload ACK, but never unrelated
    # registered files, nested directories, signed documents or another service.
    for stored in rows:
        if (stored.owner_service!='events'or stored.category!='event'or stored.backend!=BACKEND_NEXTCLOUD
                or str(PurePosixPath(stored.object_key).parent)!=folder or stored.object_key!=sanitize_path(stored.object_key)
                or not re.fullmatch('[a-f0-9]{64}',stored.checksum_sha256 or'')
                or type(stored.size_bytes)is not int or not 0<=stored.size_bytes<=MAX_FILE_BYTES):
            raise FileError('В папке новости обнаружен посторонний или непроверенный зарегистрированный файл')
    cloud=service._require_nextcloud();snapshot=await listing(cloud,folder)
    for stored in rows:
        entry=(snapshot or{}).get('children',{}).get(PurePosixPath(stored.object_key).name)
        if entry is None:continue
        if entry['collection']:raise FileError('На месте временного файла обнаружена папка')
        if await unchanged_file(cloud,stored,entry['etag']):await delete_if_match(cloud,stored.object_key,entry['etag'])
    # A new listing and a collection ETag are mandatory. DELETE is never sent to
    # the event folder, its parent, or a folder with an unmanaged child.
    current=await listing(cloud,folder);removed=current is None
    retained=len(current['children'])if current else 0
    async def remove_empty_collection(path,known):
        if not known or known['children']:return known is None
        try:
            await delete_if_match(cloud,path,known['etag'])
        except NextCloudConflict:
            # SabreDAV may expose collection getetag but reject If-Match.
            # User-authorized temporary-news cleanup only: re-read immediately
            # before a bounded empty-container DELETE, never event/file paths.
            fresh=await listing(cloud,path)
            if fresh is None:return True
            if fresh['children']:return False
            if path!=folder and path!=str(PurePosixPath(folder).parent):
                raise FileError('Недопустимая папка очистки новости')
            try:
                response=await cloud._client.delete(cloud._dav_url(path),auth=cloud._auth(),timeout=20)
            except httpx.HTTPError as exc:
                raise NextCloudError('Ответ облака об очистке пустой папки потерян')from exc
            if response.status_code not in (204,404):
                raise NextCloudError('Облако не подтвердило очистку пустой папки новости')
        cloud.forget_folder(path)
        return True
    if current and not current['children']and current['etag']and not current['etag'].startswith('W/'):
        removed=await remove_empty_collection(folder,current)
    # Parent is exactly the immediate Новость container, never event root.
    if removed:
        parent=str(PurePosixPath(folder).parent)
        parent_listing=await listing(cloud,parent)
        if parent_listing and not parent_listing['children']and parent_listing['etag']and not parent_listing['etag'].startswith('W/'):
            await remove_empty_collection(parent,parent_listing)
    for stored in rows:await service.repo.delete(stored)
    return {'status':'cleaned','files_deleted':len(rows),'folder_removed':removed,'retained_unmanaged_children':retained}
