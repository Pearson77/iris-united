"""Dedicated, durable event-news mailer. No message is submitted from a web request."""
from __future__ import annotations
import asyncio,fcntl,hashlib,json,logging,os,re,tempfile,time
from dataclasses import replace
from datetime import datetime,UTC
from email import policy
from pathlib import Path
import httpx
from src.config import get_settings
from src.repositories.storage import Storage
from src.services.files_client import FilesClient
from src.services.email_transport import SmtpConfig,submit_message
from src.services.email_quota import reserve_recipient,QUOTA_DEFERRED_ERROR
from src.services.event_news_archive import archive_message
from src.services.event_news_content import RECIPIENT,RAW_LIMIT,prepare_message
from src.services.event_news_replies import read_replies

log=logging.getLogger('event_news_worker')


class Journal:
    def __init__(self,root):
        self.root=Path(root);self.root.mkdir(mode=0o700,parents=True,exist_ok=True);os.chmod(self.root,0o700)
        self.lock=(self.root/'.worker.lock').open('a');os.chmod(self.root/'.worker.lock',0o600)
        fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    def key(self,job):
        if type(job.get('job_id'))is not int or job['job_id']<=0 or not re.fullmatch('[0-9a-f]{32}',str(job.get('token',''))):raise ValueError('Invalid mail lease')
        return str(job['job_id'])+'-'+job['token']
    def path(self,row,extension):return self.root/(self.key(row)+extension)
    def atomic(self,path,data):
        fd,tmp=tempfile.mkstemp(dir=self.root,prefix='.write-');os.fchmod(fd,0o600)
        try:
            with os.fdopen(fd,'wb')as f:f.write(data);f.flush();os.fsync(f.fileno())
            os.replace(tmp,path)
            fd=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY);os.fsync(fd);os.close(fd)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
    def save(self,row):self.atomic(self.path(row,'.json'),json.dumps(row,ensure_ascii=False).encode())
    def mime(self,row,data=None):
        if data is not None:
            row['mime_sha256']=hashlib.sha256(data).hexdigest();self.atomic(self.path(row,'.eml'),data)
        content=self.path(row,'.eml').read_bytes()
        if hashlib.sha256(content).hexdigest()!=row['mime_sha256']:raise ValueError('Mail archive integrity failure')
        return content
    def remove_mime(self,row):self.path(row,'.eml').unlink(missing_ok=True)
    def rows(self):
        for file in sorted(self.root.glob('*.json')):
            row=json.loads(file.read_text());assert file==self.path(row,'.json');yield row


class EventsApi:
    def __init__(self,base,token):
        self.base=base.rstrip('/')+'/internal/event-news';self.client=httpx.AsyncClient(timeout=httpx.Timeout(30,connect=3),headers={'X-Internal-Token':token},follow_redirects=False)
    async def call(self,method,path,body=None):
        response=await self.client.request(method,self.base+path,json=body)
        response.raise_for_status();return response.json()
    async def close(self):await self.client.aclose()


async def photo_bytes(files,photos):
    if not isinstance(photos,list)or len(photos)>10:raise ValueError('Допускается не более 10 фотографий')
    result=[];total=0
    async with asyncio.timeout(180):
        for item in photos:
            if type(item.get('id'))is not int or item['id']<=0 or type(item.get('size'))is not int or not 0<item['size']<=RAW_LIMIT-total:
                raise ValueError('Некорректный размер фотографии')
            name=str(item.get('name')or'Фото').replace('\\','/').rsplit('/',1)[-1]
            if any(ord(c)<32 for c in name)or not name:raise ValueError('Некорректное имя фотографии')
            chunks=[];size=0
            async with files.client.stream('GET',f'{files.base_url}/internal/files/{item["id"]}/content',headers=files._headers())as response:
                response.raise_for_status()
                async for chunk in response.aiter_bytes():
                    size+=len(chunk)
                    if size>item['size']or total+size>RAW_LIMIT:raise ValueError('Фотографии превышают 50 МБ')
                    chunks.append(chunk)
            data=b''.join(chunks)
            if len(data)!=item['size']or hashlib.sha256(data).hexdigest()!=item.get('sha256'):raise ValueError('Фотография изменилась после подачи новости')
            kind=str(item.get('content_type')or'')
            if not kind.startswith('image/'):raise ValueError('Вложение не является фотографией')
            total+=size;result.append((name,kind,data))
    return result


class EventNewsWorker:
    def __init__(self,storage,api,files,smtp,journal,*,submit=submit_message,archive=archive_message,replies=read_replies):
        self.storage,self.api,self.files,self.smtp,self.journal=storage,api,files,smtp,journal
        self.submit,self.archive,self.replies=submit,archive,replies;self.pause_until=0;self.next_reply_check=0
    async def receipt(self,row):
        body={k:row[k]for k in ['job_id','token']};body.update(row['receipt'])
        try:await self.api.call('POST','/receipt',body)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code!=409:raise
            row['stale_receipt']=True
        row['receipt_acknowledged']=True;self.journal.save(row)
    async def settle(self,row):
        if not row.get('receipt_acknowledged'):await self.receipt(row)
        if row['receipt']['status']=='smtp_accepted':
            if row.get('archive_after',0)>time.time():return
            result=await asyncio.to_thread(self.archive,self.smtp,row['message_id'],self.journal.mime(row),datetime.fromisoformat(row['accepted_at']))
            row['archive_status']=result.status
            if result.status=='saved':row['stage']='complete';self.journal.remove_mime(row)
            else:row['archive_after']=time.time()+120
            self.journal.save(row)
        elif row['receipt']['status']!='unknown':
            row['stage']='complete';self.journal.remove_mime(row);self.journal.save(row)
    async def recover(self):
        for row in self.journal.rows():
            if row['stage']in{'complete','published'}:continue
            if row['stage']=='prepared':
                row['receipt']={'status':'retrying','error':'Подготовка письма прервалась до SMTP'};row['stage']='result';self.journal.save(row)
            elif row['stage']=='intent':
                row['receipt']={'status':'unknown','error':'Процесс прервался после почтового намерения; автоматический повтор запрещён'};row['stage']='result';self.journal.save(row)
            await self.settle(row)
    async def send_one(self):
        if time.time()<self.pause_until:return False
        if sum(self.journal.path(r,'.eml').exists()for r in self.journal.rows()if r['stage']not in{'complete','published'})>=16:return False
        job=await self.api.call('POST','/claim')
        if job is None:return False
        row={k:job[k]for k in ['job_id','token','message_id']};self.journal.key(row)
        if not re.fullmatch(r'<event-news-[0-9a-f]{32}@mirea\.ru>',row['message_id']):raise ValueError('Invalid message identity')
        if self.journal.path(row,'.json').exists():return True  # Recovery handles it, never SMTP again.
        row.update(stage='prepared',receipt_acknowledged=False)
        self.journal.save(row)
        try:
            attachments=await photo_bytes(self.files,job.get('photos',[]))
            message,optimization=await asyncio.to_thread(prepare_message,job,attachments)
            self.journal.mime(row,message.as_bytes(policy=policy.SMTP));self.journal.save(row)
            async with self.storage.database.session()as db:
                quota=await reserve_recipient(db,RECIPIENT);await db.commit()
            if not quota.allowed:
                self.pause_until=quota.resets_at.timestamp();row['receipt']={'status':'retrying','error':QUOTA_DEFERRED_ERROR}
            else:
                # Durable local and API intentions precede SMTP. A lost response
                # is uncertainty, never permission to repeat the submission.
                row['stage']='intent';self.journal.save(row)
                await self.api.call('POST','/intent',{'job_id':row['job_id'],'token':row['token'],'status':'sending'})
                result=await asyncio.to_thread(self.submit,replace(self.smtp,quota_date=quota.quota_date),message)
                status='retrying'if result.status=='quota_deferred'else result.status
                if status not in{'smtp_accepted','retrying','failed','unknown'}:status='unknown'
                row['receipt']={'status':status,'error':result.error,'optimization':optimization}
                if status=='smtp_accepted':row['accepted_at']=datetime.now(UTC).isoformat()
                if result.category=='authentication':self.pause_until=time.time()+300
        except Exception as exc:
            uncertain=row['stage']=='intent'
            permanent=isinstance(exc,(ValueError,ImportError))
            row['receipt']={'status':'unknown'if uncertain else'failed'if permanent else'retrying',
                'error':'Ответ SMTP не подтверждён; автоматический повтор запрещён'if uncertain else'Проверьте фотографии и материалы новости'if permanent else'Почтовая подготовка временно недоступна'}
        row['stage']='result';self.journal.save(row);await self.settle(row);return True
    async def check_replies(self):
        if time.time()<self.next_reply_check:return
        self.next_reply_check=time.time()+60
        cursor_file=self.journal.root/'.reply-cursor'
        try:cursor=int(cursor_file.read_text()) if cursor_file.exists() else 0
        except (ValueError,OSError):cursor=0
        if cursor<0:cursor=0
        awaiting=[]
        # Bounded work per poll, durable rotation across all pending replies.
        # Never let the first 100 unanswered messages hide later publications.
        for _ in range(10):
            page=await self.api.call('GET',f'/awaiting?after_id={cursor}')
            awaiting.extend(page.get('items',[]))
            next_after=page.get('next_after')
            if next_after is None:cursor=0;break
            if type(next_after)is not int or next_after<=cursor:raise ValueError('Invalid reply pagination cursor')
            cursor=next_after
        self.journal.atomic(cursor_file,str(cursor).encode())
        matches=await asyncio.to_thread(self.replies,self.smtp.password,awaiting)
        for match in matches:
            try:await self.api.call('POST','/publication',match)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in{404,409,422}:continue
                raise
            for row in self.journal.rows():
                if row['job_id']==match['job_id']and row['message_id']==match['message_id']:
                    row['stage']='published';self.journal.remove_mime(row);self.journal.save(row)
    async def step(self):
        await self.recover();await self.send_one();await self.check_replies()


async def main():
    settings=get_settings()
    if not settings.email_enabled or os.getenv('EVENT_NEWS_EMAIL_ENABLED','').lower()!='true':raise RuntimeError('Event-news email worker is disabled')
    password=Path(os.getenv('SMTP_PASSWORD_FILE','/run/secrets/mirea_smtp_password')).read_text().strip()
    storage=Storage(settings);files=FilesClient.from_settings(settings)
    api=EventsApi(os.getenv('EVENTS_SERVICE_INTERNAL_URL','http://events-service:8060'),settings.internal_service_token)
    journal=Journal(os.getenv('EVENT_NEWS_STATE_DIR','/state/event-news'))
    worker=EventNewsWorker(storage,api,files,SmtpConfig(password=password),journal)
    try:
        while True:
            try:await worker.step()
            except asyncio.CancelledError:raise
            except Exception:log.warning('Event news worker paused; durable job state retained')
            await asyncio.sleep(2)
    finally:await api.close();await files.close();await storage.close()


if __name__=='__main__':
    logging.basicConfig(level=logging.WARNING);asyncio.run(main())
