"""PDF conversion and create-only delivery into a verified group public share.

No owner passwords, unrestricted cloud paths, event registry mutations or AI.
The caller supplies a group-scoped share; every write stays under its 6.2.6.
"""
from __future__ import annotations
import asyncio
from io import BytesIO
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import quote, urlsplit, unquote
from zipfile import ZipFile, BadZipFile
import xml.etree.ElementTree as ET
import httpx

FOLDER = '6.2.6 Инициативные воспитательные и профориентационные мероприятия'
_conversion_lock = asyncio.Lock()


class ReportStorageError(RuntimeError):
    pass


def share_token(url):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.netloc != 'cloud.mirea.ru' or parsed.query or parsed.fragment:
        raise ValueError('Требуется прямая ссылка на папку группы cloud.mirea.ru')
    match = re.fullmatch(r'/(?:index\.php/)?s/([A-Za-z0-9]{5,128})/?', parsed.path)
    if not match:
        raise ValueError('Некорректная ссылка на папку группы')
    return match.group(1)


def validate_docx(content):
    try:
        with ZipFile(BytesIO(content)) as z:
            if len(z.infolist()) > 200 or sum(x.file_size for x in z.infolist()) > 15_000_000:
                raise ValueError('Форма подтверждения слишком велика')
            if 'word/document.xml' not in z.namelist() or any('vbaProject' in name for name in z.namelist()):
                raise ValueError('Допускается только форма DOCX без макросов')
            # External document relationships could make LibreOffice fetch a URL.
            for name in z.namelist():
                if name.endswith('.rels'):
                    root = ET.fromstring(z.read(name))
                    for node in root:
                        if node.get('TargetMode') == 'External' and not node.get('Type', '').endswith('/hyperlink'):
                            raise ValueError('Внешние объекты в форме запрещены')
    except (BadZipFile, ET.ParseError, KeyError) as exc:
        raise ValueError('Некорректная форма DOCX') from exc


def native_links(content):
    """Read only declared hyperlinks; never fetch any linked resource."""
    namespaces = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    relationship_namespace = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    result = {}
    with ZipFile(BytesIO(content)) as archive:
        relationships = ET.fromstring(archive.read('word/_rels/document.xml.rels'))
        targets = {row.get('Id'): row.get('Target') for row in relationships
            if row.get('Type', '').endswith('/hyperlink') and row.get('TargetMode') == 'External'}
        document = ET.fromstring(archive.read('word/document.xml'))
        for node in document.findall('.//w:hyperlink', namespaces):
            label = ' '.join(''.join(t.text or '' for t in node.findall('.//w:t', namespaces)).split())
            target = targets.get(node.get('{' + relationship_namespace + '}id'))
            if not label or not target:
                raise ValueError('В форме есть ссылка без читаемой подписи или адреса')
            parsed = urlsplit(target)
            if parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError('Некорректный адрес ссылки подтверждения')
            if label in result and result[label]['url'] != target:
                raise ValueError('Одинаковые подписи ссылок ведут на разные адреса; требуется проверка формы')
            item = result.setdefault(label, {'url': target, 'count': 0})
            item['count'] += 1
    return result


def ensure_pdf_links(data, links):
    """Repair LO builds that omit annotations, without altering printed content.

    Exact native Word labels must occur the declared number of times. Ambiguous
    placement stops the document, rather than adding an annotation to wrong text.
    """
    if not links:
        return data
    import pymupdf
    document = pymupdf.open(stream=data, filetype='pdf')
    try:
        for label, target in links.items():
            matches = []
            count = 0
            pattern = re.compile(r'(?<!\w)' + re.escape(label) + r'(?!\w)')
            for page in document:
                normalized = ' '.join(page.get_text('text').split())
                count += len(pattern.findall(normalized))
                matches.extend((page.number, rect) for rect in page.search_for(label))
            # A two-word label may wrap into two line rectangles. A label also
            # appearing in ordinary prose is ambiguous and must be reviewed.
            if count != target['count'] or not target['count'] <= len(matches) <= target['count'] * len(label.split()):
                raise ValueError('Подпись ссылки не найдена однозначно в PDF; требуется проверка формы')
            for page_number, rect in matches:
                page = document[page_number]
                present = False
                for link in page.get_links():
                    overlap = pymupdf.Rect(link['from']) & rect
                    if overlap.get_area() >= rect.get_area() * .8:
                        if link.get('uri') != target['url']:
                            raise ValueError('В PDF конфликтующие адреса одной ссылки')
                        present = True
                if not present:
                    page.insert_link({'kind': pymupdf.LINK_URI, 'from': rect, 'uri': target['url']})
        return document.tobytes(garbage=0, deflate=False)
    finally:
        document.close()


def convert_pdf(content, fingerprint):
    from pypdf import PdfReader, PdfWriter
    with tempfile.TemporaryDirectory(prefix='curator-report-') as directory:
        root = Path(directory)
        (root / 'report.docx').write_bytes(content)
        result = subprocess.run(['libreoffice', '-env:UserInstallation=' + (root / 'profile').as_uri(),
            '--headless', '--convert-to', 'pdf:writer_pdf_Export:{"UseLosslessCompression":{"type":"boolean","value":"true"},"ReduceImageResolution":{"type":"boolean","value":"false"}}',
            '--outdir', str(root), str(root / 'report.docx')],
            capture_output=True, timeout=60, check=False)
        pdf = root / 'report.pdf'
        if result.returncode or not pdf.exists():
            raise ReportStorageError('Не удалось преобразовать подтверждение в PDF')
        linked_pdf = ensure_pdf_links(pdf.read_bytes(), native_links(content))
        reader = PdfReader(BytesIO(linked_pdf))
        if not reader.pages or len(reader.pages) > 100:
            raise ReportStorageError('Некорректное число страниц подтверждения')
        writer = PdfWriter()
        writer.clone_document_from_reader(reader)
        writer.add_metadata({'/Subject': 'IRIP curator-report SHA256:' + fingerprint})
        output = BytesIO()
        writer.write(output)
        return output.getvalue()


def verify_existing_pdf(content, fingerprint):
    from pypdf import PdfReader
    try:
        reader = PdfReader(BytesIO(content))
        return reader.metadata.subject == 'IRIP curator-report SHA256:' + fingerprint
    except Exception:
        return False


def collection_names(props):
    """Nextcloud public DAV allprop often omits optional displayname.

    The fallback accepts only one encoded immediate child of this exact share
    root. Decoding never grants traversal or a nested/foreign DAV destination.
    """
    names = []
    prefix = '/public.php/webdav/'
    for node in props.findall('{DAV:}response'):
        if node.find('.//{DAV:}resourcetype/{DAV:}collection') is None:
            continue
        name = node.findtext('.//{DAV:}displayname') or ''
        raw_href = node.findtext('{DAV:}href') or ''
        if raw_href:
            href = urlsplit(raw_href)
            if href.query or href.fragment or href.scheme or href.netloc or not href.path.startswith(prefix):
                continue
            relative = href.path[len(prefix):].rstrip('/')
            if not relative or '/' in relative:
                continue
            try:
                name = unquote(relative, errors='strict')
            except UnicodeDecodeError:
                continue
            if name in ('.', '..') or '/' in name or '\\' in name or any(ord(c) < 32 for c in name):
                continue
        if name:
            names.append(name)
    return names


async def store_report(content, *, target_share_url, filename, fingerprint, client=None, converter=convert_pdf):
    token = share_token(target_share_url)
    if not re.fullmatch(r'[a-f0-9]{64}', fingerprint) or hashlib.sha256(content).hexdigest() != fingerprint:
        raise ValueError('Контрольная сумма формы не совпадает')
    if (not filename.endswith('.pdf') or len(filename.encode('utf-8')) > 250 or '/' in filename or '\\' in filename
            or any(ord(c) < 32 for c in filename) or fingerprint[:12] not in filename):
        raise ValueError('Некорректное имя PDF-подтверждения')
    validate_docx(content)
    own = client is None
    client = client or httpx.AsyncClient(timeout=90, auth=(token, ''), follow_redirects=False)
    auth = (token, '')
    root_url = 'https://cloud.mirea.ru/public.php/webdav/'
    try:
        response = await client.request('PROPFIND', root_url, auth=auth, headers={'Depth': '1'})
        if response.status_code != 207:
            raise ReportStorageError('Папка группы недоступна для подтверждений')
        try:
            props = ET.fromstring(response.content)
            names = collection_names(props)
            candidates = sorted({name for name in names if re.match(r'^6\.2\.6(?:\s|$)', name)})
        except ET.ParseError as exc:
            raise ReportStorageError('Облако вернуло некорректное содержимое папки') from exc
        if len(candidates) > 1:
            raise ReportStorageError('В папке группы несколько разделов 6.2.6; требуется проверка')
        folder = candidates[0] if candidates else FOLDER
        if '/' in folder or '\\' in folder or any(ord(c) < 32 for c in folder):
            raise ReportStorageError('Некорректная подпапка 6.2.6')
        folder_url = root_url + quote(folder, safe='')
        if not candidates:
            created = await client.request('MKCOL', folder_url, auth=auth)
            if created.status_code not in (201, 405):
                raise ReportStorageError('Нет прав создать раздел 6.2.6 в папке группы')
        path = folder + '/' + filename
        url = root_url + quote(path, safe='/')
        previous = await client.get(url, auth=auth)
        if previous.status_code == 200:
            if not verify_existing_pdf(previous.content, fingerprint):
                raise ReportStorageError('Одноимённый файл изменён вручную; подтверждение не перезаписано')
            return {'status': 'existing', 'url': target_share_url.rstrip('/') + '/download?path=' + quote('/' + folder, safe='') + '&files=' + quote(filename, safe=''), 'filename': filename}
        if previous.status_code != 404:
            raise ReportStorageError('Не удалось проверить существующее подтверждение')
        async with _conversion_lock:
            pdf = await asyncio.to_thread(converter, content, fingerprint)
        uploaded = await client.put(url, auth=auth, headers={'If-None-Match': '*', 'Content-Type': 'application/pdf'}, content=pdf)
        if uploaded.status_code not in (201, 204, 412):
            raise ReportStorageError('Облако временно не приняло PDF-подтверждение')
        checked = await client.get(url, auth=auth)
        if checked.status_code != 200 or not verify_existing_pdf(checked.content, fingerprint):
            raise ReportStorageError('Не удалось подтвердить сохранение PDF в папке группы')
        return {'status': 'created' if uploaded.status_code != 412 else 'existing',
            'url': target_share_url.rstrip('/') + '/download?path=' + quote('/' + folder, safe='') + '&files=' + quote(filename, safe=''), 'filename': filename}
    except httpx.HTTPError as exc:
        raise ReportStorageError('Облако временно недоступно; отправка будет повторена') from exc
    finally:
        if own:
            await client.aclose()
