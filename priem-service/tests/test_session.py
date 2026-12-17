from __future__ import annotations

import sys
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core.session import db_backend_kind


class SessionKindTest(unittest.TestCase):
    def test_backend_kind_is_known(self) -> None:
        self.assertIn(db_backend_kind(), {"sqlite", "postgresql"})
