import os,unittest
from unittest.mock import patch
from src.config import Settings
class CapTests(unittest.TestCase):
    def test_environment_100mb_caps_40mb(self):
        with patch.dict(os.environ,{'EVENTS_MAX_UPLOAD_BYTES':str(100*1024*1024)},clear=True):
            actual=Settings(_env_file=None)
            expected=Settings(_env_file=None,max_upload_bytes=40*1024*1024)
            self.assertEqual(actual.max_upload_bytes,40*1024*1024)
            self.assertEqual(actual.model_dump(),expected.model_dump())
    def test_lower_environment_limit_preserved(self):
        with patch.dict(os.environ,{'EVENTS_MAX_UPLOAD_BYTES':str(8*1024*1024)},clear=True):
            self.assertEqual(Settings(_env_file=None).max_upload_bytes,8*1024*1024)
if __name__=='__main__':unittest.main()
