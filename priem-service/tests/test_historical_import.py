from __future__ import annotations

import sys
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from infrastructure.parsers.historical_import import import_historical_file


def _write_minimal_xlsx(path: Path) -> None:
    shared_strings = [
        "year",
        "snapshot_date",
        "direction_name",
        "metric_key",
        "metric_value",
        "2024",
        "2024-06-27",
        "Fullstack",
        "total_applications",
        "10",
    ]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
            <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
              <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
              <Default Extension="xml" ContentType="application/xml"/>
              <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
              <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
              <Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>
            </Types>""",
        )
        zf.writestr(
            "_rels/.rels",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
            <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
              <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
            </Relationships>""",
        )
        zf.writestr(
            "xl/workbook.xml",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
            <workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
                      xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
              <sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets>
            </workbook>""",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
            <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
              <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
              <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>
            </Relationships>""",
        )
        shared_xml = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="10" uniqueCount="10">',
        ]
        for item in shared_strings:
            shared_xml.append(f"<si><t>{item}</t></si>")
        shared_xml.append("</sst>")
        zf.writestr("xl/sharedStrings.xml", "".join(shared_xml))
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
            <worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
              <sheetData>
                <row r="1">
                  <c r="A1" t="s"><v>0</v></c>
                  <c r="B1" t="s"><v>1</v></c>
                  <c r="C1" t="s"><v>2</v></c>
                  <c r="D1" t="s"><v>3</v></c>
                  <c r="E1" t="s"><v>4</v></c>
                </row>
                <row r="2">
                  <c r="A2" t="s"><v>5</v></c>
                  <c r="B2" t="s"><v>6</v></c>
                  <c r="C2" t="s"><v>7</v></c>
                  <c r="D2" t="s"><v>8</v></c>
                  <c r="E2" t="s"><v>9</v></c>
                </row>
              </sheetData>
            </worksheet>""",
        )


class HistoricalImportTest(unittest.TestCase):
    def test_imports_xlsx_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "baseline.xlsx"
            _write_minimal_xlsx(path)
            imported = import_historical_file(path)
        self.assertEqual("baseline.xlsx", imported.file_name)
        self.assertEqual(1, len(imported.rows))
        self.assertEqual(2024, imported.rows[0].year)
        self.assertEqual("Fullstack", imported.rows[0].direction_name)
        self.assertEqual(10.0, imported.rows[0].metric_value)

    def test_imports_csv_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "baseline.csv"
            path.write_text(
                "year,snapshot_date,direction_name,metric_key,metric_value,direction_source_id\n"
                "2023,2023-06-27,Fullstack,total_applications,8,src-1\n",
                encoding="utf-8",
            )
            imported = import_historical_file(path)
        self.assertEqual("baseline.csv", imported.file_name)
        self.assertEqual(1, len(imported.rows))
        self.assertEqual(2023, imported.rows[0].year)
        self.assertEqual("src-1", imported.rows[0].direction_source_id)
        self.assertEqual(8.0, imported.rows[0].metric_value)
        # Без колонки admission_type строки считаются бюджетными.
        self.assertEqual("budget", imported.rows[0].admission_type)

    def test_imports_csv_paid_admission_type(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "paid.csv"
            path.write_text(
                "year,snapshot_date,direction_name,metric_key,metric_value,admission_type\n"
                "2025,2025-07-20,Fullstack,plan,12,paid\n",
                encoding="utf-8",
            )
            imported = import_historical_file(path)
        self.assertEqual(1, len(imported.rows))
        self.assertEqual("paid", imported.rows[0].admission_type)
