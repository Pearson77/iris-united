import unittest,json
from types import SimpleNamespace as NS
from datetime import datetime,date,timezone
from unittest.mock import patch,AsyncMock
from sqlalchemy import select
from src.services import curator_reports as svc
from src.core.database import Database
from src.db.models import Base,Event,EventIntegrationJob
NOW=datetime(2026,10,26,12,tzinfo=timezone.utc)
def event(**changes):
 e=NS(review_status='accepted',status='closed',held_on=date(2026,10,27),templates_json='{}');e.__dict__.update(changes);return e
class Dates(unittest.TestCase):
 def test_tomorrow_moscow(self):self.assertEqual(svc.future_report_retry_at(event(),NOW),datetime(2026,10,26,21,5,tzinfo=timezone.utc))
 def test_today(self):self.assertIsNone(svc.future_report_retry_at(event(held_on=date(2026,10,26)),NOW))
 def test_past(self):self.assertIsNone(svc.future_report_retry_at(event(held_on=date(2026,10,25)),NOW))
 def test_midnight_moscow(self):self.assertIsNone(svc.future_report_retry_at(event(),datetime(2026,10,26,22,tzinfo=timezone.utc)))
 def test_not_accepted(self):self.assertIsNone(svc.future_report_retry_at(event(review_status='pending'),NOW))
 def test_cancelled(self):self.assertIsNone(svc.future_report_retry_at(event(status='cancelled'),NOW))
 def test_reporting_disabled(self):self.assertIsNone(svc.future_report_retry_at(event(templates_json=json.dumps({'reporting_settings_v1':{'curator_reporting_enabled':False}})),NOW))
 def test_last_historical_day(self):
  with patch('src.services.historical_source_details.actual_dates',return_value={'dates':['2026-10-27','2026-10-29']}):self.assertEqual(svc.future_report_retry_at(event(),NOW),datetime(2026,10,28,21,5,tzinfo=timezone.utc))
class Clock(datetime):
 instant=NOW
 @classmethod
 def now(cls,tz=None):return cls.instant.astimezone(tz or timezone.utc)
class Worker(unittest.IsolatedAsyncioTestCase):
 async def test_wait_then_generate_once(self):
  db=Database('sqlite+aiosqlite:///:memory:')
  async with db.engine.begin()as c:await c.run_sync(Base.metadata.create_all)
  async with db.session()as s:
   s.add(Event(id=138,title='Test',academic_year='2026/2027',held_on=date(2026,10,27),review_status='accepted',status='closed',news_url='https://mirea.ru/news/test/',templates_json='{}'))
   s.add(EventIntegrationJob(event_id=138,payload_json=json.dumps({'kind':'curator_reports'})))
  files=NS(store_curator_report=AsyncMock(return_value={'url':'https://cloud.mirea.ru/report.pdf'}));users=NS(event_group_context=AsyncMock())
  worker=svc.CuratorReportWorker(db,NS(),files,users)
  Clock.instant=NOW
  with patch.object(svc,'datetime',Clock),patch.object(svc,'report_payloads',return_value=([],'Дата проведения ещё не наступила; подтверждение пока не формируется')):
   self.assertTrue(await worker.tick())
  files.store_curator_report.assert_not_awaited()
  async with db.session(readonly=True)as s:
   j=await s.scalar(select(EventIntegrationJob));self.assertIsNone(j.done_at);self.assertEqual(j.next_attempt_at.replace(tzinfo=timezone.utc),datetime(2026,10,26,21,5,tzinfo=timezone.utc));self.assertEqual(svc.report_status(await s.get(Event,138))['status'],'pending')
  payload={'held_on':'2026-10-27','event_id':138,'event_title':'Test','group_id':499,'curator_id':183,'target_share_url':'https://cloud.mirea.ru/share','participants':[{'profile_id':1,'full_name':'Test'}]}
  Clock.instant=datetime(2026,10,27,1,tzinfo=timezone.utc)
  with patch.object(svc,'datetime',Clock),patch.object(svc,'report_payloads',return_value=([payload],'')),patch.object(svc,'make_report_docx',return_value=b'deterministicdocx'):
   self.assertTrue(await worker.tick());self.assertFalse(await worker.tick())
  files.store_curator_report.assert_awaited_once()
  async with db.session(readonly=True)as s:
   j=await s.scalar(select(EventIntegrationJob));self.assertIsNotNone(j.done_at);self.assertEqual(svc.report_status(await s.get(Event,138))['status'],'done')
  await db.dispose()
if __name__=='__main__':unittest.main(verbosity=2)
