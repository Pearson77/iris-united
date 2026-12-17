import hashlib
import unittest
from types import SimpleNamespace as N
from urllib.parse import unquote,quote
from xml.sax.saxutils import escape
import httpx
from pydantic import ValidationError
from src.services.event_news_cleanup import cleanup_event_news_assets,news_folder
from src.services.file_service import FileError
from src.repositories.nextcloud_storage import NextCloudStorage,NextCloudError,NextCloudConflict
from src.routers.internal import CleanupEventNewsAssets

FOLDER='НЭ/2026 Тест/Новость/'+'a'*32
PARENT=FOLDER.rsplit('/',1)[0]
def registered(id,name,data=b'image',**extra):
    return N(id=id,object_key=FOLDER+'/'+name,owner_service='events',category='event',backend='nextcloud',
             size_bytes=len(data),checksum_sha256=hashlib.sha256(data).hexdigest(),**extra)

class CloudFixture:
    def __init__(self,files=None,exists=True):
        self.files=dict(files or {});self.exists=exists;self.version=1;self.calls=[]
        self.parent_exists=False;self.other_jobs=[];self.collection_etag_unsupported=False
        self.fail_delete_once=False;self.conflict_file=False;self.race_folder=False
        self.client=httpx.AsyncClient(transport=httpx.MockTransport(self.handle))
        self.cloud=NextCloudStorage(base_url='https://fixture.invalid',username='fixture',app_password='fixture',root_path='Root',client=self.client)
    def href(self,path):return '/remote.php/dav/files/fixture/Root/'+quote(path,safe='/')
    def props(self,path,etag,collection=False):
        resource='<d:collection/>'if collection else''
        return '<d:response><d:href>'+escape(self.href(path))+'</d:href><d:propstat><d:prop><d:getetag>'+escape(etag)+'</d:getetag><d:resourcetype>'+resource+'</d:resourcetype></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>'
    def handle(self,req):
        path=unquote(req.url.path).removeprefix('/remote.php/dav/files/fixture/Root/');self.calls.append((req.method,path,dict(req.headers)))
        if req.method=='PROPFIND':
            assert req.headers['Depth']=='1'
            if path==PARENT:
                if not self.parent_exists:return httpx.Response(404)
                data=self.props(PARENT,'"parent-1"',True)
                for name in self.other_jobs:data+=self.props(PARENT+'/'+name,'"other"',True)
                if self.exists:data+=self.props(FOLDER,'"current"',True)
                return httpx.Response(207,content=('<d:multistatus xmlns:d="DAV:">'+data+'</d:multistatus>').encode())
            if not self.exists:return httpx.Response(404)
            data=self.props(FOLDER,f'"dir-{self.version}"',True)
            for name,(content,etag)in self.files.items():data+=self.props(FOLDER+'/'+name,etag)
            return httpx.Response(207,content=('<d:multistatus xmlns:d="DAV:">'+data+'</d:multistatus>').encode())
        name=path.removeprefix(FOLDER+'/')
        if req.method=='GET':
            if name not in self.files:return httpx.Response(404)
            content,etag=self.files[name]
            if req.headers.get('If-Match')!=etag:return httpx.Response(412)
            return httpx.Response(200,content=content)
        if req.method=='DELETE':
            assert req.headers.get('If-Match')!='*'
            if path==PARENT:
                assert req.headers['If-Match']=='"parent-1"'
                assert not self.exists and not self.other_jobs
                self.parent_exists=False;return httpx.Response(204)
            if path==FOLDER:
                if self.collection_etag_unsupported and 'If-Match'in req.headers:return httpx.Response(412)
                if self.race_folder:
                    self.files['foreign.txt']=(b'keep','"foreign"');self.version+=1;self.race_folder=False
                if 'If-Match'in req.headers and req.headers['If-Match']!=f'"dir-{self.version}"':return httpx.Response(412)
                if self.files:return httpx.Response(409)
                self.exists=False;return httpx.Response(204)
            if name not in self.files:return httpx.Response(404)
            if self.conflict_file:return httpx.Response(412)
            if req.headers['If-Match']!=self.files[name][1]:return httpx.Response(412)
            del self.files[name];self.version+=1
            if self.fail_delete_once:
                self.fail_delete_once=False;raise httpx.ReadTimeout('lost ACK',request=req)
            return httpx.Response(204)
        raise AssertionError(req.method)
    async def close(self):await self.client.aclose()

class Session:
    def __init__(self,rows):self.rows=rows;self.statements=[]
    async def scalars(self,statement):self.statements.append(statement);return N(all=lambda:self.rows)
class Repo:
    def __init__(self):self.deleted=[]
    async def delete(self,row):self.deleted.append(row.id)

class CleanupTests(unittest.IsolatedAsyncioTestCase):
    async def fixture(self,rows,files=None,exists=True):
        cloud=CloudFixture(files,exists);self.addAsyncCleanup(cloud.close)
        service=N(session=Session(rows),repo=Repo(),_require_nextcloud=lambda:cloud.cloud)
        return service,cloud
    async def test_owned_file_and_empty_folder_deleted_with_etags(self):
        service,cloud=await self.fixture([registered(1,'photo.jpg')],{'photo.jpg':(b'image','"photo"')})
        result=await cleanup_event_news_assets(service,FOLDER)
        self.assertTrue(result['folder_removed']);self.assertEqual(service.repo.deleted,[1])
        self.assertTrue(all(path==PARENT or path==FOLDER or path.startswith(FOLDER+'/')for method,path,headers in cloud.calls))
    async def test_empty_news_parent_is_deleted_conditionally(self):
        service,cloud=await self.fixture([]);cloud.parent_exists=True
        await cleanup_event_news_assets(service,FOLDER)
        self.assertFalse(cloud.parent_exists)
        self.assertEqual([path for method,path,_ in cloud.calls if method=='DELETE'],[FOLDER,PARENT])
    async def test_sabredav_unsupported_etag_rechecks_then_removes_empty_folder(self):
        service,cloud=await self.fixture([registered(1,'photo.jpg')],{'photo.jpg':(b'image','"photo"')});cloud.collection_etag_unsupported=True
        result=await cleanup_event_news_assets(service,FOLDER)
        self.assertTrue(result['folder_removed']);self.assertEqual(service.repo.deleted,[1])
        self.assertEqual(cloud.files,{})
        self.assertTrue(all(headers.get('if-match')for method,path,headers in cloud.calls if method=='DELETE'and path.startswith(FOLDER+'/')))
        self.assertFalse(cloud.exists)
    async def test_other_job_folder_keeps_news_parent(self):
        service,cloud=await self.fixture([]);cloud.parent_exists=True;cloud.other_jobs=['b'*32]
        await cleanup_event_news_assets(service,FOLDER)
        self.assertTrue(cloud.parent_exists)
        self.assertEqual([path for method,path,_ in cloud.calls if method=='DELETE'],[FOLDER])
    async def test_unknown_physical_child_is_preserved(self):
        service,cloud=await self.fixture([registered(1,'photo.jpg')],{'photo.jpg':(b'image','"photo"'),'manual.txt':(b'keep','"manual"')})
        result=await cleanup_event_news_assets(service,FOLDER)
        self.assertFalse(result['folder_removed']);self.assertEqual(result['retained_unmanaged_children'],1)
        self.assertIn('manual.txt',cloud.files);self.assertTrue(cloud.exists)
    async def test_registry_orphan_after_lost_upload_ack_is_included(self):
        service,cloud=await self.fixture([registered(1,'one.jpg'),registered(2,'orphan.jpg')],{'one.jpg':(b'image','"one"'),'orphan.jpg':(b'image','"orphan"')})
        result=await cleanup_event_news_assets(service,FOLDER,[1])
        self.assertEqual(result['files_deleted'],2);self.assertEqual(service.repo.deleted,[1,2])
    async def test_foreign_registry_owner_blocks_before_cloud(self):
        row=registered(1,'photo.jpg');row.owner_service='requests'
        service,cloud=await self.fixture([row])
        with self.assertRaises(FileError):await cleanup_event_news_assets(service,FOLDER)
        self.assertEqual(cloud.calls,[]);self.assertEqual(service.repo.deleted,[])
    async def test_signed_documents_category_never_deleted(self):
        row=registered(1,'scan.pdf');row.category='event_official';service,cloud=await self.fixture([row])
        with self.assertRaises(FileError):await cleanup_event_news_assets(service,FOLDER)
        self.assertEqual(cloud.calls,[])
    async def test_outside_registry_id_never_deleted(self):
        row=registered(1,'photo.jpg');row.object_key='НЭ/2026 Тест/scan.pdf';service,cloud=await self.fixture([row])
        with self.assertRaises(FileError):await cleanup_event_news_assets(service,FOLDER,[1])
        self.assertEqual(cloud.calls,[])
    async def test_nested_registered_object_never_deleted(self):
        row=registered(1,'sub/photo.jpg');service,cloud=await self.fixture([row])
        with self.assertRaises(FileError):await cleanup_event_news_assets(service,FOLDER)
        self.assertEqual(cloud.calls,[])
    async def test_modified_bytes_are_preserved(self):
        service,cloud=await self.fixture([registered(1,'photo.jpg')],{'photo.jpg':(b'other','"photo"')})
        with self.assertRaises(NextCloudConflict):await cleanup_event_news_assets(service,FOLDER)
        self.assertFalse(any(method=='DELETE'for method,_,_ in cloud.calls));self.assertEqual(service.repo.deleted,[])
    async def test_etag_conflict_preserves_registry(self):
        service,cloud=await self.fixture([registered(1,'photo.jpg')],{'photo.jpg':(b'image','"photo"')});cloud.conflict_file=True
        with self.assertRaises(NextCloudConflict):await cleanup_event_news_assets(service,FOLDER)
        self.assertEqual(service.repo.deleted,[]);self.assertIn('photo.jpg',cloud.files)
    async def test_lost_delete_ack_can_be_retried_without_recursive_delete(self):
        service,cloud=await self.fixture([registered(1,'photo.jpg')],{'photo.jpg':(b'image','"photo"')});cloud.fail_delete_once=True
        with self.assertRaises(NextCloudError):await cleanup_event_news_assets(service,FOLDER)
        self.assertEqual(service.repo.deleted,[])
        result=await cleanup_event_news_assets(service,FOLDER)
        self.assertTrue(result['folder_removed']);self.assertEqual(service.repo.deleted,[1])
    async def test_new_child_race_blocks_folder_delete(self):
        service,cloud=await self.fixture([registered(1,'photo.jpg')],{'photo.jpg':(b'image','"photo"')});cloud.race_folder=True
        result=await cleanup_event_news_assets(service,FOLDER)
        self.assertFalse(result['folder_removed'])
        self.assertIn('foreign.txt',cloud.files);self.assertTrue(cloud.exists)
    async def test_already_absent_folder_is_idempotent(self):
        service,cloud=await self.fixture([registered(1,'photo.jpg')],exists=False)
        result=await cleanup_event_news_assets(service,FOLDER)
        self.assertTrue(result['folder_removed']);self.assertEqual(service.repo.deleted,[1])
        self.assertFalse(any(method=='DELETE'for method,_,_ in cloud.calls))
    async def test_empty_unregistered_folder_is_deleted_only_conditionally(self):
        service,cloud=await self.fixture([])
        result=await cleanup_event_news_assets(service,FOLDER)
        self.assertTrue(result['folder_removed']);self.assertEqual(service.repo.deleted,[])
    async def test_invalid_folder_shapes_rejected_before_db(self):
        service,cloud=await self.fixture([])
        for value in ['','НЭ','НЭ/2026 Тест','НЭ/2026 Тест/Новость',FOLDER+'/nested',FOLDER.replace('/Новость/','/../Новость/'),FOLDER.replace('a'*32,'short'),FOLDER.replace('2026 Тест','123')]:
            with self.assertRaises(FileError):await cleanup_event_news_assets(service,value)
        self.assertEqual(service.session.statements,[]);self.assertEqual(cloud.calls,[])
    async def test_unsafe_optional_ids_rejected(self):
        service,cloud=await self.fixture([])
        for ids in [[True],[-1],['1']]:
            with self.assertRaises(FileError):await cleanup_event_news_assets(service,FOLDER,ids)
        self.assertEqual(cloud.calls,[])
    def test_request_strict_ids_and_extra_fields(self):
        for data in [{'folder':FOLDER,'file_ids':[True]},{'folder':FOLDER,'file_ids':[-1]},{'folder':FOLDER,'all':True}]:
            with self.assertRaises(ValidationError):CleanupEventNewsAssets(**data)
    def test_exact_namespace_validator(self):self.assertEqual(news_folder(FOLDER),FOLDER)

if __name__=='__main__':unittest.main()
