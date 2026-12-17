"""Распознавание документов мероприятия нейросетью.

Два вопроса, которые задаются документам:

* у распоряжения и приказа — регистрационный номер и дата в шапке;
* у служебной записки — таблица участников (ФИО и учебная группа).

Сканы — это картинки, поэтому PDF рендерится в PNG постранично (PyMuPDF), а
если у PDF есть текстовый слой (приказ, выгруженный из СЭД), он идёт в вопрос
вместе с картинками: модели проще прочитать текст, чем буквы на скане.

Результат — подсказка, а не факт. Человек видит его в окне, правит и только
после этого реквизиты попадают в карточку.
"""

from __future__ import annotations

import asyncio
import logging
import time
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from src.services.ai_client import AiClient, AiRecognitionError, image_part

logger = logging.getLogger(__name__)

# Какие файлы можно показать нейросети. Word (проект распоряжения) не
# распознаётся: номера и даты у него ещё нет.
RECOGNIZABLE_EXTENSIONS: frozenset[str] = frozenset({"pdf", "png", "jpg", "jpeg"})

# Доля высоты первой страницы, где ищутся номер и дата. На бланке ИПТИП с
# гербом строка «дата — Москва — №» стоит на ~40% высоты (дата и номер
# вписаны от руки); запас — на штамп регистрации, поставленный ниже.
REQUISITES_CROP = 0.55

# Сколько текста из текстового слоя отправлять. Длиннее — только токены.
TEXT_LAYER_LIMIT = 60000

# Сколько символов на страницу считать «настоящим» текстовым слоем. У скана
# его нет вовсе, у записки, сохранённой из Word в PDF, — сотни символов на
# страницу. Такую записку незачем показывать картинками: текст точнее и в
# разы быстрее (на записке из 5 страниц — 66 с картинками против секунд
# текстом).
TEXT_ONLY_MIN_CHARS_PER_PAGE = 150


class RecognitionInputError(AiRecognitionError):
    """Файл не удалось превратить в картинки: битый PDF, не тот формат."""


@dataclass(slots=True)
class PreparedDocument:
    images: list[bytes]
    text: str
    pages: int = 1

    @property
    def text_is_reliable(self) -> bool:
        return len(self.text) >= TEXT_ONLY_MIN_CHARS_PER_PAGE * max(1, self.pages)


def extension_of(filename: str) -> str:
    _, dot, extension = (filename or "").rpartition(".")
    return extension.lower() if dot else ""


def is_recognizable(filename: str, content_type: str = "") -> bool:
    if extension_of(filename) in RECOGNIZABLE_EXTENSIONS:
        return True
    return (content_type or "").lower() in {"application/pdf", "image/png", "image/jpeg"}


def _filetype(filename: str, content_type: str) -> str:
    extension = extension_of(filename)
    if extension in RECOGNIZABLE_EXTENSIONS:
        return extension
    return {
        "application/pdf": "pdf",
        "image/png": "png",
        "image/jpeg": "jpg",
    }.get((content_type or "").lower(), "pdf")


def prepare_document(
    content: bytes,
    filename: str,
    content_type: str,
    *,
    max_pages: int,
    dpi: int,
    crop_top: float | None = None,
) -> PreparedDocument:
    """PDF или картинку — в PNG страниц и текстовый слой.

    `crop_top` — оставить только верхнюю долю первой страницы (для реквизитов);
    тогда и рендерится одна страница.
    """
    import pymupdf  # тяжёлый импорт, нужен только здесь

    try:
        document = pymupdf.open(stream=content, filetype=_filetype(filename, content_type))
    except Exception as exc:  # PyMuPDF бросает свои типы на каждый вид порчи
        raise RecognitionInputError(f"Не удалось открыть файл: {exc}") from exc

    images: list[bytes] = []
    texts: list[str] = []
    try:
        if not crop_top and document.page_count > max(1, max_pages):
            raise RecognitionInputError(
                f"В PDF {document.page_count} страниц, лимит распознавания — {max(1, max_pages)}. "
                "Разделите скан на несколько PDF и загрузите каждый отдельно либо заполните список вручную."
            )
        pages = 1 if crop_top else max(1, max_pages)
        for index in range(min(pages, document.page_count)):
            page = document[index]
            clip = None
            if crop_top:
                rect = page.rect
                clip = pymupdf.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + rect.height * crop_top)
            pixmap = page.get_pixmap(dpi=dpi, clip=clip)
            images.append(pixmap.tobytes("png"))
            if document.is_pdf:
                texts.append(page.get_text("text", clip=clip) or "")
    finally:
        document.close()

    if not images:
        raise RecognitionInputError("В файле нет страниц")
    text = "\n".join(t.strip() for t in texts if t.strip())
    if len(text) > TEXT_LAYER_LIMIT:
        raise RecognitionInputError("Слишком большой текст документа. Разделите его на несколько PDF для полного распознавания.")
    return PreparedDocument(images=images, text=text, pages=len(images))


# --------------------------------------------------------------------------
# Нормализация ответа
# --------------------------------------------------------------------------

_MONTHS: dict[str, int] = {
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6,
    "июл": 7, "август": 8, "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12,
}

_NUMERIC_DATE_RE = re.compile(r"(\d{1,2})[.\-/ ](\d{1,2})[.\-/ ](\d{2,4})")
_ISO_DATE_RE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
# «12» октября 2026 г. — день в бланках часто в кавычках-ёлочках.
_WORD_DATE_RE = re.compile(r"(\d{1,2})[»\"'\s]+([а-яё]+)\s+(\d{4})", re.IGNORECASE)
_NUMBER_PREFIX_RE = re.compile(r"^\s*(?:№|N[oº°]?\.?|No\.?)\s*", re.IGNORECASE)


def _safe_date(year: int, month: int, day: int) -> date | None:
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError:
        return None


def normalize_date(value: Any) -> date | None:
    """«12.10.2026», «2026-10-12», «12 октября 2026 г.» -> date."""
    text = str(value or "").strip().lower()
    if not text:
        return None
    match = _ISO_DATE_RE.search(text)
    if match:
        return _safe_date(int(match[1]), int(match[2]), int(match[3]))
    match = _NUMERIC_DATE_RE.search(text)
    if match:
        return _safe_date(int(match[3]), int(match[2]), int(match[1]))
    match = _WORD_DATE_RE.search(text)
    if match:
        word = match[2]
        # «мая» и «марта» начинаются одинаково: длинные корни проверяются раньше.
        for stem, month in sorted(_MONTHS.items(), key=lambda item: -len(item[0])):
            if word.startswith(stem):
                return _safe_date(int(match[3]), month, int(match[1]))
    return None


def normalize_number(value: Any) -> str:
    """Убирает «№» и пробелы по краям; сам номер («123-р», «01-12/45») не трогает."""
    text = " ".join(str(value or "").split())
    text = _NUMBER_PREFIX_RE.sub("", text).strip(" .,;")
    return text[:64]


def _clean_text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


# --------------------------------------------------------------------------
# Вопросы
# --------------------------------------------------------------------------

REQUISITES_SYSTEM = (
    "Ты читаешь сканы официальных документов российского университета и "
    "отвечаешь строго JSON без пояснений и без markdown."
)

REQUISITES_PROMPT = """Перед тобой первая страница распорядительного документа (распоряжения или приказа) РТУ МИРЭА.
Найди регистрационный номер документа и дату его регистрации. Обычно они в шапке бланка:
строка вида «от 12.10.2026 № 1234-р», поля «Дата» и «№», вписанные от руки значения или штамп регистрации.
Не путай их с датами мероприятия, номерами аудиторий, телефонами и номерами пунктов.

Также прочитай заголовок документа (обычно начинается с «Об участии»); не заменяй его названием мероприятия из основного текста.
Прочитай также точное название мероприятия из текста и дату участия студентов (не дату регистрации).
Не добавляй сведений, которых нет в документе.
Ответь JSON:
{"event_title": "название мероприятия из текста", "event_on": "ДД.ММ.ГГГГ", "number": "номер без знака №", "date": "ДД.ММ.ГГГГ", "title": "заголовок документа без внешних кавычек", "document_type": "распоряжение|приказ|", "confidence": "high|low"}
Если что-то не найдено — пустая строка в этом поле."""

PARTICIPANTS_SYSTEM = REQUISITES_SYSTEM

PARTICIPANTS_PROMPT = """Перед тобой служебная записка РТУ МИРЭА о проведённом мероприятии.
Прочитай также название мероприятия, кафедру автора/подписанта каждой записки и реквизиты
распоряжения/приказа, во исполнение которого прошло мероприятие. Если PDF содержит
несколько служебных записок, перечисли кафедры всех их авторов. Не перечисляй кафедры,
которые лишь упомянуты в списке организаторов, если их отдельной записки здесь нет.
Кафедры записывай дословно из шапки или подписи (полное название либо сокращение).
Реквизиты — именно распорядительного документа, не номер/дата самой служебной записки.
При нескольких записках все должны относиться к одному мероприятию, дате и распоряжению;
если они расходятся, установи conflicting_documents=true. Не восстанавливай отсутствующие данные догадками.
В ней есть таблица (список) участников — обычно колонки «№ п/п», «ФИО», «Учебная группа».
Выпиши всех участников из этой таблицы по порядку, со всех страниц.
Ещё найди дату проведения мероприятия из текста записки («3 сентября 2026 года
студенты … приняли участие») — это не дата подписи и не дата регистрации записки.

Правила:
- ФИО полностью и дословно, как напечатано в таблице; не исправляй написание имени или фамилии по догадке и не подменяй человека похожим ФИО.
- Группу — как в документе: заглавные буквы, дефисы, например «ИКБО-01-23». Не переводи и не транслитерируй обозначения учебных групп, сохраняй исходный алфавит каждого символа.
- В participants не включай подписантов, руководителей, ответственных, исполнителей и сопровождающих — только студентов.
- Сопровождающих из нижних строк приложения или явно указанного сопровождения выпиши отдельно в companions: полное ФИО, должность и кафедра автора этой записки. Не включай туда заведующего только за подпись или контроль; сопровождающий должен быть явно обозначен как сопровождающий. Кафедра — дословное название/сокращение.
- Если списков несколько (например, отдельно сопровождающие преподаватели), бери только студентов-участников.
- Таблица может продолжаться на следующих страницах: собери строки со всех.
- Для каждой строки участника укажи memo_department — кафедру АВТОРА именно этой служебной записки (из её шапки/подписи), не кафедру обучения студента. Если один студент указан в приложениях двух отдельных записок, сохрани ОБЕ строки с их разными memo_department; не объединяй их. Если автора невозможно прочитать, оставь memo_department пустым.
- Если группа не указана — пустая строка.

Ответь JSON:
{"event_title": "название мероприятия из текста/заголовка", "departments": ["кафедра автора записки"], "order_number": "номер без №", "order_date": "ДД.ММ.ГГГГ", "order_type": "распоряжение|приказ|", "companions": [{"full_name": "ФИО сопровождающего дословно", "position": "должность дословно", "department": "кафедра сопровождающего"}], "conflicting_documents": false, "memo_sections": [{"department": "кафедра автора отдельной записки", "event_title": "название мероприятия", "held_on": "ДД.ММ.ГГГГ", "order_number": "номер", "order_date": "ДД.ММ.ГГГГ", "order_type": "распоряжение|приказ|"}], "held_on": "ДД.ММ.ГГГГ", "participants": [{"n": 1, "full_name": "Иванов Иван Иванович", "group": "ИКБО-01-23", "memo_department": "кафедра автора этой СЗ"}]}
Если таблицы нет — пустой список participants. Если дата проведения не указана или
это период из нескольких дней без одной даты — "held_on": ""."""


def _question(prompt: str, text_layer: str, *, with_images: bool = True) -> str:
    if not text_layer:
        return prompt
    if not with_images:
        return f"{prompt}\n\nТекст документа:\n{text_layer}"
    return (
        f"{prompt}\n\nТекстовый слой PDF (может быть неполным или с ошибками, "
        f"сверяйся с изображением):\n{text_layer}"
    )


def native_requisites_header_complete(text):
    """Only unequivocal printed header enables text-only AI; scans stay visual."""
    value=str(text or '')
    heading=re.search(r'(?im)^\s*(?:РАСПОРЯЖЕНИЕ|ПРИКАЗ)\s*$',value)
    if heading is None:return False
    # Limit to the printed header directly after the document-kind heading.
    header=value[heading.end():heading.end()+240]
    numbered=re.findall(r'№\s*([0-9][0-9A-Za-zА-Яа-я/\-–]*)',header)
    days=re.findall(r'(?<!\d)\d{1,2}\.\d{1,2}\.\d{4}(?!\d)',header)
    return len(numbered)==1 and len(days)==1 and normalize_date(days[0])is not None


async def recognize_requisites(
    ai: AiClient,
    content: bytes,
    *,
    filename: str,
    content_type: str,
    dpi: int,
) -> dict[str, Any]:
    """Номер и дата распорядительного документа.

    Возвращает `{"number": str, "date": "YYYY-MM-DD" | None, "date_text": str,
    "document_type": str}`.
    """
    started=time.monotonic()
    prepared = await asyncio.to_thread(
        prepare_document,
        content,
        filename,
        content_type,
        max_pages=1,
        # Шапка мелкая, а кадр маленький — можно позволить себе больше точек.
        dpi=int(dpi * 1.5),
        # Include body point 1 (event date/title) in the same single AI call.
        # A truthy 1.0 keeps the explicit first-page mode for multipage orders.
        crop_top=1.0,
    )
    prepared_ms=round((time.monotonic()-started)*1000)
    text_only=prepared.text_is_reliable and native_requisites_header_complete(prepared.text)
    options={'enable_thinking':False}if str(getattr(ai,'model','')).casefold().split('/')[-1]=='qwen3.8-flash'else{}
    model_started=time.monotonic()
    # A local request client shares transport only; global SZ response limits
    # remain unchanged. Requisites are seven short fields, not a large roster.
    request_ai=(AiClient(ai.base_url,ai.token,client=ai.client,model=ai.model,
        max_output_tokens=min(ai.max_output_tokens,1536))if isinstance(ai,AiClient)else ai)
    answer = await request_ai.ask_json(
        system=REQUISITES_SYSTEM,
        text=_question(REQUISITES_PROMPT, prepared.text,with_images=not text_only),
        images=[]if text_only else[image_part(png) for png in prepared.images],
        **options,
    )
    model_ms=round((time.monotonic()-model_started)*1000)
    if not isinstance(answer, dict):
        raise AiRecognitionError("Нейросеть ответила не в том формате")
    found_date = normalize_date(answer.get("date"))
    return {
        "_timings_ms":{"prepare":prepared_ms,"model":model_ms,"calls":1,"text_only":text_only},
        "number": normalize_number(answer.get("number")),
        "date": found_date.isoformat() if found_date else None,
        "date_text": _clean_text(answer.get("date"), 64),
        "document_type": _clean_text(answer.get("document_type"), 32).lower(),
        "title": _clean_text(answer.get("title"), 4096),
        "event_title": _clean_text(answer.get("event_title"), 4096),
        "event_on": (normalize_date(answer.get("event_on")).isoformat() if normalize_date(answer.get("event_on")) else None),
    }


# Потолок строк из одной записки. Больше — почти наверняка модель
# зациклилась, а не мероприятие на полтысячи человек.
PARTICIPANTS_LIMIT = 500


async def recognize_participants(
    ai: AiClient,
    content: bytes,
    *,
    filename: str,
    content_type: str,
    dpi: int,
    max_pages: int,
) -> list[dict[str, Any]]:
    """Строки таблицы участников: `[{row_number, full_name, group_title}]`."""
    memo = await recognize_memo(
        ai,
        content,
        filename=filename,
        content_type=content_type,
        dpi=dpi,
        max_pages=max_pages,
    )
    return memo["participants"]


async def recognize_memo(
    ai: AiClient,
    content: bytes,
    *,
    filename: str,
    content_type: str,
    dpi: int,
    max_pages: int,
) -> dict[str, Any]:
    """Служебная записка: участники и дата проведения мероприятия.

    Возвращает `{"participants": [{row_number, full_name, group_title}],
    "held_on": "YYYY-MM-DD" | None}`. Дата нужна, когда мероприятие в IRIS
    ещё не отмечено проведённым: записка приходит по факту, и дата в ней есть.
    """
    prepared = await asyncio.to_thread(
        prepare_document,
        content,
        filename,
        content_type,
        max_pages=max_pages,
        dpi=dpi,
    )
    answer = await ai.ask_json(
        system=PARTICIPANTS_SYSTEM,
        # Текстового слоя хватает — картинки не нужны. Иначе это скан, и
        # читать приходится глазами модели.
        text=_question(
            PARTICIPANTS_PROMPT, prepared.text, with_images=not prepared.text_is_reliable
        ),
        images=(
            []
            if prepared.text_is_reliable
            else [image_part(png) for png in prepared.images]
        ),
    )
    rows = answer.get("participants") if isinstance(answer, dict) else answer
    if not isinstance(rows, list):
        raise AiRecognitionError("Нейросеть ответила не в том формате")

    if len(rows) > PARTICIPANTS_LIMIT:
        raise AiRecognitionError("Слишком много участников в одном скане. Разделите его на несколько PDF либо заполните список вручную.")
    validation_errors = []
    result: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            validation_errors.append("Нейросеть вернула повреждённую строку таблицы участников")
            continue
        raw_name = row.get("full_name") or row.get("fio")
        raw_group = row.get("group")
        full_name = _clean_text(raw_name, 512)
        if not full_name:
            if raw_group:
                validation_errors.append("В непустой строке участников отсутствует ФИО")
            continue
        if row.get("memo_department") and not isinstance(row["memo_department"], str):
            validation_errors.append("Неверный формат кафедры автора строки участников")
        if not isinstance(raw_name, str) or (raw_group and not isinstance(raw_group, str)):
            validation_errors.append("ФИО или группа участника имеют неверный формат")
        result.append(
            {
                # Номер строки — свой, по порядку: номера из записки бывают
                # пропущены или повторяются, а здесь он ключ строки в окне.
                "row_number": len(result) + 1,
                "full_name": full_name,
                "group_title": _clean_text(row.get("group"), 255).upper(),
                **({"memo_department": _clean_text(row.get("memo_department"), 512)} if _clean_text(row.get("memo_department"), 512) else {}),
            }
        )
    held_on = normalize_date(answer.get("held_on")) if isinstance(answer, dict) else None
    details = answer if isinstance(answer, dict) else {}
    departments = details.get("departments")
    if departments and not isinstance(departments, list):
        validation_errors.append("Неверный формат списка кафедр служебной записки")
    if isinstance(departments, list) and (len(departments) > 100 or any(not isinstance(item, str) for item in departments)):
        validation_errors.append("В списке кафедр есть повреждённая строка; требуется проверить все записки PDF")
    if "conflicting_documents" in details and not isinstance(details["conflicting_documents"], bool):
        validation_errors.append("Некорректный признак расхождения документов; требуется ручная проверка")
    order_date = normalize_date(details.get("order_date"))
    sections = details.get("memo_sections")
    if sections and not isinstance(sections, list):
        validation_errors.append("Неверный формат перечня отдельных служебных записок")
    if isinstance(sections, list) and (len(sections) > 100 or any(not isinstance(item, dict) for item in sections)):
        validation_errors.append("Повреждён или обрезан перечень отдельных служебных записок")
    sections = [{"department": _clean_text(section.get("department"), 512),
                 "event_title": _clean_text(section.get("event_title"), 4096),
                 "held_on": normalize_date(section.get("held_on")).isoformat() if normalize_date(section.get("held_on")) else None,
                 "order_number": normalize_number(section.get("order_number")),
                 "order_date": normalize_date(section.get("order_date")).isoformat() if normalize_date(section.get("order_date")) else None,
                 "order_type": _clean_text(section.get("order_type"), 32).lower()}
                for section in sections[:100] if isinstance(section, dict) and any(section.get(key) for key in ("department", "event_title", "held_on", "order_number", "order_date", "order_type"))] if isinstance(sections, list) else []
    companions = details.get("companions")
    if companions and not isinstance(companions, list):
        validation_errors.append("Неверный формат списка сопровождающих")
    if isinstance(companions, list) and (len(companions) > 100 or any(
            not isinstance(item, dict) or any(item.get(key) and not isinstance(item.get(key), str) for key in ("full_name", "position", "department"))
            or (not item.get("full_name") and (item.get("position") or item.get("department")))
            for item in companions)):
        validation_errors.append("В списке сопровождающих есть повреждённая непустая строка")
    companions = [{"full_name": _clean_text(person.get("full_name"), 512),
                   "position": _clean_text(person.get("position"), 512),
                   "department": _clean_text(person.get("department"), 512)}
                  for person in companions[:100] if isinstance(person, dict) and person.get("full_name")] if isinstance(companions, list) else []
    return {"validation_errors": list(dict.fromkeys(validation_errors)), "companions": companions, "memo_sections": sections, "participants": result, "held_on": held_on.isoformat() if held_on else None,
            "event_title": _clean_text(details.get("event_title"), 4096),
            "departments": [_clean_text(value, 512) for value in departments[:100]
                            if isinstance(value, str) and value.strip()] if isinstance(departments, list) else [],
            "order_number": normalize_number(details.get("order_number")),
            "order_date": order_date.isoformat() if order_date else None,
            "order_type": _clean_text(details.get("order_type"), 32).lower(),
            "conflicting_documents": details.get("conflicting_documents") is True}
