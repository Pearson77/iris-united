import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
from fastapi import HTTPException
from src.routers import documents
from src.config import Settings

MIB=1024*1024
class BoundedFile:
    filename='fixture.pdf';content_type='application/pdf'
    def __init__(self,size):self.size=size;self.read_sizes=[]
    async def read(self,size=-1):
        self.read_sizes.append(size)
        if size<0:raise AssertionError('Unbounded read is forbidden')
        return b'x'*min(size,self.size)

class DocumentLimitTests(unittest.IsolatedAsyncioTestCase):
    async def attempt(self,size,configured):
        file=BoundedFile(size)
        with patch.object(documents,'_load_manageable',AsyncMock(return_value=(object(),object()))):
            with self.assertRaises(HTTPException)as caught:
                await documents.upload_document(1,file=file,kind='memo',order_type='',session=object(),
                    files_client=None,users_client=None,ai_client=None,
                    settings=SimpleNamespace(max_upload_bytes=configured),context=object())
        return file,caught.exception
    async def test_hard40cap_even_when_environment_higher(self):
        f,e=await self.attempt(100*MIB,100*MIB)
        self.assertEqual(e.status_code,413);self.assertIn('40 МБ',e.detail)
        self.assertEqual(f.read_sizes,[40*MIB+1])
    async def test_exact40passes_size_guard(self):
        f,e=await self.attempt(40*MIB,100*MIB)
        self.assertEqual(e.status_code,503);self.assertEqual(f.read_sizes,[40*MIB+1])
    async def test_lower_configured_limit_is_respected(self):
        f,e=await self.attempt(9*MIB,8*MIB)
        self.assertEqual(e.status_code,413);self.assertIn('8 МБ',e.detail)
        self.assertEqual(f.read_sizes,[8*MIB+1])
    async def test_small_file_continues_to_existing_storage_guard(self):
        f,e=await self.attempt(128,40*MIB)
        self.assertEqual(e.status_code,503);self.assertEqual(f.read_sizes,[40*MIB+1])
    async def test_empty_stays422(self):
        _,e=await self.attempt(0,40*MIB);self.assertEqual(e.status_code,422)
    async def test_bad_negative_setting_never_causes_unbounded_read(self):
        f,e=await self.attempt(128,-10);self.assertEqual(e.status_code,413);self.assertEqual(f.read_sizes,[1])
    def test_default40(self):self.assertEqual(Settings.model_fields['max_upload_bytes'].default,40*MIB)

if __name__=='__main__':unittest.main()
