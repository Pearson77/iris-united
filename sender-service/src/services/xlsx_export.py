
from __future__ import annotations

import io
from zipfile import ZIP_DEFLATED, ZipFile


Sheet = tuple[str, list[str], list[list[object]]]

_INVALID_SHEET_CHARS = set(r"[]:*?/\\")


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _col_name(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def _sanitize_sheet_name(name: str, used: set[str], fallback: str) -> str:
    cleaned = "".join(
        " " if ch in _INVALID_SHEET_CHARS else ch for ch in (name or "")
    ).strip()
    if not cleaned:
        cleaned = fallback
    cleaned = cleaned[:31]
    base = cleaned
    suffix = 2
    while cleaned.lower() in used:
        cleaned = f"{base[:28]} {suffix}"
        suffix += 1
    used.add(cleaned.lower())
    return cleaned


def _cell_xml(ref: str, value: object, *, style: int | None = None) -> str:
    style_attr = f' s="{style}"' if style is not None else ""
    if value is None or value == "":
        return f'<c r="{ref}"{style_attr} t="inlineStr"><is><t></t></is></c>'
    if isinstance(value, bool):
        value = "Да" if value else "Нет"
    if isinstance(value, (int, float)):
        return f'<c r="{ref}"{style_attr}><v>{value}</v></c>'
    escaped = _escape(str(value))
    return f'<c r="{ref}"{style_attr} t="inlineStr"><is><t xml:space="preserve">{escaped}</t></is></c>'


_MIN_COL_WIDTH = 12
_MAX_COL_WIDTH = 60


def _column_widths(headers: list[str], rows: list[list[object]]) -> list[int]:
    col_count = max((len(row) for row in rows), default=0)
    col_count = max(col_count, len(headers))
    widths: list[int] = []
    for ci in range(col_count):
        longest = len(str(headers[ci])) if ci < len(headers) else 0
        for row in rows:
            if ci < len(row) and row[ci] not in (None, ""):
                longest = max(
                    longest, *(len(line) for line in str(row[ci]).split("\n"))
                )
        widths.append(min(max(longest + 2, _MIN_COL_WIDTH), _MAX_COL_WIDTH))
    return widths


def _cols_xml(widths: list[int]) -> str:
    if not widths:
        return ""
    entries = "".join(
        f'<col min="{i + 1}" max="{i + 1}" width="{width}" customWidth="1"/>'
        for i, width in enumerate(widths)
    )
    return f"<cols>{entries}</cols>"


def _sheet_xml(headers: list[str], rows: list[list[object]]) -> str:
    row_xml: list[str] = []

    row_xml.append('<row r="1">')
    for ci, header in enumerate(headers):
        row_xml.append(_cell_xml(f"{_col_name(ci)}1", header, style=1))
    row_xml.append("</row>")

    for ri, row in enumerate(rows, start=2):
        row_xml.append(f'<row r="{ri}">')
        for ci, value in enumerate(row):
            row_xml.append(_cell_xml(f"{_col_name(ci)}{ri}", value))
        row_xml.append("</row>")

    freeze = (
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        "</sheetView></sheetViews>"
    )

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        + freeze
        + _cols_xml(_column_widths(headers, rows))
        + "<sheetData>"
        + "".join(row_xml)
        + "</sheetData></worksheet>"
    )


_STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<fonts count="2">'
    '<font><sz val="11"/><name val="Calibri"/></font>'
    '<font><sz val="11"/><name val="Calibri"/><b/></font>'
    "</fonts>"
    '<fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="2">'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
    "</cellXfs>"
    "</styleSheet>"
)


def build_xlsx(sheets: list[Sheet]) -> bytes:
    if not sheets:
        raise ValueError("At least one sheet is required")

    used_names: set[str] = set()
    resolved = [
        (_sanitize_sheet_name(title, used_names, f"Лист {idx}"), headers, rows)
        for idx, (title, headers, rows) in enumerate(sheets, start=1)
    ]

    workbook_sheets = "".join(
        f'<sheet name="{_escape(name)}" sheetId="{idx}" r:id="rId{idx}"/>'
        for idx, (name, _headers, _rows) in enumerate(resolved, start=1)
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{workbook_sheets}</sheets></workbook>"
    )

    styles_rid = len(resolved) + 1
    wb_rels_items = "".join(
        f'<Relationship Id="rId{idx}"'
        ' Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"'
        f' Target="worksheets/sheet{idx}.xml"/>'
        for idx in range(1, len(resolved) + 1)
    )
    wb_rels_items += (
        f'<Relationship Id="rId{styles_rid}"'
        ' Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"'
        ' Target="styles.xml"/>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{wb_rels_items}</Relationships>"
    )

    sheet_overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{idx}.xml"'
        ' ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for idx in range(1, len(resolved) + 1)
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml"'
        ' ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml"'
        ' ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        f"{sheet_overrides}</Types>"
    )

    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1"'
        ' Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"'
        ' Target="xl/workbook.xml"/>'
        "</Relationships>"
    )

    buffer = io.BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", root_rels)
        archive.writestr("xl/workbook.xml", workbook_xml)
        archive.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        archive.writestr("xl/styles.xml", _STYLES_XML)
        for idx, (_name, headers, rows) in enumerate(resolved, start=1):
            archive.writestr(f"xl/worksheets/sheet{idx}.xml", _sheet_xml(headers, rows))
    return buffer.getvalue()


def profile_hyperlinks(content: bytes, sheet: int, links: dict[str, str]) -> bytes:
    """Real hyperlinks to canonical platform cards, without Excel formulas."""
    import re
    import xml.etree.ElementTree as ET
    if not links:
        return content
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    package = "http://schemas.openxmlformats.org/package/2006/relationships"
    output = io.BytesIO()
    with ZipFile(io.BytesIO(content)) as source, ZipFile(output, "w", ZIP_DEFLATED) as target:
        root = ET.fromstring(source.read(f"xl/worksheets/sheet{sheet}.xml"))
        container = ET.SubElement(root, "{" + main + "}hyperlinks")
        relations = ET.Element("{" + package + "}Relationships")
        for cell, url in links.items():
            if not re.fullmatch(r"https://irip24[.]ru/structure/(students|employees)/[1-9][0-9]*", url):
                continue
            rid = f"profile{len(relations) + 1}"
            ET.SubElement(container, "{" + main + "}hyperlink", {"ref": cell, "{" + rel + "}id": rid})
            ET.SubElement(relations, "{" + package + "}Relationship", {"Id": rid, "Type": rel + "/hyperlink", "Target": url, "TargetMode": "External"})
        for entry in source.infolist():
            target.writestr(entry, ET.tostring(root, encoding="utf-8", xml_declaration=True) if entry.filename == f"xl/worksheets/sheet{sheet}.xml" else source.read(entry.filename))
        target.writestr(f"xl/worksheets/_rels/sheet{sheet}.xml.rels", ET.tostring(relations, encoding="utf-8", xml_declaration=True))
    return output.getvalue()
