"""Папка мероприятия: в NextCloud, а пока облако выключено -- префикс ключа в S3.

Одна папка на мероприятие, как и договаривались. Имя складывается из
идентификатора и транслитерированного названия: переименование мероприятия не
ломает путь, а человек, открывший облако, всё равно понимает, что внутри.
"""

from __future__ import annotations

import logging
import re
from datetime import date
import hashlib
from sqlalchemy import select, text

from src.db.models import DOC_MEMO, DOC_ORDER, DOC_ORDER_DRAFT, Event
from src.services.files_client import FilesServiceError
from src.services.users_client import UsersServiceError

logger = logging.getLogger(__name__)

_TRANSLIT: dict[str, str] = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "",
    "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}

_SLUG_RE = re.compile(r"[^a-z0-9]+")

# Длинное название кафедры плюс длинное название мероприятия легко упираются в
# лимит пути WebDAV. Режем каждую часть, а не путь целиком: усечённый хвост
# оставил бы папки без различимых имён.
SLUG_LIMIT = 60


def slugify(value: str) -> str:
    lowered = (value or "").strip().lower()
    transliterated = "".join(_TRANSLIT.get(char, char) for char in lowered)
    slug = _SLUG_RE.sub("-", transliterated).strip("-")
    return slug[:SLUG_LIMIT].strip("-")


def folder_for(event: Event) -> str:
    """Relative to ИРИП; persisted paths remain stable when a plan is edited."""
    department = safe_component(event.subdivision_short_name or event.subdivision_name or 'Без кафедры', 64)
    planned = event.planned_to or event.planned_from
    if planned is None and event.period_text:
        from src.services.academic_year import parse_period
        start, end = parse_period(event.period_text)
        planned = end or start
    planned = planned or event.held_on
    # Unscheduled events are explicit; never pretend they were planned this month.
    prefix = planned.strftime('%y%m') if planned else 'Без срока'
    title = safe_component(event.title, 220 - len(prefix.encode()) - 1) or 'Мероприятие'
    return f'{department}/{prefix} {title}'


def safe_component(value: str, max_bytes: int = 220) -> str:
    value = ''.join(c if c.isalnum() or c in ' -' else ' ' for c in (value or ''))
    value = ' '.join(value.split()).strip(' .-')
    return value.encode('utf-8')[:max_bytes].decode('utf-8', errors='ignore').rstrip(' .-')


async def resolve_department(event: Event, users_client) -> None:
    if users_client is None:
        return
    try:
        items = await users_client.list_subdivisions()
    except UsersServiceError:
        logger.warning('Department directory unavailable for event %s',event.id)
        return
    for item in items:
        if item['id'] == event.subdivision_id:
            event.subdivision_name = item['name']
            event.subdivision_short_name = item.get('short_name') or item['name']
            return


async def allocate_folder(session,event:Event) -> str:
    if event.cloud_folder_path:
        return event.cloud_folder_path
    wanted=folder_for(event)
    if session.bind.dialect.name=='postgresql':
        lock=int.from_bytes(hashlib.blake2b(wanted.encode(),digest_size=8).digest(),'big',signed=True)
        await session.execute(text('SELECT pg_advisory_xact_lock(:key)'),{'key':lock})
    conflict=await session.scalar(select(Event.id).where(Event.cloud_folder_path==wanted,Event.id!=event.id).limit(1))
    event.cloud_folder_path=wanted if conflict is None else f'{wanted} ({event.id})'
    return event.cloud_folder_path


# Символы, которые не переживут скачивания на Windows или ломают путь.
_FILENAME_FORBIDDEN = re.compile(r'[\x00-\x1f\x7f<>:"/\|?*]+')

# Потолок имени файла в общей папке. Ссылка на файл хранится в строке на 1024
# символа, а кириллица в URL раздувается вшестеро.
OFFICIAL_NAME_LIMIT = 80


def official_document_target(
    event: Event, kind: str, original_filename: str, settings
) -> tuple[str, str] | None:
    """Папка и имя файла для служебной записки или распоряжения.

    Документы всех мероприятий лежат в одной папке, поэтому имя начинается с
    номера мероприятия и продолжается названием: человек, открывший облако,
    находит свою записку глазами, а одинаковые «scan001.pdf» не сталкиваются.
    None — документ этого вида идёт в папку мероприятия, как раньше.
    """
    if settings.cloud_folders_enabled or not settings.cloud_documents_enabled:
        return None
    folder = {
        DOC_MEMO: settings.cloud_memo_folder,
        DOC_ORDER: settings.cloud_order_folder,
        # Проект лежит рядом с подписанным: представитель института берёт его
        # там же, куда потом ляжет скан.
        DOC_ORDER_DRAFT: settings.cloud_order_folder,
    }.get(kind, "").strip().strip("/")
    if not folder:
        return None

    _, dot, extension = (original_filename or "").rpartition(".")
    extension = _FILENAME_FORBIDDEN.sub("", extension)[:10] if dot else ""
    title = " ".join(_FILENAME_FORBIDDEN.sub(" ", event.title or "").split())
    name = f"{event.id:04d} {title}".strip()[:OFFICIAL_NAME_LIMIT].rstrip(" .")
    if kind == DOC_ORDER_DRAFT:
        # Иначе проект и скан с одинаковым расширением затёрли бы друг друга.
        name = f"{name} (проект)"
    return folder, f"{name}.{extension}" if extension else name


async def ensure_event_folder(event: Event, client, *, enabled: bool = True) -> bool:
    """Создаёт папку мероприятия, если её ещё нет.

    Возвращает True, если папка на месте. Недоступное облако здесь не ошибка,
    ломающая «провести»: дата проведения — факт, и он должен сохраниться даже
    когда cloud.mirea.ru не отвечает. Папка досоздастся при первой загрузке
    документа, а до тех пор ссылки на неё в карточке просто не будет.
    """
    if client is None or not enabled:
        return False

    folder = event.cloud_folder_path or folder_for(event)
    try:
        result = await client.ensure_folder(folder)
    except FilesServiceError as exc:
        logger.warning("cloud folder for event=%s is not ready: %s", event.id, exc)
        return False

    link = str(result.get("external_url", "") or "")
    if not link:
        return False
    event.cloud_folder_path = folder
    event.cloud_folder_url = link
    return True
