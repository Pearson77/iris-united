from __future__ import annotations

import sys
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from domain.metrics import map_entrant_row


class MapperTest(unittest.TestCase):
    def test_maps_accepted_and_original_flags(self) -> None:
        raw = {
            "id": "123",
            "priority": 1,
            "accepted": 1,
            "iHP": 1,
            "iHPO": 0,
            "needDormitory": 0,
            "appOriginalCount": 1,
        }
        entrant = map_entrant_row(raw)
        self.assertTrue(entrant.has_consent)
        self.assertTrue(entrant.has_original)
        self.assertEqual(1, entrant.priority)
        self.assertEqual([], entrant.verification_notes)

    def test_marks_verification_when_original_semantics_conflict(self) -> None:
        raw = {
            "id": "124",
            "priority": 2,
            "accepted": False,
            "iHP": 0,
            "iHPO": 0,
            "appOriginalCount": 1,
        }
        entrant = map_entrant_row(raw)
        self.assertFalse(entrant.has_consent)
        self.assertFalse(entrant.has_original)
        self.assertTrue(entrant.verification_notes)
