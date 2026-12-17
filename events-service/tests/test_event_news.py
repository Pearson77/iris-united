import asyncio,json,time,unittest,uuid
from datetime import datetime,timezone,timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
from sqlalchemy import select
from src.core.database import Database
from src.db.models import Base,Event,EventIntegrationJob
from src.services.event_news import *
from src.routers.event_news import claim,intent,receipt,awaiting,Receipt,Publication,publication,submit_news,get_news
from src.authorization import EventsContext
from starlette.requests import Request
from fastapi import HTTPException
from starlette.datastructures import UploadFile
import io

class Pure(unittest.TestCase):
 def test_url(self):
  for bad in ['https://www.mirea.ru:bad/news/a/','https://evil.mirea.ru/news/a/','https://mirea.ru@evil.ru/news/a/','http://mirea.ru/news/a/']:
   self.assertIsNone(valid_news_url(bad))
  self.assertEqual(valid_news_url('https://mirea.ru/news/a/'),'https://www.mirea.ru/news/a/')
 def test_brand_other_institutes(self):
  self.assertEqual(normalize_institute('ИПТИП ИРИ ИИТ ИТУ ИИИ'),'ИРИП ИРИП ИИТ ИТУ ИИИ')
 def test_port(self):self.assertIsNone(valid_news_url('https://mirea.ru:hello/news/a'))
 def test_photos(self):
  self.assertEqual(photo_type(b'xxxxftypavifmif1','x'),'image/avif')
  self.assertEqual(photo_type(b'xxxxftypheicmif1','x'),'image/heic')
  with self.assertRaises(ValueError):photo_type(b'<script>','x.jpg')
 def test_fact_guard(self):
  with self.assertRaises(ValueError):checked_result('Студенты ИРИП','Приняли участие 25 человек сегодня.',{'title':'Студенты ИРИП','text':'Приняли участие 26 человек сегодня.'})
 def test_changes(self):
  self.assertEqual(report_changes('abc','abc'),['Исправлений не потребовалось.'])
 def test_public(self):
  v=public_state({'status':'error','uploads_complete':True,'token':'secret','folder':'private','assets':[3]})
  self.assertTrue(v['can_retry']);self.assertNotIn('token',v);self.assertNotIn('folder',v)

class API(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.db=Database('sqlite+aiosqlite:///:memory:')
  async with self.db.engine.begin()as c:await c.run_sync(Base.metadata.create_all)
  async with self.db.session()as s:s.add(Event(id=64,title='Экскурсия',academic_year='2026/2027',cloud_folder_path='НЭ/Экскурсия',cloud_folder_url='https://cloud.mirea.ru/a',subdivision_short_name='НЭ'))
  self.files=SimpleNamespace(cleanup_news_assets=AsyncMock(),upload=AsyncMock(return_value={'id':1}))
 async def asyncTearDown(self):await self.db.dispose()
 async def add(self,status='ready',**extra):
  v=dict(id=uuid.uuid4().hex,status=status,corrected_title='Студенты ИРИП',corrected_text='Студенты приняли участие в экскурсии.',short_title='Экскурсия',department='НЭ',message_id='<event-news-a@mirea.ru>',photos=[],event_id=64,folder='НЭ/Экскурсия/Новость/'+uuid.uuid4().hex,created_at=time.time());v.update(extra)
  async with self.db.session()as s:
   j=EventIntegrationJob(event_id=64,payload_json=json.dumps({'kind':'event_news','news':v},ensure_ascii=False));s.add(j);await s.flush();return j.id
 async def value(self,id):
  async with self.db.session(readonly=True)as s:return state(await s.get(EventIntegrationJob,id))
 async def test_claim_durable(self):
  id=await self.add()
  async with self.db.session()as s:
   result=await claim(s)
   async with self.db.session(readonly=True)as read:self.assertEqual(state(await read.get(EventIntegrationJob,id))['status'],'sending')
  async with self.db.session()as s:await intent(Receipt(job_id=id,token=result['token'],status='intent'),s)
  self.assertTrue((await self.value(id))['smtp_started'])
 async def test_starvation_claim(self):
  for _ in range(105):await self.add('sent')
  id=await self.add()
  async with self.db.session()as s:self.assertEqual((await claim(s))['job_id'],id)
 async def test_unknown_no_resend(self):
  id=await self.add('sending',lease_until=time.time()-1,smtp_started=True,token='a'*32)
  async with self.db.session()as s:self.assertIsNone(await claim(s))
  self.assertEqual((await self.value(id))['status'],'unknown')
 async def test_expired_before_intent_reclaim(self):
  id=await self.add('sending',lease_until=time.time()-1,smtp_started=False)
  async with self.db.session()as s:self.assertEqual((await claim(s))['job_id'],id)
 async def test_receipt_idempotence(self):
  id=await self.add('sending',token='a'*32,smtp_started=True)
  async with self.db.session()as s:await receipt(Receipt(job_id=id,token='a'*32,status='smtp_accepted'),s)
  async with self.db.session()as s:await receipt(Receipt(job_id=id,token='a'*32,status='unknown'),s)
  self.assertEqual((await self.value(id))['status'],'sent')
 async def test_cancelled_no_send(self):
  await self.add()
  async with self.db.session()as s:e=await s.get(Event,64);e.status='cancelled'
  async with self.db.session()as s:self.assertIsNone(await claim(s))
 async def test_manual_url_cleanup(self):
  id=await self.add('sent',old_news_url='')
  async with self.db.session()as s:e=await s.get(Event,64);e.news_url='https://www.mirea.ru/news/test/'
  await NewsEditorWorker(self.db,None,self.files).maintain()
  self.files.cleanup_news_assets.assert_awaited_once()
  self.assertEqual((await self.value(id))['status'],'published')
 async def test_cleanup_failure_kept(self):
  id=await self.add('cleanup');self.files.cleanup_news_assets.side_effect=ValueError('offline')
  await NewsEditorWorker(self.db,None,self.files).maintain()
  self.assertEqual((await self.value(id))['status'],'cleanup')
 async def test_edit_new_job_beyond100(self):
  for _ in range(105):await self.add('error')
  id=await self.add('queued',title='Студенты ИРИП',text='Студенты приняли участие в экскурсии.')
  fake=SimpleNamespace(ask_json=AsyncMock(return_value={'title':'Студенты ИРИП','text':'Студенты приняли участие в экскурсии.','short_title':'Экскурсия'}),close=AsyncMock(),client=SimpleNamespace(timeout=30))
  with patch('src.services.event_news.AiClient.from_settings',return_value=fake):await NewsEditorWorker(self.db,None,self.files).step()
  self.assertEqual((await self.value(id))['status'],'ready')
 async def test_publication_conflict(self):
  id=await self.add('sent',old_news_url='')
  async with self.db.session()as s:e=await s.get(Event,64);e.news_url='https://www.mirea.ru/news/other/'
  async with self.db.session()as s:
   with self.assertRaises(HTTPException)as e:await publication(Publication(job_id=id,message_id='<event-news-a@mirea.ru>',url='https://mirea.ru/news/new/'),s)
   self.assertEqual(e.exception.status_code,409)
 async def test_new_url_prevents_sending(self):
  id=await self.add('ready',old_news_url='')
  async with self.db.session()as s:e=await s.get(Event,64);e.news_url='https://mirea.ru/news/published/'
  async with self.db.session()as s:self.assertIsNone(await claim(s))
  self.assertEqual((await self.value(id))['status'],'cleanup')
 async def test_awaiting_pages(self):
  for _ in range(105):await self.add('sent')
  async with self.db.session(readonly=True)as s:a=await awaiting(after_id=0,session=s)
  self.assertEqual(len(a['items']),100);self.assertIsNotNone(a['next_after'])
  async with self.db.session(readonly=True)as s:b=await awaiting(after_id=a['next_after'],session=s)
  self.assertEqual(len(b['items']),5);self.assertIsNone(b['next_after'])
 async def test_publication_saved(self):
  id=await self.add('sent',old_news_url='')
  async with self.db.session()as s:await publication(Publication(job_id=id,message_id='<event-news-a@mirea.ru>',url='https://mirea.ru/news/new/'),s)
  async with self.db.session(readonly=True)as s:self.assertEqual((await s.get(Event,64)).news_url,'https://www.mirea.ru/news/new/')
 async def test_upload_student_rejected(self):
  req=Request({'type':'http','headers':[(b'x-user-roles',b'student')]})
  async with self.db.session()as s:
   with self.assertRaises(HTTPException)as e:await submit_news(64,req,'Студенты ИРИП','Студенты приняли участие в экскурсии.',True,str(uuid.uuid4()),[],s,EventsContext(actor_id=185,permissions={'events.view.global'}),self.files,None)
   self.assertEqual(e.exception.status_code,403)
 async def test_photo_count_rejected(self):
  req=Request({'type':'http','headers':[(b'x-user-roles',b'employee')]})
  async with self.db.session()as s:
   with self.assertRaises(HTTPException)as e:await submit_news(64,req,'Студенты ИРИП','Студенты приняли участие в экскурсии.',True,str(uuid.uuid4()),[None]*11,s,EventsContext(actor_id=185,permissions={'system.admin'}),self.files,SimpleNamespace(get_authorization_context=AsyncMock(return_value={'is_active':True})))
   self.assertEqual(e.exception.status_code,422)
 async def test_50mb_photo_limit_constant(self):self.assertEqual(LIMIT,50*1024*1024)
 async def test_consent_required(self):
  async with self.db.session()as s:
   with self.assertRaises(HTTPException)as e:await submit_news(64,None,'Студенты ИРИП','Студенты приняли участие в экскурсии.',False,str(uuid.uuid4()),[],s,None,self.files,None)
   self.assertEqual(e.exception.status_code,422)
 async def test_upload_idempotency(self):
  req=Request({'type':'http','headers':[(b'x-user-roles',b'employee')]})
  kwargs=dict(event_id=64,request=req,title='Студенты ИРИП',text='Студенты приняли участие в экскурсии.',confirmed=True,request_id=str(uuid.uuid4()),photos=[],context=EventsContext(actor_id=185,permissions={'system.admin'}),files=self.files,users=SimpleNamespace(get_authorization_context=AsyncMock(return_value={'is_active':True})))
  async with self.db.session()as s:a=await submit_news(session=s,**kwargs)
  async with self.db.session()as s:b=await submit_news(session=s,**kwargs)
  self.assertEqual(a['status'],'queued');self.assertEqual(a['id'],b['id']);self.assertEqual(self.files.upload.await_count,1)

if __name__=='__main__':unittest.main(verbosity=2)
