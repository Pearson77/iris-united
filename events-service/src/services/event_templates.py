"""Generate editable examples from retained university Word references.

Only document.xml changes. Examples are deliberately separate from final
EventDocument records and cannot make an event look complete.
"""
from __future__ import annotations

from copy import deepcopy
from io import BytesIO
import json
import re
from pathlib import Path
from zipfile import ZipFile
import xml.etree.ElementTree as ET

NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
W = '{' + NS['w'] + '}'
XMLSPACE = '{http://www.w3.org/XML/1998/namespace}space'
ASSETS = Path(__file__).resolve().parents[1] / 'assets' / 'event_templates'
CONTENT_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'


def text(element):
    return ''.join(n.text or '' for n in element.iter(W + 't'))


def put(element, value):
    """Replace an editable text slot, retaining paragraph/font formatting.

    Old source tabs and soft line breaks belong to the previous text and must
    not remain between empty runs. Explicit page breaks remain authoritative.
    """
    paragraph = element if element.tag == W + 'p' else element.find('w:p', NS)
    if paragraph is None:
        paragraph = ET.SubElement(element, W + 'p')
    font = paragraph.find('w:r/w:rPr', NS)
    font = deepcopy(font) if font is not None else None
    page_break = any(b.get(W + 'type') == 'page' for b in paragraph.iter(W + 'br'))
    for child in list(paragraph):
        if child.tag != W + 'pPr':
            paragraph.remove(child)
    run = ET.SubElement(paragraph, W + 'r')
    if font is not None:
        run.append(font)
    if page_break:
        ET.SubElement(run, W + 'br', {W + 'type': 'page'})
    for chunk in re.split('(\\n|\\t)', value):
        if chunk == '\n':
            ET.SubElement(run, W + 'br')
        elif chunk == '\t':
            ET.SubElement(run, W + 'tab')
        elif chunk:
            node = ET.SubElement(run, W + 't', {XMLSPACE: 'preserve'})
            node.text = chunk



from src.services.russian_text import (
    accompanying_caption, accompanying_staff, control_staff, departments_genitive,
    event_title, initials, joined, long_date, participation_title,
)

TEMPLATE_VERSION = 2
ORDER_REFERENCE_TAG = "irip24:order-reference"
MEMO_DEPARTMENT_TAG = "irip24:memo-department:"
MEMO_STUDENT_ROWS_TAG = "irip24:memo-student-rows:"
MEMO_GROUPS_TAG = "irip24:memo-study-groups:"
GROUPS_PLACEHOLDER = "учебных групп __*О-0_-2*"
OLD_PURPOSE = "Участие в мероприятии было направлено на развитие профессиональных компетенций студентов."
MEMO_PURPOSE = ("Участие в мероприятии было направлено на развитие профессиональных компетенций студентов, "
    "а также на достижение целевых показателей программы РТУ МИРЭА «Приоритет-2030».")


def _planned_unsigned(event):
    return getattr(event, "status", "planned") == "planned" and not getattr(event, "held_on", None) \
        and getattr(event, "review_status", None) != "accepted" \
        and not getattr(event, "latest_documents", {}).get("memo")


def normalized_event_venue(value):
    """Canonical university address, retaining explicitly supplied rooms/units.

    Only the approved university default and an explicit Vernadsky78/86 base
    are normalized. Other streets, external locations and online facts stay.
    """
    original = (value or "").strip().rstrip(".")
    if original.casefold() == "рту мирэа":
        return "г. Москва, пр-кт Вернадского, 78"
    unit = re.fullmatch(r"РТУ\s+МИРЭА\s*,\s*(кафедра\b.+)", original, re.I)
    if unit:
        # An explicit alternate site or remote format outranks the default.
        if re.search(r"(?:онлайн|online|дистанц|стромынк|\bул\.|\bулиц[аеуы]?\b|\b(?:проспект|пр-т|пр-кт|шоссе|переулок|набережная)\b)", unit.group(1), re.I):
            return original
        return "г. Москва, пр-кт Вернадского, 78, " + unit.group(1)
    address = re.fullmatch(
        r"(?:РТУ\s+МИРЭА\s*[,;]?\s*)?(?:(?:г\.?\s*)?Москва\s*[,;]?\s*)?"
        r"(?:проспект|пр-кт|пр-т|пр\.)\s+Вернадского\s*[,;]?\s*(?:д\.?|дом)?\s*"
        r"(78|86)(?!\w)(.*)", original, re.I)
    if not address:
        return original
    buildings = [address.group(1)]
    suffix = address.group(2)
    while True:
        extra = re.match(r"\s*(?:,|и|/)\s*(?:д\.?|дом)?\s*(78|86)(?!\w)(.*)", suffix, re.I)
        if not extra:
            break
        if extra.group(1) not in buildings:
            buildings.append(extra.group(1))
        suffix = extra.group(2)
    suffix = re.sub(r"\s*\(РТУ\s+МИРЭА\)\s*", " ", suffix, flags=re.I).strip(" ,;")
    return "г. Москва, пр-кт Вернадского, " + joined(buildings) + (", " + suffix if suffix else "")


def memo_groups_phrase(selected):
    groups = []
    seen = set()
    for row in selected or []:
        value = (row.get("study_group_title") or "").strip()
        if value and value.casefold() not in seen:
            seen.add(value.casefold())
            groups.append(value)
    if not groups:
        return GROUPS_PLACEHOLDER
    return ("учебной группы " if len(groups) == 1 else "учебных групп ") + joined(groups)


def _set_run_font(properties):
    fonts = properties.find("w:rFonts", NS)
    if fonts is None:
        fonts = ET.Element(W + "rFonts")
        properties.insert(0, fonts)
    for attribute in list(fonts.attrib):
        if attribute.lower().endswith("theme"):
            del fonts.attrib[attribute]
    for script in ("ascii", "hAnsi", "eastAsia", "cs"):
        fonts.set(W + script, "Times New Roman")
    for tag in ("sz", "szCs"):
        node = properties.find("w:" + tag, NS)
        if node is None:
            node = ET.SubElement(properties, W + tag)
        node.set(W + "val", "28")


def compact_memo_table(table):
    """Content-height rows, TNR14 and 1.15 spacing; preserve cell contents."""
    rows = memo_table_rows(table)
    for index, row in enumerate(rows):
        rp = row.find("w:trPr", NS)
        if rp is None:
            rp = ET.Element(W + "trPr")
            row.insert(0, rp)
        for tag in ("trHeight", "tblHeader"):
            for node in rp.findall("w:" + tag, NS):
                rp.remove(node)
        if rp.find("w:cantSplit", NS) is None:
            ET.SubElement(rp, W + "cantSplit")
        # A one-twip minimum keeps height content-driven while avoiding a
        # LibreOffice row-SDT pagination bug when trHeight is entirely absent.
        ET.SubElement(rp, W + "trHeight", {W + "val": "1", W + "hRule": "atLeast"})
        if index == 0:
            ET.SubElement(rp, W + "tblHeader")
        for cell in row.findall("w:tc", NS):
            cp = cell.find("w:tcPr", NS)
            if cp is None:
                cp = ET.Element(W + "tcPr")
                cell.insert(0, cp)
            margins = cp.find("w:tcMar", NS)
            if margins is None:
                margins = ET.SubElement(cp, W + "tcMar")
            for edge in ("top", "bottom"):
                node = margins.find("w:" + edge, NS)
                if node is None:
                    node = ET.SubElement(margins, W + edge)
                node.set(W + "w", "0")
                node.set(W + "type", "dxa")
            for paragraph in cell.findall("w:p", NS):
                pp = paragraph.find("w:pPr", NS)
                if pp is None:
                    pp = ET.Element(W + "pPr")
                    paragraph.insert(0, pp)
                for tag in ("keepNext", "keepLines", "contextualSpacing"):
                    for node in pp.findall("w:" + tag, NS):
                        pp.remove(node)
                spacing = pp.find("w:spacing", NS)
                if spacing is None:
                    spacing = ET.SubElement(pp, W + "spacing")
                spacing.attrib.clear()
                spacing.attrib.update({W + "before": "0", W + "after": "0", W + "line": "276", W + "lineRule": "auto"})
                mark = pp.find("w:rPr", NS)
                if mark is None:
                    mark = ET.SubElement(pp, W + "rPr")
                _set_run_font(mark)
                for run in paragraph.iter(W + "r"):
                    properties = run.find("w:rPr", NS)
                    if properties is None:
                        properties = ET.Element(W + "rPr")
                        run.insert(0, properties)
                    _set_run_font(properties)


def _plain_control(tag, value, style=None):
    control = ET.Element(W + "sdt")
    props = ET.SubElement(control, W + "sdtPr")
    ET.SubElement(props, W + "tag", {W + "val": tag})
    ET.SubElement(props, W + "alias", {W + "val": "Учебные группы — синхронизация со списком"})
    ET.SubElement(props, W + "lock", {W + "val": "sdtContentLocked"})
    import hashlib
    ET.SubElement(props, W + "id", {W + "val": str(224205000 + int(hashlib.sha256(tag.encode()).hexdigest()[:6], 16))})
    content = ET.SubElement(control, W + "sdtContent")
    run = ET.SubElement(content, W + "r")
    if style is not None:
        run.append(deepcopy(style))
    ET.SubElement(run, W + "t", {XMLSPACE: "preserve"}).text = value
    return control


def _insert_group_control(paragraph, key, value):
    matches = [(run, node) for run in paragraph.findall("w:r", NS) for node in run.findall("w:t", NS)
        if GROUPS_PLACEHOLDER in (node.text or "")]
    if len(matches) != 1 or (matches[0][1].text or "").count(GROUPS_PLACEHOLDER) != 1:
        raise MemoSelectionConflict("Учебные группы в тексте СЗ изменены вручную; Word сохранён без изменений")
    run, node = matches[0]
    if any(child.tag not in (W + "rPr", W + "t") for child in run) or len(run.findall("w:t", NS)) != 1:
        raise MemoSelectionConflict("Неоднозначное поле учебных групп; Word сохранён без изменений")
    before, after = node.text.split(GROUPS_PLACEHOLDER)
    position = list(paragraph).index(run)
    style = run.find("w:rPr", NS)
    paragraph.remove(run)
    for offset, part in enumerate((before, None, after)):
        if part is None:
            paragraph.insert(position + offset, _plain_control(MEMO_GROUPS_TAG + key, value, style))
        else:
            new = ET.Element(W + "r")
            if style is not None:
                new.append(deepcopy(style))
            ET.SubElement(new, W + "t", {XMLSPACE: "preserve"}).text = part
            paragraph.insert(position + offset, new)


def _memo_group_controls(root):
    controls = {}
    for node in root.iter(W + "sdt"):
        tags = [tag.get(W + "val", "") for tag in node.findall("w:sdtPr/w:tag", NS)]
        if not any(tag.startswith(MEMO_GROUPS_TAG) for tag in tags):
            continue
        key = tags[0][len(MEMO_GROUPS_TAG):] if len(tags) == 1 else ""
        content = node.find("w:sdtContent", NS)
        if key in controls or not re.fullmatch(r"id-[1-9][0-9]*|name-[0-9a-f]{24}|single", key) or content is None \
            or not list(content) or any(child.tag != W + "r" or any(
                grandchild.tag not in (W + "rPr", W + "t") for grandchild in child) for child in content):
            raise MemoSelectionConflict("Повреждена служебная метка учебных групп в Word")
        controls[key] = node
    return controls


def memo_group_hashes(content):
    import hashlib
    source, root, _ = read_package(content)
    try:
        return {key: hashlib.sha256(text(node).encode()).hexdigest() for key, node in _memo_group_controls(root).items()}
    finally:
        source.close()


def _memo_scope(root, event, key):
    blocks = [node for node in root.iter(W + "sdt") if any(tag.get(W + "val", "").startswith(MEMO_DEPARTMENT_TAG)
        for tag in node.findall("w:sdtPr/w:tag", NS))]
    matches = [node for node in blocks if node.find("w:sdtPr/w:tag", NS).get(W + "val") == MEMO_DEPARTMENT_TAG + key]
    if len(matches) == 1:
        return matches[0]
    units = getattr(event, "unit_ids", {getattr(event, "subdivision_id", None)})
    if not blocks and len(units) == 1 and key == "id-" + str(next(iter(units))):
        return root
    raise MemoSelectionConflict("Не удалось определить кафедру основного текста СЗ")


def _sync_group_control(root, event, key, selected, previous_rows, expected_hashes):
    import hashlib
    controls = _memo_group_controls(root)
    wanted = memo_groups_phrase(selected)
    if key not in controls:
        scope = _memo_scope(root, event, key)
        parents = {child: parent for parent in scope.iter() for child in parent}
        references = [node for node in scope.iter(W + "sdt") if any(tag.get(W + "val") == ORDER_REFERENCE_TAG
            for tag in node.findall("w:sdtPr/w:tag", NS))]
        if len(references) != 1 or parents.get(references[0]) is None or parents[references[0]].tag != W + "p":
            raise MemoSelectionConflict("Не найдено служебное поле текста СЗ")
        _insert_group_control(parents[references[0]], key, wanted)
        return
    control = controls[key]
    if control not in list(_memo_scope(root, event, key).iter()):
        raise MemoSelectionConflict("Служебное поле учебных групп находится в СЗ другой кафедры")
    current = text(control)
    if current == wanted:
        return
    expected = (expected_hashes or {}).get(key)
    previous = memo_groups_phrase([{"study_group_title": text(row.findall("w:tc", NS)[2])} for row in previous_rows])
    if expected is not None and hashlib.sha256(current.encode()).hexdigest() != expected or \
        expected is None and current not in (GROUPS_PLACEHOLDER, previous):
        raise MemoSelectionConflict("Учебные группы в Word изменены вручную; согласуйте правки перед обновлением")
    content = control.find("w:sdtContent", NS)
    style = content.find("w:r/w:rPr", NS)
    content.clear()
    run = ET.SubElement(content, W + "r")
    if style is not None:
        run.append(deepcopy(style))
    ET.SubElement(run, W + "t", {XMLSPACE: "preserve"}).text = wanted


def refresh_planned_memo(content, event):
    """Explicit planned-only backfill, never called on page reads.

    Normalize table layout without replacing any cell text, and replace only
    exact stock literals inside our memo body paragraph. Unknown manually
    rewritten prose is kept. Caller must retain a backup and use an exact ETag
    before replacing cloud bytes, then refresh both metadata hash maps.
    """
    if not _planned_unsigned(event):
        return content
    source, root, prefixes = read_package(content)
    before = ET.tostring(root)
    try:
        controls = _memo_reference_controls(root)
        parents = {child: parent for parent in root.iter() for child in parent}
        paragraphs = [parents[control] for control in controls]
        if any(paragraph.tag != W + "p" for paragraph in paragraphs):
            raise MemoSelectionConflict("Не удалось определить основной текст СЗ; Word сохранён")
        old_venue = (event.venue or "").strip().rstrip(".")
        new_venue = normalized_event_venue(old_venue)
        replacements = [(OLD_PURPOSE, MEMO_PURPOSE)]
        if old_venue and (new_venue != old_venue or new_venue.startswith("г. Москва, пр-кт Вернадского, ")):
            for old in dict.fromkeys((old_venue, new_venue)):
                for separator in (": ", " "):
                    replacements.append(("по адресу" + separator + old + ".", "по адресу " + new_venue + "."))
        for paragraph in paragraphs:
            for old, new in replacements:
                matches = [node for node in paragraph.iter(W + "t") if old in (node.text or "")]
                # Do not reconstruct a paragraph split or rewritten by staff.
                if len(matches) == 1 and (matches[0].text or "").count(old) == 1:
                    matches[0].text = matches[0].text.replace(old, new)
        for table in _student_tables(root):
            compact_memo_table(table)
        units = getattr(event, "unit_ids", {getattr(event, "subdivision_id", None)})
        for identifier in sorted(unit for unit in units if unit is not None):
            key = "id-" + str(identifier)
            scope = _memo_scope(root, event, key)
            tables = _student_tables(scope)
            if len(tables) != 1:
                raise MemoSelectionConflict("Неоднозначное приложение СЗ; Word сохранён")
            previous = [row for row in memo_table_rows(tables[0])[1:] if _numbered_row(row)]
            # A planned backfill preserves the actual edited Word roster. Its
            # groups are authoritative here even if the website draft differs.
            actual = [{"study_group_title": text(row.findall("w:tc", NS)[2]).strip()} for row in previous]
            _sync_group_control(root, event, key, actual, previous, {})
        if ET.tostring(root) == before:
            source.close()
            return content
        return write_package(source, root, prefixes)
    except Exception:
        source.close()
        raise


class MemoSelectionConflict(ValueError):
    """A permanent, user-visible conflict; retrying must not replace staff edits."""


def memo_table_rows(table):
    """Rows in document order, including our valid row-level content control."""
    result = []
    for child in table:
        if child.tag == W + "tr":
            result.append(child)
        elif child.tag == W + "sdt":
            content = child.find("w:sdtContent", NS)
            if content is not None:
                result.extend(content.findall("w:tr", NS))
    return result


def _selection(event):
    return json.loads(getattr(event, "templates_json", "") or "{}").get("student_selection_v1") or {}


def _selection_rows(event, department_id):
    draft = _selection(event)
    state = next((row for row in draft.get("departments", [])
        if row.get("subdivision_id") == department_id), None)
    if state is None or state.get("status") != "draft":
        return None
    # The event's organizing department is independent of a student's study
    # department. Every saved selection must name its memo host explicitly;
    # there are no historical selection rows requiring an inferred fallback.
    rows = draft.get("rows", [])
    if any(not isinstance(row.get("memo_subdivision_id"), int) or
        isinstance(row.get("memo_subdivision_id"), bool) or row["memo_subdivision_id"] <= 0 for row in rows):
        raise MemoSelectionConflict("У выбранного студента не указана кафедра СЗ. Выбор сохранён; уточните кафедру перед обновлением Word")
    return [row for row in rows if row["memo_subdivision_id"] == department_id]


def _table_key(event, department):
    if department.get("subdivision_id") or department.get("name") or department.get("short_name"):
        return memo_department_key(department)
    identifier = getattr(event, "subdivision_id", None)
    return "id-" + str(identifier) if identifier else "single"


def _numbered_row(row):
    cells = row.findall("w:tc", NS)
    return len(cells) == 3 and re.fullmatch(r"\s*[0-9]+[.)]?\s*", text(cells[0])) is not None


def _student_rows_digest(rows):
    import hashlib
    parts = []
    for original in rows:
        row = deepcopy(original)
        for node in row.iter():
            for attribute in list(node.attrib):
                local = attribute.rsplit("}", 1)[-1]
                if local.startswith("rsid") or local in ("paraId", "textId"):
                    del node.attrib[attribute]
        parts.append(ET.canonicalize(ET.tostring(row, encoding="unicode"), rewrite_prefixes=True))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _wrap_student_rows(table, key):
    rows = table.findall("w:tr", NS)
    students = [row for row in rows[1:] if _numbered_row(row)]
    if not students:
        raise MemoSelectionConflict("В приложении СЗ не найдены нумерованные строки студентов")
    positions = [list(table).index(row) for row in students]
    if positions != list(range(positions[0], positions[0] + len(positions))):
        raise MemoSelectionConflict("Строки студентов в приложении СЗ неоднозначны; Word сохранён без изменений")
    control = ET.Element(W + "sdt")
    props = ET.SubElement(control, W + "sdtPr")
    ET.SubElement(props, W + "tag", {W + "val": MEMO_STUDENT_ROWS_TAG + key})
    ET.SubElement(props, W + "alias", {W + "val": "Список студентов — синхронизация с карточкой"})
    offset = int(key[3:]) if key.startswith("id-") else int(__import__("hashlib").sha256(key.encode()).hexdigest()[:6], 16)
    ET.SubElement(props, W + "id", {W + "val": str(124204000 + offset)})
    content = ET.SubElement(control, W + "sdtContent")
    for row in students:
        table.remove(row)
        content.append(row)
    table.insert(positions[0], control)
    return control


def _student_tables(root):
    result = []
    for table in root.iter(W + "tbl"):
        rows = memo_table_rows(table)
        if not rows:
            continue
        headings = [text(cell).strip().casefold() for cell in rows[0].findall("w:tc", NS)]
        if headings == ["№", "фио", "группа"]:
            result.append(table)
    return result


def _owned_student_regions(root):
    parents = {child: node for node in root.iter() for child in node}
    result = {}
    for node in root.iter(W + "sdt"):
        tags = [tag.get(W + "val", "") for tag in node.findall("w:sdtPr/w:tag", NS)]
        if not any(tag.startswith(MEMO_STUDENT_ROWS_TAG) for tag in tags):
            continue
        if len(tags) != 1:
            raise MemoSelectionConflict("Повреждена служебная метка списка студентов в Word")
        key = tags[0][len(MEMO_STUDENT_ROWS_TAG):]
        content = node.find("w:sdtContent", NS)
        table = parents.get(node)
        if key in result or not re.fullmatch(r"id-[1-9][0-9]*|name-[0-9a-f]{24}|single", key) or \
            content is None or not list(content) or any(child.tag != W + "tr" or not _numbered_row(child) for child in content) or \
            table is None or table.tag != W + "tbl" or table not in _student_tables(root):
            raise MemoSelectionConflict("Повреждена или неоднозначна область студентов в Word")
        ancestor = table
        while ancestor in parents and ancestor.tag != W + "body":
            ancestor = parents[ancestor]
            if ancestor.tag == W + "sdt":
                tag = ancestor.find("w:sdtPr/w:tag", NS)
                if tag is not None and tag.get(W + "val", "").startswith(MEMO_DEPARTMENT_TAG) and \
                    tag.get(W + "val") != MEMO_DEPARTMENT_TAG + key:
                    raise MemoSelectionConflict("Кафедра приложения не совпадает со служебной меткой списка")
        result[key] = node
    return result


def memo_student_row_hashes(content):
    source, root, _ = read_package(content)
    try:
        return {key: _student_rows_digest(node.find("w:sdtContent", NS))
            for key, node in _owned_student_regions(root).items()}
    finally:
        source.close()


def _fill_student_rows(control, selected):
    content = control.find("w:sdtContent", NS)
    previous = list(content)
    sample = deepcopy(previous[0])
    desired = selected or [{"full_name": "", "study_group_title": ""} for _ in range(15)]
    if len(desired) > 5000:
        raise MemoSelectionConflict("Слишком большой список студентов для одного приложения")
    rows = []
    for number, student in enumerate(desired, 1):
        name, group = student.get("full_name", ""), student.get("study_group_title", "")
        if not isinstance(name, str) or not isinstance(group, str):
            raise MemoSelectionConflict("Некорректные данные студента для приложения")
        row = deepcopy(sample)
        for cell, value in zip(row.findall("w:tc", NS), (f"{number}.", name, group)):
            put(cell, value)
        rows.append(row)
    for row in previous:
        content.remove(row)
    content.extend(rows)


def replace_memo_student_selection(content, event, *, expected_hashes=None, original_sha256="", expected_group_hashes=None):
    """Target only owned student rows; never rebuild memo text or companions.

    Legacy empty tables may be tagged in place. Unknown nonempty tables and
    modified owned regions are explicit conflicts, even after a website Save.
    """
    import hashlib
    from zipfile import BadZipFile
    if not _planned_unsigned(event):
        raise MemoSelectionConflict("Подтверждённые и прошедшие проекты СЗ не изменяются")
    try:
        source, root, prefixes = read_package(content)
    except (BadZipFile, ET.ParseError, KeyError, ValueError) as exc:
        raise MemoSelectionConflict("Не удалось прочитать служебные поля проекта Word; файл сохранён без изменений") from exc
    before = ET.tostring(root)
    try:
        try:
            _memo_reference_controls(root)
        except ValueError as exc:
            raise MemoSelectionConflict(str(exc)) from exc
        regions = _owned_student_regions(root)
        draft = _selection(event)
        wanted = [row["subdivision_id"] for row in draft.get("departments", []) if row.get("status") == "draft"]
        expected_hashes = expected_hashes or {}
        for identifier in wanted:
            key = "id-" + str(identifier)
            if key not in regions:
                owned_blocks = [node for node in root.iter(W + "sdt") if any(
                    tag.get(W + "val") == MEMO_DEPARTMENT_TAG + key for tag in node.findall("w:sdtPr/w:tag", NS))]
                all_blocks = [node for node in root.iter(W + "sdt") if any(
                    tag.get(W + "val", "").startswith(MEMO_DEPARTMENT_TAG) for tag in node.findall("w:sdtPr/w:tag", NS))]
                units = getattr(event, "unit_ids", {getattr(event, "subdivision_id", None)})
                scope = owned_blocks[0] if len(owned_blocks) == 1 else root if not all_blocks and units == {identifier} else None
                tables = _student_tables(scope) if scope is not None else []
                if len(tables) != 1 or any(node in tables[0].iter(W + "sdt") for node in regions.values()):
                    raise MemoSelectionConflict("Не удалось однозначно определить приложение кафедры; Word не изменён")
                old_rows = [row for row in tables[0].findall("w:tr", NS)[1:] if _numbered_row(row)]
                empty = bool(old_rows) and all(not text(cell).strip() for row in old_rows for cell in row.findall("w:tc", NS)[1:])
                known_original = bool(original_sha256) and hashlib.sha256(content).hexdigest() == original_sha256
                if not empty and not known_original:
                    raise MemoSelectionConflict("В Word уже заполнен список студентов вручную. Выбор на сайте сохранён, Word не перезаписан")
                regions[key] = _wrap_student_rows(tables[0], key)
            control = regions[key]
            previous_rows = list(control.find("w:sdtContent", NS))
            selected = _selection_rows(event, identifier)
            current = _student_rows_digest(control.find("w:sdtContent", NS))
            desired_control = deepcopy(control)
            _fill_student_rows(desired_control, selected)
            # Number font formatting is deliberately confined to this region.
            holder = ET.Element(W + "tbl")
            actual_table = next(table for table in _student_tables(root) if control in list(table))
            header = deepcopy(actual_table.find("w:tr", NS))
            holder.append(header)
            holder.append(desired_control)
            compact_memo_table(holder)
            desired_hash = _student_rows_digest(desired_control.find("w:sdtContent", NS))
            if current != desired_hash:
                expected = expected_hashes.get(key)
                if expected is not None and expected != current:
                    raise MemoSelectionConflict("Список студентов в Word изменён вручную. Выбор на сайте сохранён; согласуйте правки перед обновлением Word")
                if expected is None and key in _owned_student_regions(ET.fromstring(before)) and not (
                    original_sha256 and hashlib.sha256(content).hexdigest() == original_sha256
                ):
                    raise MemoSelectionConflict("Не найдена исходная версия списка студентов; Word сохранён без изменений")
                parents = {child: parent for parent in root.iter() for child in parent}
                parent = parents[control]
                index = list(parent).index(control)
                parent.remove(control)
                parent.insert(index, desired_control)
                regions[key] = desired_control
            _sync_group_control(root, event, key, selected, previous_rows, expected_group_hashes)
            compact_memo_table(actual_table)
        hashes = {key: _student_rows_digest(node.find("w:sdtContent", NS)) for key, node in regions.items()}
        if len(ET.tostring(root, encoding="utf-8")) > 4 * 1024 * 1024:
            raise MemoSelectionConflict("Список слишком большой для редактируемого проекта Word; исходный файл сохранён")
        if ET.tostring(root) == before:
            source.close()
            return content, hashes
        return write_package(source, root, prefixes), hashes
    except Exception:
        source.close()
        raise


def memo_department_key(department):
    """Stable block identity; never infer an employee or a department by name."""
    import hashlib
    identifier = department.get("subdivision_id")
    if isinstance(identifier, int) and not isinstance(identifier, bool) and identifier > 0:
        return "id-" + str(identifier)
    # References and unit tests without directory IDs still have deterministic
    # keys. Live directory responses supply the authoritative subdivision_id.
    name = (department.get("name") or "").strip()
    short_name = (department.get("short_name") or "").strip()
    if not name and not short_name:
        raise ValueError("Для отдельной СЗ не указана кафедра")
    return "name-" + hashlib.sha256((name + "\n" + short_name).encode()).hexdigest()[:24]


def subject(event):
    return "Об участии студентов " + participation_title(event.title)


def order_reference(event):
    document = getattr(event, "latest_documents", {}).get("order")
    if document is None or not document.has_requisites:
        return ""
    title = document.doc_title.strip() or subject(event)
    return f" от {document.doc_date:%d.%m.%Y} № {document.doc_number} «{title}»"


def read_package(content):
    source = ZipFile(BytesIO(content))
    if source.getinfo("word/document.xml").file_size > 4 * 1024 * 1024:
        raise ValueError("Слишком большой текст проекта Word")
    xml = source.read("word/document.xml")
    prefixes = dict(pair for _event, pair in ET.iterparse(BytesIO(xml), events=["start-ns"]))
    for prefix, uri in prefixes.items():
        if prefix != "xml":
            ET.register_namespace(prefix, uri)
    return source, ET.fromstring(xml), prefixes


def write_package(source, root, prefixes):
    serialized = ET.tostring(root, encoding="utf-8")
    if len(serialized) > 4 * 1024 * 1024:
        source.close()
        raise MemoSelectionConflict("Список слишком большой для редактируемого проекта Word; исходный файл сохранён")
    for prefix, uri in prefixes.items():
        if prefix and prefix != "xml" and f"xmlns:{prefix}=".encode() not in serialized:
            root.set(f"xmlns:{prefix}", uri)
    output = BytesIO()
    with ZipFile(output, "w") as target:
        for info in source.infolist():
            target.writestr(info, ET.tostring(root, encoding="utf-8", xml_declaration=True)
                if info.filename == "word/document.xml" else source.read(info.filename))
    source.close()
    return output.getvalue()


def memo_body(paragraph, prefix, reference, suffix):
    put(paragraph, prefix)
    style = paragraph.find("w:r/w:rPr", NS)
    control = ET.SubElement(paragraph, W + "sdt")
    props = ET.SubElement(control, W + "sdtPr")
    ET.SubElement(props, W + "tag", {W + "val": ORDER_REFERENCE_TAG})
    ET.SubElement(props, W + "alias", {W + "val": "Реквизиты распоряжения — заполняет ИРИС"})
    ET.SubElement(props, W + "lock", {W + "val": "sdtContentLocked"})
    ET.SubElement(props, W + "id", {W + "val": "124202610"})
    contents = ET.SubElement(control, W + "sdtContent")
    run = ET.SubElement(contents, W + "r")
    if style is not None:
        run.append(deepcopy(style))
    ET.SubElement(run, W + "t", {XMLSPACE: "preserve"}).text = reference
    run = ET.SubElement(paragraph, W + "r")
    if style is not None:
        run.append(deepcopy(style))
    ET.SubElement(run, W + "t", {XMLSPACE: "preserve"}).text = suffix


def _memo_reference_controls(root):
    """Accept legacy one-field memos or complete owned department blocks only.

    Validate the whole document before changing any field. In particular, an
    accidentally copied control, a missing department's field, or a damaged tag
    must not lead to a partial update or replacement of surrounding staff text.
    """
    error = "В проекте СЗ повреждены служебные поля реквизитов. Откройте проект и проверьте его оформление."
    controls, blocks = [], []
    for node in root.iter(W + "sdt"):
        tags = [tag.get(W + "val", "") for tag in node.findall("w:sdtPr/w:tag", NS)]
        owned = [tag for tag in tags if tag.startswith((ORDER_REFERENCE_TAG, MEMO_DEPARTMENT_TAG))]
        if not owned:
            continue
        if len(tags) != 1:
            raise ValueError(error)
        tag = tags[0]
        if tag == ORDER_REFERENCE_TAG:
            contents = node.findall("w:sdtContent", NS)
            if len(contents) != 1 or not list(contents[0]) or any(
                child.tag != W + "r" for child in contents[0]):
                raise ValueError(error)
            # An order reference is plain text, never a nested field, link,
            # drawing or paragraph. Keep its existing run formatting intact.
            for run in contents[0]:
                if any(child.tag not in (W + "rPr", W + "t") for child in run):
                    raise ValueError(error)
            controls.append(node)
        elif tag.startswith(MEMO_DEPARTMENT_TAG) and re.fullmatch(
            r"(?:id-[1-9][0-9]*|name-[0-9a-f]{24})", tag[len(MEMO_DEPARTMENT_TAG):]
        ):
            blocks.append(node)
        else:
            raise ValueError(error)
    if not blocks:
        if len(controls) != 1:
            raise ValueError(error)
        return controls
    body = root.find("w:body", NS)
    tags = [block.find("w:sdtPr/w:tag", NS).get(W + "val") for block in blocks]
    if len(blocks) < 2 or len(set(tags)) != len(tags) or body is None or any(
        block not in list(body) for block in blocks
    ) or len(controls) != len(blocks):
        raise ValueError(error)
    found = []
    for block in blocks:
        contents = block.findall("w:sdtContent", NS)
        if len(contents) != 1:
            raise ValueError(error)
        references = [node for node in contents[0].iter(W + "sdt") if node in controls]
        if len(references) != 1:
            raise ValueError(error)
        found.extend(references)
    if set(found) != set(controls):
        raise ValueError(error)
    return controls


def replace_order_reference(content, event):
    """Change every validated owned field, keeping staff edits and appendices."""
    source, root, prefixes = read_package(content)
    try:
        controls = _memo_reference_controls(root)
    except ValueError:
        source.close()
        raise
    wanted = order_reference(event)
    if all(text(control.find("w:sdtContent", NS)) == wanted for control in controls):
        source.close()
        return content
    for control in controls:
        contents = control.find("w:sdtContent", NS)
        old_style = contents.find("w:r/w:rPr", NS)
        old_style = deepcopy(old_style) if old_style is not None else None
        contents.clear()
        run = ET.SubElement(contents, W + "r")
        if old_style is not None:
            run.append(old_style)
        ET.SubElement(run, W + "t", {XMLSPACE: "preserve"}).text = wanted
    return write_package(source, root, prefixes)


def signature_role(department, event):
    name = department.get("name") or event.subdivision_name or ""
    role = department.get("signature_role")
    if re.match(r"\s*институт\b", name, re.I) and (not role or role == "зав. кафедрой"):
        return "________________"
    return (department.get("signature_role") or "зав. кафедрой") + " " + (
        department.get("short_name") or event.subdivision_name or "________________")


def signature_table(prototype, event, departments):
    table = ET.Element(W + "tbl")
    props = ET.SubElement(table, W + "tblPr")
    ET.SubElement(props, W + "tblW", {W + "w": "5000", W + "type": "pct"})
    borders = ET.SubElement(props, W + "tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        ET.SubElement(borders, W + edge, {W + "val": "nil"})
    grid = ET.SubElement(table, W + "tblGrid")
    for width in ("6200", "3200"):
        ET.SubElement(grid, W + "gridCol", {W + "w": width})
    for department in departments or [{}]:
        row = ET.SubElement(table, W + "tr")
        values = [signature_role(department, event), initials(department.get("signatory", department.get("head")))]
        for value, width, align in zip(values, ("3300", "1700"), ("left", "right")):
            cell = ET.SubElement(row, W + "tc")
            cp = ET.SubElement(cell, W + "tcPr")
            ET.SubElement(cp, W + "tcW", {W + "w": width, W + "type": "pct"})
            paragraph = deepcopy(prototype)
            put(paragraph, value)
            pp = paragraph.find("w:pPr", NS)
            if pp is None:
                pp = ET.SubElement(paragraph, W + "pPr")
            for child in list(pp):
                if child.tag in (W + "tabs", W + "ind", W + "jc", W + "numPr"):
                    pp.remove(child)
            ET.SubElement(pp, W + "jc", {W + "val": align})
            ET.SubElement(pp, W + "ind", {W + "left": "0", W + "firstLine": "0"})
            cell.append(paragraph)
    return table


def format_memo_number_cells(root):
    """Set only participant row numbers, preserving text and every other cell."""
    count = 0
    for table in root.iter(W + "tbl"):
        rows = memo_table_rows(table)
        if not rows:
            continue
        headings = [text(cell).strip().casefold() for cell in rows[0].findall("w:tc", NS)]
        if len(headings) != 3 or "№" not in headings[0] or headings[1] != "фио" or headings[2] != "группа":
            continue
        for row in rows[1:]:
            cell = row.find("w:tc", NS)
            if cell is None or not re.fullmatch(r"\s*[0-9]+[.)]?\s*", text(cell)):
                continue
            count += 1
            properties = []
            for paragraph in cell.findall("w:p", NS):
                pp = paragraph.find("w:pPr", NS)
                if pp is None:
                    pp = ET.Element(W + "pPr")
                    paragraph.insert(0, pp)
                rp = pp.find("w:rPr", NS)
                if rp is None:
                    rp = ET.SubElement(pp, W + "rPr")
                properties.append(rp)
            for run in cell.iter(W + "r"):
                rp = run.find("w:rPr", NS)
                if rp is None:
                    rp = ET.Element(W + "rPr")
                    run.insert(0, rp)
                properties.append(rp)
            for rp in properties:
                fonts = rp.find("w:rFonts", NS)
                if fonts is None:
                    fonts = ET.Element(W + "rFonts")
                    rp.insert(0, fonts)
                for attribute in list(fonts.attrib):
                    if attribute.lower().endswith("theme"):
                        del fonts.attrib[attribute]
                for script in ("ascii", "hAnsi", "eastAsia", "cs"):
                    fonts.set(W + script, "Times New Roman")
                for size in ("sz", "szCs"):
                    node = rp.find("w:" + size, NS)
                    if node is None:
                        node = ET.SubElement(rp, W + size)
                    node.set(W + "val", "28")
    return count


def normalize_memo_number_fonts(content):
    """Patch an existing Word in place; never regenerate staff-authored content."""
    source, root, prefixes = read_package(content)
    before = ET.tostring(root)
    format_memo_number_cells(root)
    if ET.tostring(root) == before:
        source.close()
        return content
    return write_package(source, root, prefixes)


def generate_example(kind, event, departments):
    from src.services.historical_source_details import actual_dates, dates_text, accompanying_staff as historical_staff
    historical_dates = actual_dates(event)
    source_companions = historical_staff(event)
    if kind == "memo" and len(departments) > 1:
        return generate_department_memos(event, departments)
    path = ASSETS / ("directive-example.docx" if kind == "directive" else "memo-example.docx")
    source, root, prefixes = read_package(path.read_bytes())
    body = root.find("w:body", NS)
    slots = list(body)
    day = (getattr(event, "held_on", None) if kind == "memo" else None) or event.planned_from
    date = day.strftime("%d.%m.%Y") if day else "__.__.____"
    if kind == 'memo' and historical_dates:
        date = dates_text(historical_dates)
    year = str(day.year) if day else "____"
    fallback_unit = "" if not departments and re.match(r"\s*институт\b", event.subdivision_name or "", re.I) else event.subdivision_name
    units = departments_genitive(departments, fallback_unit)
    address = (normalized_event_venue(event.venue) if _planned_unsigned(event) else event.venue.strip().rstrip(".")) or "________________"
    address_prefix = "по адресу " if _planned_unsigned(event) else "по адресу: "
    partner = event.industrial_partner.strip().rstrip(".")
    if kind == "directive":
        put(slots[3], subject(event))
        body.remove(slots[4])
        for node in slots[6].iter(W + "t"):
            if node.text:
                node.text = node.text.replace("2026", year)
        partner_text = f" Мероприятие реализуется при поддержке индустриального партнёра {partner}." if partner else ""
        put(slots[7], f"1. Направить студентов _-го курсов {units} {long_date(day)} для участия {participation_title(event.title)} {address_prefix}{address}.{partner_text}")
        accompanied = joined([accompanying_staff(dict(d, accompanying=person))
            for d in departments for person in ([p for p in source_companions if p['subdivision_id']==d.get('subdivision_id')]
                if source_companions is not None else [d.get('accompanying')])]) or "________________"
        control = joined([control_staff(d) for d in departments]) or "________________"
        put(slots[8], f"2. Ответственными за организацию участия студентов и их сопровождение назначить {accompanied}.")
        put(slots[9], f"3. Контроль за исполнением настоящего распоряжения возложить на {control}.")
        # Keep the final instruction and both signature lines together. With
        # several departments a signature must not become an otherwise empty page.
        for paragraph in slots[9:13]:
            pp = paragraph.find("w:pPr", NS)
            if pp is None:
                pp = ET.SubElement(paragraph, W + "pPr")
            for tag in ("keepNext", "keepLines") if paragraph is not slots[12] else ("keepLines",):
                if pp.find("w:" + tag, NS) is None:
                    ET.SubElement(pp, W + tag)
    else:
        department = departments[0] if departments else {}
        signatory = department.get("signatory", department.get("head"))
        put(slots[2], "от " + signature_role(department, event))
        put(slots[3], initials(signatory, "gent" if department.get("control_exception") else "nomn"))
        put(slots[6], subject(event))
        partner_text = f" Мероприятие реализовывалось при поддержке индустриального партнёра {partner}." if partner else ""
        memo_body(slots[11], f"Сообщаю Вам, что {date} во исполнение Вашего распоряжения",
            order_reference(event),
            f" было организовано участие студентов {units} {GROUPS_PLACEHOLDER} в мероприятии, проходившем {address_prefix}{address}.{partner_text} " +
            MEMO_PURPOSE)
        if _planned_unsigned(event):
            chosen_groups = _selection_rows(event, department.get("subdivision_id", getattr(event, "subdivision_id", None)))
            _insert_group_control(slots[11], _table_key(event, department), memo_groups_phrase(chosen_groups))
        put(slots[12], "Список участников мероприятия приведён в приложении.")
        index = list(body).index(slots[15])
        body.remove(slots[15])
        body.insert(index, signature_table(slots[15], event, departments))
        put(slots[17], "Приложение к служебной записке")
        after = list(body).index(slots[17]) + 1
        for line in [signature_role(department, event), initials(signatory)]:
            paragraph = deepcopy(slots[17])
            # Only the first paragraph starts the appendix page.
            for br in list(paragraph.iter(W + "br")):
                for parent in paragraph.iter():
                    if br in list(parent):
                        parent.remove(br)
                        break
            pp = paragraph.find("w:pPr", NS)
            if pp is not None:
                for br in pp.findall("w:pageBreakBefore", NS):
                    pp.remove(br)
            put(paragraph, line)
            body.insert(after, paragraph)
            after += 1
        put(slots[19], "Список участников " + event_title(event.title, "gent"))
        body.remove(slots[20])
        put(slots[21], dates_text(historical_dates) if historical_dates else long_date(day))
        table = slots[23]
        rows = table.findall("w:tr", NS)
        sample = deepcopy(rows[1])
        for row in rows[1:]:
            table.remove(row)
        header_props = rows[0].find("w:trPr", NS)
        if header_props is None:
            header_props = ET.SubElement(rows[0], W + "trPr")
        ET.SubElement(header_props, W + "tblHeader")
        companions = {}
        for d in departments:
            people = [p for p in source_companions if p['subdivision_id']==d.get('subdivision_id')] if source_companions is not None else [d.get('accompanying')]
            for person in people:
                if person:
                    companions[person.get("profile_id") or person["full_name"]] = person
        values = [[f"{n}.", "", ""] for n in range(1, 16)]
        values += [["", p["full_name"], accompanying_caption(p)] for p in companions.values()]
        if not companions and source_companions is None:
            values.append(["", "________________", "________________, сопровождение студентов"])
        for row_values in values:
            row = deepcopy(sample)
            for paragraph in row.iter(W + "p"):
                pp = paragraph.find("w:pPr", NS)
                if pp is not None:
                    for child in list(pp):
                        if child.tag in (W + "numPr", W + "ind", W + "tabs"):
                            pp.remove(child)
                    align = pp.find("w:jc", NS)
                    if align is None:
                        align = ET.SubElement(pp, W + "jc")
                    align.set(W + "val", "center")
                    ET.SubElement(pp, W + "ind", {W + "left": "0", W + "right": "0", W + "firstLine": "0", W + "hanging": "0"})
            rp = row.find("w:trPr", NS)
            if rp is None:
                rp = ET.SubElement(row, W + "trPr")
            for height in rp.findall("w:trHeight", NS):
                height.set(W + "hRule", "atLeast")
            ET.SubElement(rp, W + "cantSplit")
            for cell, value in zip(row.findall("w:tc", NS), row_values):
                put(cell, value)
            table.append(row)
        control = _wrap_student_rows(table, _table_key(event, department))
        chosen = _selection_rows(event, department.get("subdivision_id", getattr(event, "subdivision_id", None)))
        if chosen is not None:
            _fill_student_rows(control, chosen)
        compact_memo_table(table)
        format_memo_number_cells(root)
    return write_package(source, root, prefixes)


def generate_department_memos(event, departments):
    """One Word package: each department's memo, then its own appendix.

    Reuse the exact single-department generator rather than sharing its staff
    and signatures across departments. The reference package is the same for
    every block, so headers, styles, media and relationships remain unchanged.
    """
    keys = [memo_department_key(department) for department in departments]
    if len(keys) < 2 or len(set(keys)) != len(keys):
        raise ValueError("Для каждой служебной записки нужна отдельная кафедра")
    packages = [generate_example("memo", event, [department]) for department in departments]
    source, root, prefixes = read_package(packages[0])
    body = root.find("w:body", NS)
    section = deepcopy(body.find("w:sectPr", NS))
    for node in list(body):
        body.remove(node)
    for index, (key, package) in enumerate(zip(keys, packages)):
        part, part_root, _ = read_package(package)
        try:
            part_body = part_root.find("w:body", NS)
            block = ET.SubElement(body, W + "sdt")
            props = ET.SubElement(block, W + "sdtPr")
            ET.SubElement(props, W + "tag", {W + "val": MEMO_DEPARTMENT_TAG + key})
            ET.SubElement(props, W + "alias", {W + "val": "СЗ и приложение одной кафедры"})
            ET.SubElement(props, W + "id", {W + "val": str(124203000 + index)})
            contents = ET.SubElement(block, W + "sdtContent")
            for node in part_body:
                if node.tag != W + "sectPr":
                    contents.append(deepcopy(node))
            # A semantic page-break-before avoids an empty separator page.
            if index:
                first = contents.find("w:p", NS)
                pp = first.find("w:pPr", NS)
                if pp is None:
                    pp = ET.Element(W + "pPr")
                    first.insert(0, pp)
                if pp.find("w:pageBreakBefore", NS) is None:
                    ET.SubElement(pp, W + "pageBreakBefore")
            reference = next(node for node in block.iter(W + "sdt")
                if any(tag.get(W + "val") == ORDER_REFERENCE_TAG
                    for tag in node.findall("w:sdtPr/w:tag", NS)))
            reference.find("w:sdtPr/w:id", NS).set(W + "val", str(124202610 + index))
            for student_control in block.iter(W + "sdt"):
                if any(tag.get(W + "val", "").startswith(MEMO_STUDENT_ROWS_TAG)
                    for tag in student_control.findall("w:sdtPr/w:tag", NS)):
                    student_control.find("w:sdtPr/w:id", NS).set(W + "val", str(124204000 + index))
        finally:
            part.close()
    if section is not None:
        body.append(section)
    _memo_reference_controls(root)
    return write_package(source, root, prefixes)


def upgrade_original_department_memo(content, event, departments, *, original_sha256):
    """Explicit, guarded upgrade; never run automatically during normal reads.

    The caller supplies the original generation SHA from retained metadata or
    a separately reviewed original-generation inventory, not the current
    downloaded file's hash. Edited or unidentifiable old projects are refused.
    """
    import hashlib
    if not re.fullmatch(r"[0-9a-f]{64}", original_sha256 or "") or not \
        hashlib.sha256(content).hexdigest() == original_sha256:
        raise ValueError("Проект изменён сотрудником: автоматическая замена СЗ запрещена")
    if getattr(event, "status", "planned") != "planned" or getattr(event, "held_on", None):
        raise ValueError("Завершённые мероприятия не изменяются")
    if getattr(event, "latest_documents", {}).get("memo"):
        raise ValueError("После загрузки скана автоматическая замена СЗ запрещена")
    source, root, _ = read_package(content)
    try:
        controls = _memo_reference_controls(root)
        if any(tag.get(W + "val", "").startswith(MEMO_DEPARTMENT_TAG)
            for tag in root.iter(W + "tag")):
            return content  # Already migrated; no regeneration or user edit loss.
        if len(controls) != 1 or len(departments) < 2:
            raise ValueError("Не найден исходный проект СЗ нескольких кафедр")
    finally:
        source.close()
    return generate_department_memos(event, departments)


def _memo_scan_complete(event):
    # Real Event implements the department coverage contract. Keep fixture and
    # historical single-memo callers compatible without broadening coverage.
    return getattr(event, "memo_coverage_complete",
        bool(getattr(event, "latest_documents", {}).get("memo")))


async def ensure_event_templates(event, files_client, users_client, *, upgrade_legacy=False):
    import hashlib
    if getattr(event,'review_status','')=='accepted' or getattr(event,'status','planned')=='cancelled':
        return
    metadata = json.loads(event.templates_json or "{}")
    latest = getattr(event, 'latest_documents', {})
    pending = [kind for kind, scan_kind in (("directive", "order"), ("memo", "memo"))
        if not (kind == "memo" and (metadata.get("memo", {}).get("retired") or
            latest.get("memo") and not metadata.get("memo", {}).get("file_id")))
        and not (_memo_scan_complete(event) if kind == "memo" else latest.get(scan_kind)) and (not metadata.get(kind, {}).get("file_id")
        or upgrade_legacy and metadata.get(kind, {}).get("version", 0) < TEMPLATE_VERSION)]
    if not pending:
        return
    units = [row.subdivision_id for row in event.subdivisions] or ([event.subdivision_id] if event.subdivision_id else [])
    people = await users_client.department_people(units) if users_client is not None else {"items": []}
    from src.services.cat_responsibility import template_departments
    departments = template_departments(event, people.get("items") or [])
    for kind, filename in [("directive", "Проект_распоряжения.docx"), ("memo", "Проект_служебной_записки.docx")]:
        if kind not in pending:
            continue
        content = generate_example(kind, event, departments)
        uploaded = await files_client.upload(folder=event.cloud_folder_path, filename=filename,
            content=content, content_type=CONTENT_TYPE, owner_profile_id=event.created_by_profile_id)
        if not uploaded.get("id"):
            raise RuntimeError("Хранилище не вернуло идентификатор проекта")
        previous = metadata.get(kind)
        if previous and previous.get("file_id"):
            metadata[f"archived_{kind}_{previous['file_id']}"] = previous
        metadata[kind] = {"file_id": uploaded["id"], "filename": filename, "version": TEMPLATE_VERSION,
            "sha256": hashlib.sha256(content).hexdigest(),
            "url": f"/api/events/events/{event.id}/templates/{kind}",
            "edit_url": f"/api/events/events/{event.id}/templates/{kind}/edit"}
        if kind == "memo":
            metadata[kind]["student_rows_hashes"] = memo_student_row_hashes(content)
            metadata[kind]["student_group_hashes"] = memo_group_hashes(content)
            if len(departments) > 1:
                metadata[kind]["department_keys"] = [memo_department_key(d) for d in departments]
        event.templates_json = json.dumps(metadata, ensure_ascii=False)


async def sync_memo_requisites(event, files_client):
    if _memo_scan_complete(event):
        return
    metadata = json.loads(event.templates_json or "{}")
    memo = metadata.get("memo") or {}
    if not memo.get("file_id") or memo.get("version", 0) < TEMPLATE_VERSION:
        return
    response = await files_client.open_template_content(int(memo["file_id"]))
    try:
        content = await response.aread()
        changed = replace_order_reference(content, event)
        if changed != content:
            await files_client.replace_template_content(int(memo["file_id"]), changed, etag=response.headers.get("etag", ""))
        memo["requisites_status"] = "synced"
        memo["requisites_error"] = ""
        memo["order_reference"] = order_reference(event)
    finally:
        await response.aclose()
    event.templates_json = json.dumps(metadata, ensure_ascii=False)


async def _accepted_documentary_cleanup_scan(event, files_client):
    """Retire an unused SZ draft only for explicit, accepted PDF evidence."""
    from hashlib import sha256
    from src.services.documentary_evidence_application import (
        policy_for, documentary_coverage_complete, documentary_marker,
    )
    if getattr(event, 'review_status', '') != 'accepted':
        return None
    from src.services.reporting_evidence_confirmation import reporting_coverage_complete, coverage_documents
    if event.is_complete and reporting_coverage_complete(event):
        checked = []
        for document, marker in coverage_documents(event):
            response = await files_client.open_content(document.file_id)
            try:
                digest, size, prefix = sha256(), 0, b''
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > 40 * 1024 * 1024:
                        raise ValueError('Подтверждающий PDF превышает лимит; проект СЗ сохранён')
                    prefix = (prefix + chunk)[:5]
                    digest.update(chunk)
                binding = marker['document_binding']
                valid_prefix = (prefix == b'%PDF-' or (marker.get('confirmation_method') == 'signed_memo'
                    and (prefix.startswith(b'\x89PNG') or prefix.startswith(b'\xff\xd8\xff'))))
                if not valid_prefix or digest.hexdigest() != binding['document_sha256'] or size != binding['size_bytes']:
                    raise ValueError('Подтверждающий скан изменён; проект СЗ сохранён')
            finally:
                await response.aclose()
            checked.append(document)
        return min(checked, key=lambda d: d.id) if checked else None
    policy = policy_for(event)
    if (policy is None or policy.get('retire_memo_projects_after_acceptance') is not True
            or not event.is_complete or not documentary_coverage_complete(event)):
        return None
    checked = []
    for document in event.documents:
        marker = documentary_marker(document)
        if (marker is None or marker.get('event_id') != event.id
                or marker.get('import_fingerprint') != policy['fingerprint']
                or marker.get('original_sha256') not in policy['source_sha256s']
                or marker.get('event_title') != event.title
                or marker.get('held_on') != event.held_on.isoformat()):
            continue
        from src.services.native_document_roles import retained_excel_order_ownership
        valid_excel_order = retained_excel_order_ownership(document)
        if (not document.file_id or (document.kind != 'other' and not valid_excel_order)
                or not document.file_name.lower().endswith('.pdf')
                or document.content_type != 'application/pdf'):
            return None
        response = await files_client.open_content(document.file_id)
        try:
            digest, size, prefix = sha256(), 0, b''
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > 40 * 1024 * 1024:
                    raise ValueError('Подтверждающий PDF превышает лимит; проект СЗ сохранён')
                prefix = (prefix + chunk)[:5]
                digest.update(chunk)
            if prefix != b'%PDF-' or digest.hexdigest() != marker['document_sha256']:
                raise ValueError('Подтверждающий PDF изменён; проект СЗ сохранён')
        finally:
            await response.aclose()
        checked.append(document)
    return min(checked, key=lambda d: d.id) if checked else None


async def cleanup_signed_templates(session, event, files_client):
    """A committed signed scan retires its Word projects, including old versions."""
    metadata = json.loads(event.templates_json or '{}')
    latest = getattr(event, 'latest_documents', {})
    for kind, scan_kind in (('directive', 'order'), ('memo', 'memo')):
        scan = latest.get(scan_kind)
        documentary_scan = False
        if kind == 'memo' and (scan is None or not _memo_scan_complete(event)):
            evidence_scan = await _accepted_documentary_cleanup_scan(event, files_client)
            if evidence_scan is not None:
                scan, documentary_scan = evidence_scan, True
        if scan is None or not scan.file_id:
            continue
        if kind == 'memo' and not documentary_scan and not _memo_scan_complete(event):
            continue
        keys = [key for key in metadata if key == kind or key.startswith('archived_' + kind + '_')]
        ids = {int(metadata[key]['file_id']) for key in keys if metadata[key].get('file_id')}
        drafts = [doc for doc in event.documents if kind == 'directive' and doc.kind == 'order_draft'
            and doc.file_name.lower().endswith(('.docx', '.doc'))]
        ids.update(doc.file_id for doc in drafts if doc.file_id)
        if ids:
            await files_client.cleanup_signed_projects(event.cloud_folder_path, scan.file_id, sorted(ids))
        for key in keys:
            metadata.pop(key, None)
        metadata[kind] = {'version': TEMPLATE_VERSION, 'retired': True,
            **({'documentary_document_id': scan.id, 'retirement_reason': 'accepted_documentary_evidence'}
               if documentary_scan else {'signed_document_id': scan.id})}
        for doc in drafts:
            await session.delete(doc)
        event.templates_json = json.dumps(metadata, ensure_ascii=False)


async def sync_memo_student_selection(event, files_client, *, selection_version):
    """Read, validate and conditionally replace one existing editable Word only."""
    metadata = json.loads(event.templates_json or "{}")
    selection = metadata.get("student_selection_v1") or {}
    version = selection.get("version", 0)
    if selection_version != version:
        return  # An old job must never apply or report success for a new Save.
    memo = metadata.get("memo") or {}
    if memo.get("retired") or not memo.get("file_id") or _memo_scan_complete(event) or not _planned_unsigned(event):
        metadata["student_selection_sync"] = {"version": version, "status": "blocked",
            "error": "Редактируемого проекта СЗ нет или он уже заменён подписанными сканами. Новый Word не создавался"}
        event.templates_json = json.dumps(metadata, ensure_ascii=False)
        return
    response = await files_client.open_template_content(int(memo["file_id"]))
    try:
        content = await response.aread()
        changed, hashes = replace_memo_student_selection(content, event,
            expected_hashes=memo.get("student_rows_hashes"), original_sha256=memo.get("sha256", ""),
            expected_group_hashes=memo.get("student_group_hashes"))
        if changed != content:
            await files_client.replace_template_content(int(memo["file_id"]), changed, etag=response.headers.get("etag", ""))
        memo["student_rows_hashes"] = hashes
        memo["student_group_hashes"] = memo_group_hashes(changed)
        metadata["student_selection_sync"] = {"version": version, "status": "done", "error": ""}
        event.templates_json = json.dumps(metadata, ensure_ascii=False)
    except MemoSelectionConflict as exc:
        metadata["student_selection_sync"] = {"version": version, "status": "blocked", "error": str(exc)}
        event.templates_json = json.dumps(metadata, ensure_ascii=False)
        raise
    finally:
        await response.aclose()
