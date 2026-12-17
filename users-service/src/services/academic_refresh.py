"""Daily bounded cloud refresh; never called from an interactive web/bot request."""
from __future__ import annotations

import asyncio
import json
import re
from urllib.parse import urlsplit, quote
import xml.etree.ElementTree as ET
import httpx
from sqlalchemy import select
from src.config import get_settings
from src.core.database import Database
from src.db.models import StudyGroupCloudFolder, AcademicGroupReport, StudyGroup
from src.services.academic_import import file_identity, norm, import_report

NS={'d':'DAV:','oc':'http://owncloud.org/ns'}
PROPS=b'<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"><d:prop><d:displayname/><d:resourcetype/><d:getetag/><d:getcontentlength/><oc:fileid/></d:prop></d:propfind>'


def share_token(url):
    parts=urlsplit(url)
    match=re.fullmatch(r'/index.php/s/([A-Za-z0-9]+)',parts.path.rstrip('/'))
    if parts.scheme!='https' or parts.netloc!='cloud.mirea.ru' or parts.query or parts.fragment or not match:
        raise ValueError('Expected fixed MIREA cloud share URL')
    return match[1]


def clean_path(path):
    if not path or path.startswith('/') or '\\' in path or any(x in ('','..','.') for x in path.split('/')) or any(ord(x)<32 for x in path):
        raise ValueError('Invalid exact cloud relative path')
    return path


def latest_entry(xml, *, group_title, folder_id):
    root=ET.fromstring(xml)
    candidates=[];folder_seen=False
    for response in root.findall('d:response',NS):
        prop=None
        for stat in response.findall('d:propstat',NS):
            if ' 200 ' in stat.findtext('d:status','',NS):
                prop=stat.find('d:prop',NS);break
        if prop is None: continue
        if prop.find('d:resourcetype/d:collection',NS) is not None:
            if prop.findtext('oc:fileid','',NS)==folder_id:folder_seen=True
            continue
        name=prop.findtext('d:displayname','',NS)
        try: day, title=file_identity(name)
        except ValueError: continue
        if norm(title)!=norm(group_title):continue
        size=prop.findtext('d:getcontentlength','0',NS)
        if not size.isdigit() or not 0<int(size)<=8*1024*1024:continue
        candidates.append({'name':name,'date':day,'etag':prop.findtext('d:getetag','',NS)})
    if not folder_seen:raise ValueError('Cloud folder identity mismatch')
    if not candidates:return None
    latest=max(x['date'] for x in candidates)
    chosen=[x for x in candidates if x['date']==latest]
    if len(chosen)!=1:raise ValueError('Ambiguous dated cloud reports')
    return chosen[0]


async def refresh_one(client, db, folder):
    gid,title,path,fid=folder
    url='https://cloud.mirea.ru/public.php/webdav/'+quote(clean_path(path),safe='/')
    response=await client.request('PROPFIND',url,content=PROPS,headers={'Depth':'1','Content-Type':'application/xml'})
    response.raise_for_status()
    if len(response.content)>2*1024*1024:raise ValueError('Oversized cloud listing')
    entry=latest_entry(response.content,group_title=title,folder_id=fid)
    if entry is None:return {'group_id':gid,'status':'no_report'}
    if entry['date'] < get_settings().academic_reports_not_before:
        return {'group_id':gid,'status':'outside_period_skipped'}
    async with db.session(readonly=True) as session:
        old=(await session.execute(select(AcademicGroupReport.report_date,AcademicGroupReport.source_name,AcademicGroupReport.details)
            .where(AcademicGroupReport.study_group_id==gid))).first()
        if old and (old.report_date>entry['date'] or (old.report_date==entry['date'] and old.source_name==entry['name'] and entry['etag'] and old.details.get('cloud_etag')==entry['etag'])):
            return {'group_id':gid,'status':'unchanged'}
    async with client.stream('GET',url+'/'+quote(entry['name'],safe='')) as response:
        response.raise_for_status();parts=[];size=0
        async for part in response.aiter_bytes():
            size+=len(part)
            if size>8*1024*1024:raise ValueError('Oversized workbook')
            parts.append(part)
        data=b''.join(parts)
        # Detect a file changed between list and download; preserve previous valid cache.
        if response.headers.get('etag') and entry['etag'] and response.headers['etag']!=entry['etag']:
            raise ValueError('Cloud report changed during download')
    async with db.session() as session:
        result=await import_report(session,gid,data,entry['name'],cloud_etag=entry['etag'])
        if result['status']=='unchanged':
            old=await session.get(AcademicGroupReport,gid)
            old.details={**old.details,'cloud_etag':entry['etag']}
        await session.commit()
        return {'group_id':gid,'status':result['status'],'matched':result.get('matched',0),'unresolved':len(result.get('unresolved',[]))}


async def run():
    settings=get_settings();db=Database(settings.database_url)
    try:
        async with db.session(readonly=True) as session:
            rows=(await session.execute(select(StudyGroupCloudFolder.study_group_id,StudyGroup.title,StudyGroupCloudFolder.report_path,StudyGroupCloudFolder.report_folder_id)
                .join(StudyGroup,StudyGroup.id==StudyGroupCloudFolder.study_group_id)
                .where(StudyGroupCloudFolder.report_path!='',StudyGroupCloudFolder.report_folder_id!=''))).all()
        semaphore=asyncio.Semaphore(3)
        async with httpx.AsyncClient(auth=(share_token(settings.academic_cloud_share_url),''),timeout=25,follow_redirects=False) as client:
            async def one(row):
                async with semaphore:
                    try:return await refresh_one(client,db,row)
                    except Exception as exc:return {'group_id':row[0],'status':'error','error_type':type(exc).__name__}
            results=await asyncio.gather(*(one(row) for row in rows))
        print(json.dumps({'groups':len(rows),'results':results,'errors':sum(x['status']=='error' for x in results)}))
    finally:await db.dispose()


if __name__=='__main__':asyncio.run(run())
