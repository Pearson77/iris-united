"""Signed curator-work confirmation derived from the supplied reference; no AI.

Only document.xml variable slots and authorized upright font formatting change.
Existing relationship IDs, images, styles and opaque parts are preserved.
"""
from __future__ import annotations
from copy import deepcopy
from datetime import date
from io import BytesIO
from pathlib import Path
import hashlib
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile
from src.services.russian_text import long_date, morphology, personal_name, department_tail, gender

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
NS = {'w': W}
REFERENCE_SHA256 = '618b46ecdd30099808936c6a48ac0d4e23db7586e4f330a0839a596363a3990e'
REFERENCE = Path(__file__).resolve().parents[1] / 'assets/curator_report_reference.docx'


def text(node):
    return ''.join(item.text or '' for item in node.findall('.//w:t', NS))


def set_text(paragraph, value):
    """Keep the source paragraph/run properties, never touch drawings."""
    nodes = paragraph.findall('.//w:t', NS)
    if not nodes:
        run = ET.SubElement(paragraph, f'{{{W}}}r')
        nodes = [ET.SubElement(run, f'{{{W}}}t')]
    nodes[0].text = value
    nodes[0].set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')
    for item in nodes[1:]:
        item.text = ''


def upright_tnr14(root):
    """Explicitly override template placeholder italics and inherited fonts."""
    targets = list(root.findall('.//w:r', NS))
    for paragraph in root.findall('.//w:p', NS):
        pp = paragraph.find('w:pPr', NS)
        if pp is None:
            pp = ET.Element(f'{{{W}}}pPr')
            paragraph.insert(0, pp)
        targets.append(pp)
    for target in targets:
        rp = target.find('w:rPr', NS)
        if rp is None:
            rp = ET.Element(f'{{{W}}}rPr')
            if target.tag == f'{{{W}}}pPr':
                target.append(rp)
            else:
                target.insert(0, rp)
        fonts = rp.find('w:rFonts', NS)
        if fonts is None:
            fonts = ET.SubElement(rp, f'{{{W}}}rFonts')
        fonts.attrib.clear()
        fonts.attrib.update({f'{{{W}}}{name}': 'Times New Roman' for name in ('ascii','hAnsi','cs','eastAsia')})
        for name, value in [('sz','28'),('szCs','28'),('i','0'),('iCs','0')]:
            nodes = rp.findall('w:' + name, NS)
            if not nodes:
                nodes = [ET.SubElement(rp, f'{{{W}}}{name}')]
            for node in nodes:
                node.set(f'{{{W}}}val', value)


def curator_genitive(payload):
    """Inflect only verified job head words and canonical person name locally."""
    position = re.sub(r'\s+', ' ', payload.get('curator_position') or '').strip().lower()
    # A job's dependent department is supplied separately from the canonical DB.
    position = re.split(r'\bкафедр(?:а|ы|ой)\b', position, maxsplit=1)[0].strip()
    acting = re.match(r'^(?:и\.\s*о\.|исполняющий обязанности|исполняющая обязанности)\s*', position)
    if acting:
        position = position[acting.end():]
    words, result = position.split(), []
    for index, word in enumerate(words):
        parses = [p for p in morphology().parse(word) if p.tag.case == 'nomn'
                  and p.tag.number == 'sing' and p.tag.POS in ('ADJF', 'PRTF', 'NOUN')
                  and p.is_known]
        parsed = next((p for p in parses if p.tag.POS in ('ADJF', 'PRTF')), None) if index < len(words) - 1 else None
        parsed = parsed or next(iter(parses), None)
        form = parsed.inflect({'gent', 'sing'}) if parsed else None
        if form is None:
            # Preserve an unrecognised literal role, never invent a job title.
            result.extend(words[index:])
            break
        result.append(form.word)
        if parsed.tag.POS == 'NOUN':
            result.extend(words[index + 1:])
            break
    role = ' '.join(result) or 'куратора учебной группы'
    if acting:
        role = ('исполняющей обязанности ' if gender({'full_name': payload['curator_name']}) == 'femn' else 'исполняющего обязанности ') + role
    subdivision = (payload.get('curator_subdivision') or '').strip()
    if subdivision:
        if re.match(r'^кафедра\b', subdivision, re.I):
            role += (' кафедрой ' if 'заведующ' in role else ' кафедры ') + department_tail({'name': subdivision})
        else:
            # Non-department unit names are literal, rather than guessed cases.
            role += ' ' + subdivision
    return role + ' ' + personal_name({'full_name': payload['curator_name']}, 'gent')


def keep_signature_with_context(root, paragraph):
    """Exactly two empty lines, kept with the original signature drawing."""
    body = root.find('w:body', NS)
    elements = list(body)
    position = elements.index(paragraph)
    stock_blanks = []
    for element in elements[position + 1:]:
        if element.tag == f'{{{W}}}tbl' and element.find('.//w:drawing', NS) is not None:
            signature = element
            break
        if (element.tag == f'{{{W}}}p' and not text(element).strip()
                and not any(element.find('.//w:' + tag, NS) is not None for tag in ('drawing','pict','br','sectPr'))):
            stock_blanks.append(element)
        else:
            raise ValueError('Перед подписью изменена структура исходной формы')
    else:
        raise ValueError('В форме не найдена таблица подписи')
    for blank in stock_blanks:
        body.remove(blank)
    keep = [paragraph]
    for offset in range(2):
        blank = ET.Element(f'{{{W}}}p')
        pp = ET.SubElement(blank, f'{{{W}}}pPr')
        ET.SubElement(pp, f'{{{W}}}spacing', {f'{{{W}}}before': '0', f'{{{W}}}after': '0', f'{{{W}}}line': '276', f'{{{W}}}lineRule': 'auto'})
        ET.SubElement(blank, f'{{{W}}}r')
        body.insert(list(body).index(signature), blank)
        keep.append(blank)
    for item in keep:
        pp = item.find('w:pPr', NS)
        if pp is None:
            pp = ET.Element(f'{{{W}}}pPr')
            item.insert(0, pp)
        for tag in ('keepNext', 'keepLines'):
            for node in pp.findall('w:' + tag, NS):
                pp.remove(node)
        index = 1 if len(pp) and pp[0].tag == f'{{{W}}}pStyle' else 0
        for offset, tag in enumerate(('keepNext', 'keepLines')):
            pp.insert(index + offset, ET.Element(f'{{{W}}}{tag}', {f'{{{W}}}val': '1'}))
    # Only the caption cell's inner inset changes. Table grid/drawing stay exact.
    cell = signature.find('w:tr/w:tc', NS)
    properties = cell.find('w:tcPr', NS)
    margins = properties.find('w:tcMar', NS)
    if margins is None:
        margins = ET.SubElement(properties, f'{{{W}}}tcMar')
    for name in ('left', 'start'):
        node = margins.find('w:' + name, NS)
        if node is None:
            node = ET.SubElement(margins, f'{{{W}}}{name}')
        node.attrib.update({f'{{{W}}}w': '0', f'{{{W}}}type': 'dxa'})


def safe_filename(value, maximum=130):
    value = re.sub(r'[\\/:*?"<>|\x00-\x1f]', ' ', value)
    return re.sub(r'\s+', ' ', value).strip(' .')[:maximum].rstrip(' .') or 'Мероприятие'


def curator_report_venue(value):
    """Normalize derived confirmation text only; source event/signed files stay literal."""
    from src.services.event_templates import normalized_event_venue
    original = (value or '').strip().rstrip('.')
    parenthetical = re.fullmatch(r'РТУ\s+МИРЭА\s*\((.+)\)', original, re.I)
    if parenthetical:
        inner = normalized_event_venue(parenthetical.group(1))
        if inner.startswith('г. Москва, пр-кт Вернадского, '):
            return inner
    return normalized_event_venue(value)


def set_cell_text(paragraph, value):
    """Retain explicit source line breaks as OOXML breaks, without shrinking text."""
    set_text(paragraph, value)
    lines = value.splitlines()
    if len(lines) <= 1:
        return
    node = paragraph.find('.//w:t', NS)
    run = next(run for run in paragraph.findall('.//w:r', NS) if node in list(run))
    node.text = lines[0]
    position = list(run).index(node) + 1
    for line in lines[1:]:
        run.insert(position, ET.Element(f'{{{W}}}br'))
        position += 1
        part = ET.Element(f'{{{W}}}t', {'{http://www.w3.org/XML/1998/namespace}space': 'preserve'})
        part.text = line
        run.insert(position, part)
        position += 1


def compact_participant_table(table):
    """Source examples mark every row as a header: only the real header repeats."""
    # Fixed source grid prevents a long FIO from stretching or clipping columns.
    table_properties = table.find('w:tblPr', NS)
    if table_properties is None:
        table_properties = ET.Element(f'{{{W}}}tblPr')
        table.insert(0, table_properties)
    layout = table_properties.find('w:tblLayout', NS)
    if layout is None:
        layout = ET.Element(f'{{{W}}}tblLayout')
        look = table_properties.find('w:tblLook', NS)
        table_properties.insert(list(table_properties).index(look) if look is not None else len(table_properties), layout)
    layout.set(f'{{{W}}}type', 'fixed')
    for cell in table.findall('w:tr/w:tc', NS):
        properties = cell.find('w:tcPr', NS)
        if properties is None:
            properties = ET.Element(f'{{{W}}}tcPr')
            cell.insert(0, properties)
        for tag in ('noWrap', 'tcFitText'):
            for node in properties.findall('w:' + tag, NS):
                properties.remove(node)
            node = ET.Element(f'{{{W}}}{tag}', {f'{{{W}}}val': '0'})
            align = properties.find('w:vAlign', NS)
            properties.insert(list(properties).index(align) if align is not None else len(properties), node)
    for index, row in enumerate(table.findall('w:tr', NS)):
        properties = row.find('w:trPr', NS)
        if properties is None:
            properties = ET.SubElement(row, f'{{{W}}}trPr')
        for child in list(properties):
            if child.tag in (f'{{{W}}}tblHeader', f'{{{W}}}trHeight', f'{{{W}}}cantSplit'):
                properties.remove(child)
        ET.SubElement(properties, f'{{{W}}}cantSplit')
        if index == 0:
            ET.SubElement(properties, f'{{{W}}}tblHeader')
        for paragraph in row.findall('.//w:p', NS):
            pp = paragraph.find('w:pPr', NS)
            if pp is None:
                pp = ET.Element(f'{{{W}}}pPr')
                paragraph.insert(0, pp)
            spacing = pp.find('w:spacing', NS)
            if spacing is None:
                spacing = ET.SubElement(pp, f'{{{W}}}spacing')
            spacing.attrib.clear()
            spacing.attrib.update({f'{{{W}}}before': '0', f'{{{W}}}after': '0', f'{{{W}}}line': '276', f'{{{W}}}lineRule': 'auto'})
            keep = pp.find('w:keepNext', NS)
            if keep is None:
                keep = ET.SubElement(pp, f'{{{W}}}keepNext')
            keep.set(f'{{{W}}}val', '0')
        for run in row.findall('.//w:r', NS):
            rp = run.find('w:rPr', NS)
            if rp is None:
                rp = ET.Element(f'{{{W}}}rPr')
                run.insert(0, rp)
            fonts = rp.find('w:rFonts', NS)
            if fonts is None:
                fonts = ET.SubElement(rp, f'{{{W}}}rFonts')
            fonts.attrib.clear()
            fonts.attrib.update({f'{{{W}}}{name}': 'Times New Roman' for name in ('ascii', 'hAnsi', 'cs', 'eastAsia')})
            for name in ('sz', 'szCs'):
                size = rp.find('w:' + name, NS)
                if size is None:
                    size = ET.SubElement(rp, f'{{{W}}}{name}')
                size.set(f'{{{W}}}val', '28')


def make_report_docx(payload: dict) -> bytes:
    source = REFERENCE.read_bytes()
    if hashlib.sha256(source).hexdigest() != REFERENCE_SHA256:
        raise ValueError('Исходная форма подтверждения изменена; требуется проверка шаблона')
    participants = payload['participants']
    if not participants or len(participants) > 2000:
        raise ValueError('Для подтверждения необходим фактический список участников группы')
    day = date.fromisoformat(payload['held_on'])
    from src.services.historical_source_details import dates_text
    historical_dates = payload.get('historical_actual_dates')
    date_caption = dates_text(historical_dates) if historical_dates else day.strftime('%d.%m.%Y')
    year = day.year if day.month >= 9 else day.year - 1
    order = payload['order']
    order_day = date.fromisoformat(order['date'])
    if not order.get('number') or order.get('type') not in ('directive', 'decree'):
        raise ValueError('Номер и дата подписанного основания не подтверждены')
    kind = 'приказ' if order['type'] == 'decree' else 'распоряжение'
    with ZipFile(BytesIO(source)) as archive:
        raw = archive.read('word/document.xml')
        for prefix, uri in re.findall(rb'xmlns:([A-Za-z0-9_]+)="([^"]+)"', raw):
            try:
                ET.register_namespace(prefix.decode(), uri.decode())
            except ValueError:
                pass
        root = ET.fromstring(raw)
        paragraphs = root.findall('.//w:p', NS)
        replacements = {
            'Прошу учесть проведение мероприятия': (
                f'Прошу Вас учесть в индивидуальном плане и отчёте {curator_genitive(payload)} '
                f'за {year}–{year + 1} учебный год по пункту 6.2.6 '
                f'«Инициативные воспитательные/профориентационные мероприятия» участие {len(participants)} '
                f'{"студента" if len(participants) % 10 == 1 and len(participants) % 100 != 11 else "студентов"} группы {payload["group_title"]} в мероприятии «{payload["event_title"]}» '
                'в рамках кураторской работы.'),
            'Дата проведения:': (f'Мероприятие состоялось {date_caption} по адресу: {curator_report_venue(payload["location"])}. '
                f'Основание — {kind} директора ИРИП от {order_day:%d.%m.%Y} № {order["number"]}.'),
            'Список участников мероприятия приведён': 'Список участников приведён в приложении.' + (' Краткая характеристика проведённого мероприятия приведена в новости на сайте РТУ МИРЭА — ' + payload['news_url'] if payload.get('news_url') else ''),
            'Список студентов группы': f'Список студентов группы {payload["group_title"]}, принявших участие в мероприятии «{payload["event_title"]}»',
        }
        obsolete = ('Преподаватель (куратор):', 'Наименование мероприятия:', 'Курируемая группа:', 'Основание проведения:')
        body = root.find('w:body', NS)
        for paragraph in list(body):
            if paragraph.tag == f'{{{W}}}p' and text(paragraph).strip().startswith(obsolete):
                body.remove(paragraph)

        changed = set()
        for paragraph in paragraphs:
            content = text(paragraph).strip()
            if content == 'Образцова А.А,':
                # Authorized correction of the source's printed signature.
                # The drawing and table geometry remain exactly as supplied.
                set_text(paragraph, 'А. А. Образцов')
            for anchor, value in replacements.items():
                if content.startswith(anchor):
                    set_text(paragraph, value)
                    changed.add(anchor)
                    break
        if len(changed) != len(replacements):
            raise ValueError('В форме подтверждения не найдены все переменные поля')
        # The last standalone source date immediately before the participant table.
        appendix = next(p for p in paragraphs if text(p).startswith(replacements['Список студентов группы']))
        position = paragraphs.index(appendix)
        set_text(paragraphs[position + 1], date_caption if historical_dates else long_date(day))
        tables = root.findall('.//w:tbl', NS)
        table = next((t for t in tables if len(t.findall('w:tr', NS)) > 2 and 'ФИО' in text(t)), None)
        if table is None:
            raise ValueError('В форме подтверждения не найдена таблица участников')
        rows = table.findall('w:tr', NS)
        pattern = deepcopy(rows[1])
        for row in rows[1:]:
            table.remove(row)
        header_props = rows[0].find('w:trPr', NS)
        if header_props is None:
            header_props = ET.SubElement(rows[0], f'{{{W}}}trPr')
        ET.SubElement(header_props, f'{{{W}}}tblHeader')
        for index, participant in enumerate(participants, 1):
            row = deepcopy(pattern)
            for height in row.findall('w:trPr/w:trHeight', NS):
                row.find('w:trPr', NS).remove(height)
            for cell, value in zip(row.findall('w:tc', NS), [f'{index}.', participant['full_name'], payload['group_title']]):
                paras = cell.findall('w:p', NS)
                set_cell_text(paras[0], value)
                for extra in paras[1:]:
                    cell.remove(extra)
            table.append(row)
        compact_participant_table(table)
        conclusion = next(p for p in paragraphs if text(p).startswith('Список участников приведён'))
        keep_signature_with_context(root, conclusion)
        upright_tnr14(root)
        output_xml = ET.tostring(root, encoding='utf-8', xml_declaration=True)
        # Keep original namespace declarations, including mc:Ignorable prefixes.
        opening = re.search(rb'<w:document\b[^>]*>', raw)
        if opening:
            # ElementTree moves nested DrawingML namespace declarations to the
            # root. Retain those too when restoring the original root aliases.
            declaration = opening.group(0)
            for prefix, uri in re.findall(rb'xmlns:([A-Za-z0-9_]+)="([^"]+)"', raw):
                if b'xmlns:' + prefix + b'=' not in declaration:
                    declaration = declaration[:-1] + b' xmlns:' + prefix + b'="' + uri + b'">'
            output_xml = re.sub(rb'<w:document\b[^>]*>', lambda _: declaration, output_xml, count=1)
        result = BytesIO()
        with ZipFile(result, 'w') as output:
            for info in archive.infolist():
                if info.filename == 'word/document.xml':
                    content = output_xml
                else:
                    content = archive.read(info.filename)
                output.writestr(info, content)
        return result.getvalue()
