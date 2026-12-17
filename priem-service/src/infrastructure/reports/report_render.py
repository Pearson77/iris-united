from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image, ImageDraw, ImageFont


LQ = chr(34)
LT = chr(60)
GT = chr(62)
AMP = chr(38)
SLASH = chr(47)


def _col_name(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def _cell_xml(ref: str, value: object) -> str:
    if value is None:
        return (
            LT
            + "c r="
            + LQ
            + ref
            + LQ
            + " t="
            + LQ
            + "inlineStr"
            + LQ
            + GT
            + LT
            + "is"
            + GT
            + LT
            + "t"
            + GT
            + LT
            + SLASH
            + "t"
            + GT
            + LT
            + SLASH
            + "is"
            + GT
            + LT
            + SLASH
            + "c"
            + GT
        )
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (
            LT
            + "c r="
            + LQ
            + ref
            + LQ
            + GT
            + LT
            + "v"
            + GT
            + str(value)
            + LT
            + SLASH
            + "v"
            + GT
            + LT
            + SLASH
            + "c"
            + GT
        )
    text = str(value)
    escaped = (
        text.replace(AMP, AMP + "amp;")
        .replace(LT, AMP + "lt;")
        .replace(GT, AMP + "gt;")
        .replace(LQ, AMP + "quot;")
    )
    return (
        LT
        + "c r="
        + LQ
        + ref
        + LQ
        + " t="
        + LQ
        + "inlineStr"
        + LQ
        + GT
        + LT
        + "is"
        + GT
        + LT
        + "t xml:space="
        + LQ
        + "preserve"
        + LQ
        + GT
        + escaped
        + LT
        + SLASH
        + "t"
        + GT
        + LT
        + SLASH
        + "is"
        + GT
        + LT
        + SLASH
        + "c"
        + GT
    )


def write_xlsx(path, title, headers, rows):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    row_list = list(rows)
    num_cols = len(headers)
    last_data_row = 2 + len(row_list)
    row_xml = []

    def cell(ref, val, style=None):
        """Записывает значение в ячейку отчёта."""
        is_delta = style is not None
        if is_delta:
            return (
                LT
                + "c r="
                + LQ
                + ref
                + LQ
                + " s="
                + LQ
                + str(style)
                + LQ
                + GT
                + LT
                + "v"
                + GT
                + str(val)
                + LT
                + SLASH
                + "v"
                + GT
                + LT
                + SLASH
                + "c"
                + GT
            )
        return _cell_xml(ref, val)

    # Title row
    row_xml.append(
        LT
        + "row r="
        + LQ
        + "1"
        + LQ
        + " ht="
        + LQ
        + "28"
        + LQ
        + " customHeight="
        + LQ
        + "1"
        + LQ
        + GT
        + LT
        + "c r="
        + LQ
        + "A1"
        + LQ
        + " t="
        + LQ
        + "inlineStr"
        + LQ
        + " s="
        + LQ
        + "3"
        + LQ
        + GT
        + LT
        + "is"
        + GT
        + LT
        + "t"
        + GT
        + title
        + LT
        + SLASH
        + "t"
        + GT
        + LT
        + SLASH
        + "is"
        + GT
        + LT
        + SLASH
        + "c"
        + GT
        + LT
        + SLASH
        + "row"
        + GT
    )

    # Header row
    row_xml.append(LT + "row r=" + LQ + "2" + LQ + GT)
    for idx, h in enumerate(headers):
        row_xml.append(
            LT
            + "c r="
            + LQ
            + _col_name(idx)
            + "2"
            + LQ
            + " t="
            + LQ
            + "inlineStr"
            + LQ
            + " s="
            + LQ
            + "4"
            + LQ
            + GT
            + LT
            + "is"
            + GT
            + LT
            + "t"
            + GT
            + str(h)
            + LT
            + SLASH
            + "t"
            + GT
            + LT
            + SLASH
            + "is"
            + GT
            + LT
            + SLASH
            + "c"
            + GT
        )
    row_xml.append(LT + SLASH + "row" + GT)

    # Data rows
    for ri, row in enumerate(row_list, start=3):
        row_xml.append(LT + "row r=" + LQ + str(ri) + LQ + GT)
        for ci, val in enumerate(row):
            is_delta = ci in {3, 5, 7, 9, 11, 13}
            if is_delta and isinstance(val, (int, float)) and not isinstance(val, bool):
                style = 1 if val > 0 else 2 if val < 0 else 0
                row_xml.append(cell(_col_name(ci) + str(ri), val, style))
            else:
                row_xml.append(_cell_xml(_col_name(ci) + str(ri), val))
        row_xml.append(LT + SLASH + "row" + GT)

    # Totals row
    tr = last_data_row + 1
    row_xml.append(LT + "row r=" + LQ + str(tr) + LQ + GT)
    for ci in range(num_cols):
        ref = _col_name(ci) + str(tr)
        if ci == 0:
            row_xml.append(_cell_xml(ref, "TOTAL"))
        else:
            vals = [r[ci] for r in row_list if isinstance(r[ci], (int, float))]
            if vals:
                row_xml.append(cell(ref, sum(vals), 3))
            else:
                row_xml.append(_cell_xml(ref, ""))
    row_xml.append(LT + SLASH + "row" + GT)

    sheet_xml = (
        "<?xml version="
        + LQ
        + "1.0"
        + LQ
        + " encoding="
        + LQ
        + "UTF-8"
        + LQ
        + " standalone="
        + LQ
        + "yes"
        + LQ
        + "?>"
        + LT
        + "worksheet xmlns="
        + LQ
        + "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        + LQ
        + GT
        + LT
        + "sheetViews"
        + GT
        + LT
        + "sheetView tabSelected="
        + LQ
        + "1"
        + LQ
        + " workbookViewId="
        + LQ
        + "0"
        + LQ
        + GT
        + LT
        + "pane ySplit="
        + LQ
        + "2"
        + LQ
        + " topLeftCell="
        + LQ
        + "A3"
        + LQ
        + " activePane="
        + LQ
        + "bottomLeft"
        + LQ
        + " state="
        + LQ
        + "frozen"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "sheetView"
        + GT
        + LT
        + SLASH
        + "sheetViews"
        + GT
        + LT
        + "sheetData"
        + GT
        + "".join(row_xml)
        + LT
        + SLASH
        + "sheetData"
        + GT
        # autoFilter обязан идти ПОСЛЕ sheetData: в схеме CT_Worksheet порядок
        # дочерних элементов фиксирован (sheetViews … sheetData … autoFilter).
        # Строгие читатели (Excel, встроенный просмотрщик MAX) при нарушении
        # порядка отбрасывают лист и показывают пустую таблицу.
        + LT
        + "autoFilter ref="
        + LQ
        + "A2:"
        + _col_name(num_cols - 1)
        + str(last_data_row)
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "worksheet"
        + GT
    )

    workbook_xml = (
        "<?xml version="
        + LQ
        + "1.0"
        + LQ
        + " encoding="
        + LQ
        + "UTF-8"
        + LQ
        + " standalone="
        + LQ
        + "yes"
        + LQ
        + "?>"
        + LT
        + "workbook xmlns="
        + LQ
        + "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        + LQ
        + " xmlns:r="
        + LQ
        + "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        + LQ
        + GT
        + LT
        + "sheets"
        + GT
        + LT
        + "sheet name="
        + LQ
        + "Report"
        + LQ
        + " sheetId="
        + LQ
        + "1"
        + LQ
        + " r:id="
        + LQ
        + "rId1"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "sheets"
        + GT
        + LT
        + SLASH
        + "workbook"
        + GT
    )

    styles_xml = (
        "<?xml version="
        + LQ
        + "1.0"
        + LQ
        + " encoding="
        + LQ
        + "UTF-8"
        + LQ
        + " standalone="
        + LQ
        + "yes"
        + LQ
        + "?>"
        + LT
        + "styleSheet xmlns="
        + LQ
        + "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        + LQ
        + GT
        + LT
        + "fonts count="
        + LQ
        + "5"
        + LQ
        + GT
        + LT
        + "font"
        + GT
        + LT
        + "sz val="
        + LQ
        + "11"
        + LQ
        + SLASH
        + GT
        + LT
        + "name val="
        + LQ
        + "Calibri"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "font"
        + GT
        + LT
        + "font"
        + GT
        + LT
        + "sz val="
        + LQ
        + "11"
        + LQ
        + SLASH
        + GT
        + LT
        + "name val="
        + LQ
        + "Calibri"
        + LQ
        + SLASH
        + GT
        + LT
        + "color rgb="
        + LQ
        + "FF1F7A3D"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "font"
        + GT
        + LT
        + "font"
        + GT
        + LT
        + "sz val="
        + LQ
        + "11"
        + LQ
        + SLASH
        + GT
        + LT
        + "name val="
        + LQ
        + "Calibri"
        + LQ
        + SLASH
        + GT
        + LT
        + "color rgb="
        + LQ
        + "FFA21D2E"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "font"
        + GT
        + LT
        + "font"
        + GT
        + LT
        + "sz val="
        + LQ
        + "14"
        + LQ
        + SLASH
        + GT
        + LT
        + "name val="
        + LQ
        + "Calibri"
        + LQ
        + SLASH
        + GT
        + LT
        + "b"
        + SLASH
        + GT
        + LT
        + "color rgb="
        + LQ
        + "FF122033"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "font"
        + GT
        + LT
        + "font"
        + GT
        + LT
        + "sz val="
        + LQ
        + "11"
        + LQ
        + SLASH
        + GT
        + LT
        + "name val="
        + LQ
        + "Calibri"
        + LQ
        + SLASH
        + GT
        + LT
        + "b"
        + SLASH
        + GT
        + LT
        + "color rgb="
        + LQ
        + "FFFFFFFF"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "font"
        + GT
        + LT
        + SLASH
        + "fonts"
        + GT
        + LT
        + "fills count="
        + LQ
        + "3"
        + LQ
        + GT
        + LT
        + "fill"
        + GT
        + LT
        + "patternFill patternType="
        + LQ
        + "none"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "fill"
        + GT
        + LT
        + "fill"
        + GT
        + LT
        + "patternFill patternType="
        + LQ
        + "gray125"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "fill"
        + GT
        + LT
        + "fill"
        + GT
        + LT
        + "patternFill patternType="
        + LQ
        + "solid"
        + LQ
        + GT
        + LT
        + "fgColor rgb="
        + LQ
        + "FF3460A4"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "patternFill"
        + GT
        + LT
        + SLASH
        + "fill"
        + GT
        + LT
        + SLASH
        + "fills"
        + GT
        + LT
        + "borders count="
        + LQ
        + "1"
        + LQ
        + GT
        + LT
        + "border"
        + GT
        + LT
        + "left"
        + SLASH
        + GT
        + LT
        + "right"
        + SLASH
        + GT
        + LT
        + "top"
        + SLASH
        + GT
        + LT
        + "bottom"
        + SLASH
        + GT
        + LT
        + "diagonal"
        + SLASH
        + GT
        + LT
        + SLASH
        + "border"
        + GT
        + LT
        + SLASH
        + "borders"
        + GT
        + LT
        + "cellStyleXfs count="
        + LQ
        + "1"
        + LQ
        + GT
        + LT
        + "xf numFmtId="
        + LQ
        + "0"
        + LQ
        + " fontId="
        + LQ
        + "0"
        + LQ
        + " fillId="
        + LQ
        + "0"
        + LQ
        + " borderId="
        + LQ
        + "0"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "cellStyleXfs"
        + GT
        + LT
        + "cellXfs count="
        + LQ
        + "5"
        + LQ
        + GT
        + LT
        + "xf numFmtId="
        + LQ
        + "0"
        + LQ
        + " fontId="
        + LQ
        + "0"
        + LQ
        + " fillId="
        + LQ
        + "0"
        + LQ
        + " borderId="
        + LQ
        + "0"
        + LQ
        + " xfId="
        + LQ
        + "0"
        + LQ
        + SLASH
        + GT
        + LT
        + "xf numFmtId="
        + LQ
        + "0"
        + LQ
        + " fontId="
        + LQ
        + "1"
        + LQ
        + " fillId="
        + LQ
        + "0"
        + LQ
        + " borderId="
        + LQ
        + "0"
        + LQ
        + " xfId="
        + LQ
        + "0"
        + LQ
        + SLASH
        + GT
        + LT
        + "xf numFmtId="
        + LQ
        + "0"
        + LQ
        + " fontId="
        + LQ
        + "2"
        + LQ
        + " fillId="
        + LQ
        + "0"
        + LQ
        + " borderId="
        + LQ
        + "0"
        + LQ
        + " xfId="
        + LQ
        + "0"
        + LQ
        + SLASH
        + GT
        + LT
        + "xf numFmtId="
        + LQ
        + "0"
        + LQ
        + " fontId="
        + LQ
        + "3"
        + LQ
        + " fillId="
        + LQ
        + "0"
        + LQ
        + " borderId="
        + LQ
        + "0"
        + LQ
        + " xfId="
        + LQ
        + "0"
        + LQ
        + SLASH
        + GT
        + LT
        + "xf numFmtId="
        + LQ
        + "0"
        + LQ
        + " fontId="
        + LQ
        + "4"
        + LQ
        + " fillId="
        + LQ
        + "2"
        + LQ
        + " borderId="
        + LQ
        + "0"
        + LQ
        + " xfId="
        + LQ
        + "0"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "cellXfs"
        + GT
        + LT
        + SLASH
        + "styleSheet"
        + GT
    )

    ct = (
        "<?xml version="
        + LQ
        + "1.0"
        + LQ
        + " encoding="
        + LQ
        + "UTF-8"
        + LQ
        + " standalone="
        + LQ
        + "yes"
        + LQ
        + "?>"
        + LT
        + "Types xmlns="
        + LQ
        + "http://schemas.openxmlformats.org/package/2006/content-types"
        + LQ
        + GT
        + LT
        + "Default Extension="
        + LQ
        + "rels"
        + LQ
        + " ContentType="
        + LQ
        + "application/vnd.openxmlformats-package.relationships+xml"
        + LQ
        + SLASH
        + GT
        + LT
        + "Default Extension="
        + LQ
        + "xml"
        + LQ
        + " ContentType="
        + LQ
        + "application/xml"
        + LQ
        + SLASH
        + GT
        + LT
        + "Override PartName="
        + LQ
        + "/xl/workbook.xml"
        + LQ
        + " ContentType="
        + LQ
        + "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
        + LQ
        + SLASH
        + GT
        + LT
        + "Override PartName="
        + LQ
        + "/xl/styles.xml"
        + LQ
        + " ContentType="
        + LQ
        + "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"
        + LQ
        + SLASH
        + GT
        + LT
        + "Override PartName="
        + LQ
        + "/xl/worksheets/sheet1.xml"
        + LQ
        + " ContentType="
        + LQ
        + "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "Types"
        + GT
    )

    rels = (
        "<?xml version="
        + LQ
        + "1.0"
        + LQ
        + " encoding="
        + LQ
        + "UTF-8"
        + LQ
        + " standalone="
        + LQ
        + "yes"
        + LQ
        + "?>"
        + LT
        + "Relationships xmlns="
        + LQ
        + "http://schemas.openxmlformats.org/package/2006/relationships"
        + LQ
        + GT
        + LT
        + "Relationship Id="
        + LQ
        + "rId1"
        + LQ
        + " Type="
        + LQ
        + "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
        + LQ
        + " Target="
        + LQ
        + "xl/workbook.xml"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "Relationships"
        + GT
    )

    wb_rels = (
        "<?xml version="
        + LQ
        + "1.0"
        + LQ
        + " encoding="
        + LQ
        + "UTF-8"
        + LQ
        + " standalone="
        + LQ
        + "yes"
        + LQ
        + "?>"
        + LT
        + "Relationships xmlns="
        + LQ
        + "http://schemas.openxmlformats.org/package/2006/relationships"
        + LQ
        + GT
        + LT
        + "Relationship Id="
        + LQ
        + "rId1"
        + LQ
        + " Type="
        + LQ
        + "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
        + LQ
        + " Target="
        + LQ
        + "worksheets/sheet1.xml"
        + LQ
        + SLASH
        + GT
        + LT
        + "Relationship Id="
        + LQ
        + "rId2"
        + LQ
        + " Type="
        + LQ
        + "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"
        + LQ
        + " Target="
        + LQ
        + "styles.xml"
        + LQ
        + SLASH
        + GT
        + LT
        + SLASH
        + "Relationships"
        + GT
    )

    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", ct)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("xl/workbook.xml", workbook_xml)
        archive.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        archive.writestr("xl/styles.xml", styles_xml)
        archive.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return target


def _format_delta(value: int | float | None, *, show_zero: bool = False) -> str | None:
    if value is None or (value == 0 and not show_zero):
        return None
    return f"{value:+g}"


def _load_font(
    size: int, bold: bool = False
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
    ]
    for candidate in font_candidates:
        try:
            if Path(candidate).exists():
                return ImageFont.truetype(candidate, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _text_bbox(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont
) -> tuple[int, int]:
    if not text:
        return (0, 0)
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    return (right - left, bottom - top)


def _wrap_text(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int
) -> list[str]:
    text = str(text).strip()
    if not text:
        return [""]
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = word if not current else f"{current} {word}"
        if _text_bbox(draw, candidate, font)[0] <= max_width:
            current = candidate
            continue
        if current:
            lines.append(current)
            current = ""
        if _text_bbox(draw, word, font)[0] <= max_width:
            current = word
            continue
        chunk = ""
        for char in word:
            candidate = chunk + char
            if chunk and _text_bbox(draw, candidate, font)[0] > max_width:
                lines.append(chunk)
                chunk = char
            else:
                chunk = candidate
        current = chunk
    if current:
        lines.append(current)
    return lines or [text]


def _draw_centered_text(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    lines: list[str],
    font: ImageFont.ImageFont,
    fill: tuple[int, int, int],
    line_gap: int = 6,
) -> None:
    line_heights = [_text_bbox(draw, line, font)[1] for line in lines]
    total_height = sum(line_heights) + line_gap * max(0, len(lines) - 1)
    y = box[1] + max(0, (box[3] - box[1] - total_height) // 2)
    for index, line in enumerate(lines):
        width, height = _text_bbox(draw, line, font)
        x = box[0] + max(0, (box[2] - box[0] - width) // 2)
        draw.text((x, y), line, font=font, fill=fill)
        y += height + (line_gap if index < len(lines) - 1 else 0)


def _draw_left_text(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    lines: list[str],
    font: ImageFont.ImageFont,
    fill: tuple[int, int, int],
    line_gap: int = 6,
) -> None:
    line_heights = [_text_bbox(draw, line, font)[1] for line in lines]
    total_height = sum(line_heights) + line_gap * max(0, len(lines) - 1)
    y = box[1] + max(0, (box[3] - box[1] - total_height) // 2)
    for index, line in enumerate(lines):
        draw.text((box[0], y), line, font=font, fill=fill)
        y += line_heights[index] + (line_gap if index < len(lines) - 1 else 0)


def _measure_cell_width(
    draw: ImageDraw.ImageDraw,
    cell: object,
    value_font: ImageFont.ImageFont,
    delta_font: ImageFont.ImageFont,
) -> int:
    if isinstance(cell, dict):
        if "delta_only" in cell:
            delta_text = (
                _format_delta(cell.get("delta_only"), show_zero=True)
                if isinstance(cell.get("delta_only"), (int, float))
                else None
            )
            return _text_bbox(draw, delta_text or "—", delta_font)[0]
        value_text = str(cell.get("value", "—"))
        delta_text = (
            _format_delta(cell.get("delta"))
            if isinstance(cell.get("delta"), (int, float))
            else None
        )
        width = _text_bbox(draw, value_text, value_font)[0]
        if delta_text:
            width += 14 + _text_bbox(draw, delta_text, delta_font)[0]
        return width
    return _text_bbox(draw, str(cell), value_font)[0]


def _column_widths(
    draw: ImageDraw.ImageDraw,
    headers: list[str],
    rows: list[list[object]],
    header_font: ImageFont.ImageFont,
    value_font: ImageFont.ImageFont,
    delta_font: ImageFont.ImageFont,
    compact: bool = False,
) -> list[int]:
    # compact жмёт только ширину колонок (шрифт не трогаем): более узкий предел
    # переноса заголовка и меньшие floor/cap/padding, за счёт чего короткие
    # заголовки и дельты дают узкие столбцы, а заголовки просто переносятся выше.
    # 138px в compact: одиночные слова заголовка ("Согласия") помещаются целиком,
    # но колонки остаются узкими (телефонный формат).
    #
    # Обычный (non-compact) режим тоже узкий: предел переноса заголовка ~104px
    # заставляет многословные шапки ("Согласие и 1 приоритет") складываться в
    # столбик, а низкие floor/cap держат картинку компактной для телефона. Длинные
    # названия направлений в первом столбце переносятся на несколько строк вместо
    # растягивания таблицы вширь.
    header_wrap = 138 if compact else 104
    widths: list[int] = []
    for idx, header in enumerate(headers):
        header_lines = _wrap_text(draw, header, header_font, header_wrap)
        header_width = max(
            (_text_bbox(draw, line, header_font)[0] for line in header_lines), default=0
        )
        content_width = max(
            (
                _measure_cell_width(draw, row[idx], value_font, delta_font)
                for row in rows
            ),
            default=0,
        )
        if idx == 0:
            if compact:
                widths.append(max(250, min(410, max(header_width, content_width) + 24)))
            else:
                widths.append(max(280, min(400, max(header_width, content_width) + 20)))
        elif compact:
            widths.append(max(64, min(152, max(header_width, content_width) + 12)))
        else:
            widths.append(max(84, min(150, max(header_width, content_width) + 14)))
    return widths


@dataclass(frozen=True, slots=True)
class _TableFonts:
    title: ImageFont.ImageFont
    subtitle: ImageFont.ImageFont
    header: ImageFont.ImageFont
    value: ImageFont.ImageFont
    direction: ImageFont.ImageFont
    delta: ImageFont.ImageFont


@dataclass(frozen=True, slots=True)
class _TableColors:
    bg: tuple[int, int, int] = (245, 247, 250)
    panel: tuple[int, int, int] = (255, 255, 255)
    header_bg: tuple[int, int, int] = (235, 239, 245)
    row_even: tuple[int, int, int] = (255, 255, 255)
    row_odd: tuple[int, int, int] = (249, 251, 253)
    green_bg: tuple[int, int, int] = (210, 239, 202)
    green_header: tuple[int, int, int] = (164, 215, 154)
    zero_bg: tuple[int, int, int] = (255, 218, 218)
    border: tuple[int, int, int] = (120, 130, 145)
    text: tuple[int, int, int] = (20, 28, 40)
    accent: tuple[int, int, int] = (190, 35, 45)
    success: tuple[int, int, int] = (24, 128, 74)
    danger: tuple[int, int, int] = (200, 30, 40)


@dataclass(slots=True)
class _TableLayout:
    col_widths: list[int]
    table_width: int
    width: int
    height: int
    header_lines: list[list[str]]
    header_height: int
    group_header_height: int
    body_row_heights: list[int]
    wrapped_first_column: list[list[str]]


def _table_fonts() -> _TableFonts:
    return _TableFonts(
        title=_load_font(38, bold=True),
        subtitle=_load_font(22, bold=True),
        header=_load_font(18, bold=True),
        value=_load_font(24, bold=False),
        direction=_load_font(22, bold=False),
        delta=_load_font(23, bold=True),
    )


def _group_header_height(
    draw: ImageDraw.ImageDraw,
    column_groups: list[tuple[str, int]],
    col_widths: list[int],
    header_font: ImageFont.ImageFont,
) -> int:
    heights: list[int] = []
    col = 1
    for label, span in column_groups:
        span_width = sum(col_widths[col : col + span])
        lines = _wrap_text(draw, str(label), header_font, span_width - 12)
        heights.append(
            sum(_text_bbox(draw, line, header_font)[1] for line in lines)
            + 4 * (len(lines) - 1)
        )
        col += span
    return max(34, (max(heights) if heights else 0) + 14)


def _table_layout(
    draw: ImageDraw.ImageDraw,
    headers: list[str],
    rows: list[list[object]],
    fonts: _TableFonts,
    *,
    compact: bool,
    column_groups: list[tuple[str, int]],
) -> _TableLayout:
    col_widths = _column_widths(
        draw, headers, rows, fonts.header, fonts.value, fonts.delta, compact=compact
    )
    header_lines = [
        _wrap_text(draw, header, fonts.header, col_widths[index] - 14)
        for index, header in enumerate(headers)
    ]
    header_height = max(
        46,
        max(
            sum(_text_bbox(draw, line, fonts.header)[1] for line in lines)
            + 5 * (len(lines) - 1)
            for lines in header_lines
        )
        + 16,
    )
    group_height = (
        _group_header_height(draw, column_groups, col_widths, fonts.header)
        if column_groups
        else 0
    )
    line_height = _text_bbox(draw, "Аg", fonts.direction)[1]
    wrapped_first_column = [
        _wrap_text(draw, str(row[0]), fonts.direction, col_widths[0] - 16)
        for row in rows
    ]
    body_heights = [
        max(44, len(lines) * line_height + 6 * max(0, len(lines) - 1) + 14)
        for lines in wrapped_first_column
    ]
    table_width = sum(col_widths)
    return _TableLayout(
        col_widths=col_widths,
        table_width=table_width,
        width=table_width + 14 * 2 + 8 * 2,
        height=14 * 2 + 84 + group_height + header_height + sum(body_heights) + 14,
        header_lines=header_lines,
        header_height=header_height,
        group_header_height=group_height,
        body_row_heights=body_heights,
        wrapped_first_column=wrapped_first_column,
    )


def _draw_grouped_header(
    draw: ImageDraw.ImageDraw,
    table_x: int,
    y: int,
    layout: _TableLayout,
    fonts: _TableFonts,
    colors: _TableColors,
    green_columns: set[int],
    column_groups: list[tuple[str, int]],
) -> int:
    full_height = layout.group_header_height + layout.header_height
    draw.rectangle(
        (table_x, y, table_x + layout.col_widths[0], y + full_height),
        fill=colors.header_bg,
        outline=colors.border,
        width=1,
    )
    _draw_centered_text(
        draw,
        (
            table_x + 6,
            y + 6,
            table_x + layout.col_widths[0] - 6,
            y + full_height - 6,
        ),
        layout.header_lines[0],
        fonts.header,
        colors.text,
        line_gap=3,
    )
    group_x = table_x + layout.col_widths[0]
    col = 1
    for label, span in column_groups:
        span_width = sum(layout.col_widths[col : col + span])
        draw.rectangle(
            (group_x, y, group_x + span_width, y + layout.group_header_height),
            fill=colors.header_bg,
            outline=colors.border,
            width=1,
        )
        _draw_centered_text(
            draw,
            (
                group_x + 6,
                y + 4,
                group_x + span_width - 6,
                y + layout.group_header_height - 4,
            ),
            _wrap_text(draw, str(label), fonts.header, span_width - 12),
            fonts.header,
            colors.text,
            line_gap=3,
        )
        sub_x = group_x
        sub_y = y + layout.group_header_height
        for index in range(col, col + span):
            fill = colors.green_header if index in green_columns else colors.header_bg
            draw.rectangle(
                (
                    sub_x,
                    sub_y,
                    sub_x + layout.col_widths[index],
                    sub_y + layout.header_height,
                ),
                fill=fill,
                outline=colors.border,
                width=1,
            )
            _draw_centered_text(
                draw,
                (
                    sub_x + 4,
                    sub_y + 4,
                    sub_x + layout.col_widths[index] - 4,
                    sub_y + layout.header_height - 4,
                ),
                layout.header_lines[index],
                fonts.header,
                colors.text,
                line_gap=3,
            )
            sub_x += layout.col_widths[index]
        group_x += span_width
        col += span
    return y + full_height


def _draw_flat_header(
    draw: ImageDraw.ImageDraw,
    table_x: int,
    y: int,
    layout: _TableLayout,
    fonts: _TableFonts,
    colors: _TableColors,
    green_columns: set[int],
) -> int:
    x_cursor = table_x
    for index, lines in enumerate(layout.header_lines):
        fill = colors.green_header if index in green_columns else colors.header_bg
        draw.rectangle(
            (
                x_cursor,
                y,
                x_cursor + layout.col_widths[index],
                y + layout.header_height,
            ),
            fill=fill,
            outline=colors.border,
            width=1,
        )
        _draw_centered_text(
            draw,
            (
                x_cursor + 6,
                y + 6,
                x_cursor + layout.col_widths[index] - 6,
                y + layout.header_height - 6,
            ),
            lines,
            fonts.header,
            colors.text,
            line_gap=3,
        )
        x_cursor += layout.col_widths[index]
    return y + layout.header_height


def _zero_highlight(
    row: list[object],
    index: int,
    red_zero_columns: set[int],
    red_zero_guards: dict[int, int],
) -> bool:
    cell = row[index]
    raw_value = cell.get("value") if isinstance(cell, dict) else cell
    highlighted = (
        index in red_zero_columns
        and isinstance(raw_value, (int, float))
        and not isinstance(raw_value, bool)
        and raw_value == 0
    )
    if not highlighted or index not in red_zero_guards:
        return highlighted
    guard_index = red_zero_guards[index]
    guard_cell = row[guard_index] if 0 <= guard_index < len(row) else None
    guard_value = guard_cell.get("value") if isinstance(guard_cell, dict) else guard_cell
    return bool(
        isinstance(guard_value, (int, float))
        and not isinstance(guard_value, bool)
        and guard_value != 0
    )


def _draw_delta_only(
    draw: ImageDraw.ImageDraw,
    bounds: tuple[int, int, int, int],
    raw_delta: object,
    fonts: _TableFonts,
    colors: _TableColors,
) -> None:
    delta_text = (
        _format_delta(raw_delta, show_zero=True)
        if isinstance(raw_delta, (int, float))
        else None
    )
    delta_color = colors.text
    if isinstance(raw_delta, (int, float)) and float(raw_delta) > 0:
        delta_color = colors.success
    elif isinstance(raw_delta, (int, float)) and float(raw_delta) < 0:
        delta_color = colors.danger
    _draw_centered_text(
        draw,
        bounds,
        [delta_text or "—"],
        fonts.delta,
        delta_color,
        line_gap=3,
    )


def _draw_value_with_delta(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    width: int,
    height: int,
    cell: dict[object, object],
    fonts: _TableFonts,
    colors: _TableColors,
    zero_highlight: bool,
) -> None:
    value_text = str(cell.get("value", "—"))
    raw_delta = cell.get("delta")
    delta_text = (
        _format_delta(raw_delta) if isinstance(raw_delta, (int, float)) else None
    )
    value_height = _text_bbox(draw, value_text, fonts.value)[1]
    draw.text(
        (x + 10, y + max(0, (height - value_height) // 2) - 2),
        value_text,
        font=fonts.value,
        fill=colors.danger if zero_highlight else colors.text,
    )
    if delta_text:
        delta_color = colors.success if float(raw_delta) > 0 else colors.danger
        delta_width, delta_height = _text_bbox(draw, delta_text, fonts.delta)
        draw.text(
            (
                x + width - delta_width - 10,
                y + max(0, (height - delta_height) // 2) - 1,
            ),
            delta_text,
            font=fonts.delta,
            fill=delta_color,
        )


def _draw_body_rows(
    draw: ImageDraw.ImageDraw,
    table_x: int,
    y: int,
    rows: list[list[object]],
    layout: _TableLayout,
    fonts: _TableFonts,
    colors: _TableColors,
    green_columns: set[int],
    red_zero_columns: set[int],
    red_zero_guards: dict[int, int],
) -> None:
    for row_index, row in enumerate(rows):
        row_height = layout.body_row_heights[row_index]
        base_fill = colors.row_even if row_index % 2 == 0 else colors.row_odd
        draw.rectangle(
            (table_x, y, table_x + layout.table_width, y + row_height),
            fill=base_fill,
            outline=colors.border,
            width=1,
        )
        x_cursor = table_x
        for index, cell in enumerate(row):
            highlighted = _zero_highlight(
                row, index, red_zero_columns, red_zero_guards
            )
            cell_fill = colors.zero_bg if highlighted else (
                colors.green_bg if index in green_columns else None
            )
            if cell_fill is not None:
                draw.rectangle(
                    (
                        x_cursor,
                        y,
                        x_cursor + layout.col_widths[index],
                        y + row_height,
                    ),
                    fill=cell_fill,
                    outline=colors.border,
                    width=1,
                )
            bounds = (
                x_cursor + 8,
                y + 6,
                x_cursor + layout.col_widths[index] - 8,
                y + row_height - 6,
            )
            if index == 0:
                _draw_left_text(
                    draw,
                    (bounds[0] + 2, bounds[1] + 2, bounds[2] - 2, bounds[3] - 2),
                    layout.wrapped_first_column[row_index],
                    fonts.direction,
                    colors.text,
                    line_gap=5,
                )
            elif isinstance(cell, dict) and "delta_only" in cell:
                _draw_delta_only(
                    draw, bounds, cell.get("delta_only"), fonts, colors
                )
            elif isinstance(cell, dict):
                _draw_value_with_delta(
                    draw,
                    x_cursor,
                    y,
                    layout.col_widths[index],
                    row_height,
                    cell,
                    fonts,
                    colors,
                    highlighted,
                )
            else:
                _draw_centered_text(
                    draw,
                    bounds,
                    _wrap_text(
                        draw, str(cell), fonts.value, layout.col_widths[index] - 16
                    ),
                    fonts.value,
                    colors.text,
                    line_gap=3,
                )
            if index < len(row) - 1:
                draw.line(
                    (
                        x_cursor + layout.col_widths[index],
                        y,
                        x_cursor + layout.col_widths[index],
                        y + row_height,
                    ),
                    fill=colors.border,
                    width=1,
                )
            x_cursor += layout.col_widths[index]
        y += row_height


def write_png_table(
    path: str | Path,
    title: str,
    headers: list[str],
    rows: list[list[object]],
    subtitle: str | None = None,
    green_columns: set[int] | None = None,
    red_zero_columns: set[int] | None = None,
    red_zero_guards: dict[int, int] | None = None,
    compact: bool = False,
    column_groups: list[tuple[str, int]] | None = None,
) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    subtitle = subtitle or ""
    green_columns = green_columns or set()
    red_zero_columns = red_zero_columns or set()
    red_zero_guards = red_zero_guards or {}
    groups = column_groups or []

    fonts = _table_fonts()
    probe = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    probe_draw = ImageDraw.Draw(probe)
    layout = _table_layout(
        probe_draw,
        headers,
        rows,
        fonts,
        compact=compact,
        column_groups=groups,
    )
    colors = _TableColors()
    image = Image.new("RGBA", (layout.width, layout.height), colors.bg + (255,))
    draw = ImageDraw.Draw(image)

    panel_x = 14
    panel_y = 14
    panel_width = layout.width - 28
    panel_height = layout.height - 28
    draw.rectangle(
        (
            panel_x,
            panel_y,
            panel_x + panel_width,
            panel_y + panel_height,
        ),
        fill=colors.panel,
    )

    title_x = panel_x + 16
    title_y = panel_y + 12
    draw.text((title_x, title_y), title, font=fonts.title, fill=colors.accent)
    if subtitle:
        draw.text(
            (title_x, title_y + _text_bbox(draw, title, fonts.title)[1] + 8),
            subtitle,
            font=fonts.subtitle,
            fill=colors.text,
        )

    table_x = panel_x + 8
    header_y = panel_y + 84
    if groups:
        body_y = _draw_grouped_header(
            draw,
            table_x,
            header_y,
            layout,
            fonts,
            colors,
            green_columns,
            groups,
        )
    else:
        body_y = _draw_flat_header(
            draw,
            table_x,
            header_y,
            layout,
            fonts,
            colors,
            green_columns,
        )
    _draw_body_rows(
        draw,
        table_x,
        body_y,
        rows,
        layout,
        fonts,
        colors,
        green_columns,
        red_zero_columns,
        red_zero_guards,
    )
    image.save(target, format="PNG")
    return target
