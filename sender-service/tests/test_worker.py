from contextlib import asynccontextmanager
from datetime import date,datetime,UTC,timedelta
from email import policy
from email.message import EmailMessage
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as N
from unittest import TestCase,IsolatedAsyncioTestCase,main
from unittest.mock import patch
import os,ssl,httpx
from PIL import Image
from src import event_news_worker as svc
from src.services.email_transport import SmtpConfig,SmtpResult
from src.services.email_archive import ArchiveResult
from src.services.event_news_content import prepare_message,RECIPIENT
import hashlib
from src.services.event_news_replies import match_reply,read_replies,official_url

ID='<event-news-'+'a'*32+'@mirea.ru>'
def job():return dict(job_id=1,token='b'*32,message_id=ID,recipient=RECIPIENT,
    title='Исправленный заголовок',text='Первый абзац новости.\n\nВторой абзац новости.',subject='Новость каф. НЭ Тема',
    changes=['Исправлена пунктуация.'],photos=[])


class ContentTests(TestCase):
    def test_report_title_paragraphs_and_attachment_order(self):
        message,note=prepare_message(job(),[('Фото.jpg','image/jpeg',b'jpeg')])
        html=message.get_body(preferencelist=('html',)).get_content()
        self.assertLess(html.index('Отчёт о проверке текста'),html.index('<b>Исправленный заголовок</b>'))
        self.assertIn('<p>Первый абзац новости.</p>',html)
        self.assertEqual([p.get_filename()for p in message.iter_attachments()],['Фото.jpg'])
        self.assertEqual(message['From'],'iripnews@mirea.ru');self.assertEqual(message['To'],RECIPIENT);self.assertEqual(note,'')
    def test_plain_source_html_is_escaped(self):
        item=job();item['title']='<script>example</script>'
        message,_=prepare_message(item,[])
        self.assertNotIn('<script>',message.get_body(preferencelist=('html',)).get_content())
    def test_only_fixed_recipient_allowed(self):
        item=job();item['recipient']='other@example.org'
        with self.assertRaises(ValueError):prepare_message(item,[])
    def test_photo_count_limit(self):
        with self.assertRaises(ValueError):prepare_message(job(),[('x.jpg','image/jpeg',b'x')]*11)
    def test_fifty_mib_input_limit(self):
        from src.services.event_news_content import RAW_LIMIT
        self.assertEqual(RAW_LIMIT,50*1024*1024)
    def test_actual_heic_decode_and_jpeg_optimization(self):
        import pillow_heif
        from src.services.event_news_content import jpeg_photo
        pillow_heif.register_heif_opener()
        image=Image.frombytes('RGB',(512,512),os.urandom(512*512*3));buffer=BytesIO()
        image.save(buffer,format='HEIF',quality=100)
        converted=jpeg_photo(('Фото.heic','image/heic',buffer.getvalue()),512,75)
        self.assertEqual(converted[1],'image/jpeg')
        self.assertLess(len(converted[2]),len(buffer.getvalue()))
        self.assertEqual(Image.open(BytesIO(converted[2])).size,(512,512))
    def test_real_pillow_oversize_reduction(self):
        image=Image.frombytes('RGB',(512,512),os.urandom(512*512*3));buffer=BytesIO();image.save(buffer,format='PNG')
        message,note=prepare_message(job(),[('noise.png','image/png',buffer.getvalue())],limit=450000)
        self.assertLessEqual(len(message.as_bytes(policy=policy.SMTP)),450000)
        self.assertTrue(note);self.assertEqual(next(message.iter_attachments()).get_content_type(),'image/jpeg')


def reply(text='https://www.mirea.ru/news/example/',sender=RECIPIENT,reference=ID,html=False):
    message=EmailMessage();message['From']=sender;message['To']='iripnews@mirea.ru';message['In-Reply-To']=reference
    message.set_content(text,subtype='html'if html else'plain');return message.as_bytes()


class ReplyTests(TestCase):
    def test_reference_and_official_link(self):
        result=match_reply(reply(),[job()]);self.assertEqual(result['job_id'],1)
        self.assertEqual(result['url'],'https://www.mirea.ru/news/example/')
    def test_wrong_sender_and_unknown_reference_rejected(self):
        self.assertIsNone(match_reply(reply(sender='other@mirea.ru'),[job()]))
        self.assertIsNone(match_reply(reply(reference='<other@mirea.ru>'),[job()]))
    def test_ambiguous_links_or_jobs_rejected(self):
        self.assertIsNone(match_reply(reply('https://mirea.ru/news/a/ https://mirea.ru/news/b/'),[job()]))
        second=job();second.update(job_id=2,message_id='<event-news-'+'c'*32+'@mirea.ru>')
        self.assertIsNone(match_reply(reply(reference=ID+' '+second['message_id']),[job(),second]))
    def test_offsite_and_non_news_paths_rejected(self):
        for value in ['https://mirea.ru.evil/news/a/','https://mirea.ru/structure/a/','http://mirea.ru/news/a/','https://mirea.ru@evil.org/news/a/','https://mirea.ru:444/news/a/','https://evil.org/?https://mirea.ru/news/a/']:
            self.assertIsNone(official_url(value));self.assertIsNone(match_reply(reply(value),[job()]))
    def test_html_link_and_references(self):
        raw=reply('<a href="https://mirea.ru/news/example/">Новость</a>',html=True)
        self.assertEqual(match_reply(raw,[job()])['url'],'https://www.mirea.ru/news/example/')
    def test_imap_is_readonly_and_uses_peek(self):
        calls=[]
        class Mail:
            def __init__(self,*args,**kwargs):self.assert_context=kwargs['ssl_context'];calls.append(('tls',self.assert_context.verify_mode))
            def login(self,sender,password):calls.append(('login',sender));return'OK',[]
            def select(self,folder,readonly):calls.append(('select',folder,readonly));return'OK',[]
            def uid(self,command,*args):
                calls.append((command,*args))
                return('OK',[b'10'])if command=='SEARCH'else('OK',[(b'10',reply())])
            def logout(self):calls.append(('logout',));return'BYE',[]
        self.assertEqual(len(read_replies('fake-test-secret',[job()],factory=Mail)),1)
        self.assertIn(('select','INBOX',True),calls)
        self.assertEqual(calls[0],('tls',ssl.CERT_REQUIRED))
        self.assertTrue(any('BODY.PEEK' in str(c)for c in calls));self.assertFalse(any(c[0]in{'STORE','APPEND','EXPUNGE'}for c in calls))


class Api:
    def __init__(self):self.calls=[];self.job=job();self.fail_intent=False;self.fail_receipt_once=False
    async def call(self,method,path,body=None):
        self.calls.append((path,body))
        if path=='/claim':value=self.job;self.job=None;return value
        if path=='/intent'and self.fail_intent:raise httpx.ConnectError('mock')
        if path=='/receipt'and self.fail_receipt_once:self.fail_receipt_once=False;raise httpx.ConnectError('mock')
        return {'accepted':True}


class Storage:
    def __init__(self):self.database=self;self.commits=0
    @asynccontextmanager
    async def session(self):yield self
    async def commit(self):self.commits+=1


class WorkerTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=TemporaryDirectory();self.journal=svc.Journal(self.tmp.name);self.api=Api();self.storage=Storage();self.sent=0;self.archived=0
        self.status='smtp_accepted'
        def submit(*args):self.sent+=1;return SmtpResult(self.status)
        def archive(*args):self.archived+=1;return ArchiveResult('saved')
        self.worker=svc.EventNewsWorker(self.storage,self.api,None,SmtpConfig(password='test-only'),self.journal,submit=submit,archive=archive)
        self.quota=N(allowed=True,quota_date=date.today(),resets_at=datetime.now(UTC)+timedelta(days=1))
        async def reserve(*args):return self.quota
        self.patch=patch.object(svc,'reserve_recipient',reserve);self.patch.start()
    async def asyncTearDown(self):self.patch.stop();self.journal.lock.close();self.tmp.cleanup()
    async def test_reply_pagination_rotates_persistently(self):
        calls=[];batches=[]
        class Pages:
            async def call(self,method,path,body=None):
                cursor=int(path.split('after_id=')[1]);calls.append(cursor)
                return {'items':[{'job_id':cursor+1}], 'next_after':cursor+100 if cursor<1100 else None}
        self.worker.api=Pages();self.worker.replies=lambda password,items:batches.append([x['job_id']for x in items])or[]
        await self.worker.check_replies()
        self.assertEqual(calls,list(range(0,1000,100)))
        self.assertEqual((self.journal.root/'.reply-cursor').read_text(),'1000')
        self.worker.next_reply_check=0;await self.worker.check_replies()
        self.assertEqual(calls[-2:],[1000,1100]);self.assertEqual(batches[-1],[1001,1101])
        self.assertEqual((self.journal.root/'.reply-cursor').read_text(),'0')
        self.assertEqual(list(self.journal.rows()),[])
    async def test_reply_pagination_rejects_stuck_cursor(self):
        class Pages:
            async def call(self,*args):return {'items':[], 'next_after':0}
        self.worker.api=Pages()
        with self.assertRaises(ValueError):await self.worker.check_replies()
    async def test_accepted_is_archived_and_never_resent(self):
        await self.worker.send_one();await self.worker.recover()
        self.assertEqual((self.sent,self.archived),(1,1));self.assertEqual(self.storage.commits,1)
        self.assertEqual(next(self.journal.rows())['stage'],'complete')
    async def test_uncertain_submission_has_no_retry(self):
        self.status='unknown';await self.worker.send_one();await self.worker.recover();await self.worker.recover()
        self.assertEqual(self.sent,1);self.assertEqual(self.archived,0)
        self.assertEqual(next(self.journal.rows())['receipt']['status'],'unknown')
    async def test_lost_intent_ack_does_not_send(self):
        self.api.fail_intent=True;await self.worker.send_one();await self.worker.recover()
        self.assertEqual(self.sent,0);self.assertEqual(next(self.journal.rows())['receipt']['status'],'unknown')
    async def test_lost_receipt_only_retries_receipt_archive(self):
        self.api.fail_receipt_once=True
        with self.assertRaises(httpx.ConnectError):await self.worker.send_one()
        await self.worker.recover();self.assertEqual((self.sent,self.archived),(1,1))
    async def test_crash_after_intent_never_resubmits(self):
        row={k:job()[k]for k in ['job_id','token','message_id']};row.update(stage='intent',receipt_acknowledged=False);self.journal.save(row)
        await self.worker.recover();self.assertEqual(self.sent,0)
        self.assertEqual(next(self.journal.rows())['receipt']['status'],'unknown')
    async def test_quota_defers_before_intent_and_smtp(self):
        self.quota.allowed=False;await self.worker.send_one()
        self.assertEqual(self.sent,0);self.assertFalse(any(x[0]=='/intent'for x in self.api.calls))
        self.assertEqual(next(self.journal.rows())['receipt']['status'],'retrying')


class PhotoTests(IsolatedAsyncioTestCase):
    def files(self,data):
        class Response:
            async def __aenter__(self):return self
            async def __aexit__(self,*args):pass
            def raise_for_status(self):pass
            async def aiter_bytes(self):yield data
        return N(base_url='http://mock',_headers=lambda:{},client=N(stream=lambda *a,**kw:Response()))
    def item(self):return dict(id=1,size=4,name='Фото.jpg',content_type='image/jpeg',sha256=hashlib.sha256(b'test').hexdigest())
    async def test_exact_photo_snapshot(self):
        self.assertEqual(await svc.photo_bytes(self.files(b'test'),[self.item()]),[('Фото.jpg','image/jpeg',b'test')])
    async def test_changed_photo_hash_blocks_preparation(self):
        with self.assertRaises(ValueError):await svc.photo_bytes(self.files(b'edit'),[self.item()])
    async def test_stream_cannot_exceed_declared_size(self):
        item=self.item();item['size']=3
        with self.assertRaises(ValueError):await svc.photo_bytes(self.files(b'test'),[item])


if __name__=='__main__':main(verbosity=2)
