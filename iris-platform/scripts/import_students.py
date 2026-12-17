"""Импорт обучающихся из книги со списком студентов.

Поддерживаются как книги «одна строка — один студент», так и выгрузка с
раздельными листами «Персоны»/«Обучающиеся»: кадровые контакты из первого листа
соединяются с учебными данными второго по ФИО и дате рождения. Несколько книг
можно передать повторяющимся параметром `--workbook`.

Полный контингент института (колонки «Состояние», «Курс», «Направление
подготовки (специальность)», «Выпускающее подр.») читается той же книгой:
строки с состоянием, отличным от «активный», пропускаются и попадают в отчёт,
а выпускающая кафедра помогает выбрать направление, когда код или префикс
шифра есть у нескольких направлений.

Скрипт заводит недостающих людей и доводит уже существующих:

* профиль — ФИО, дата рождения (`profiles.birth_date`), личный номер
  (`profiles.personal_number`), вид затрат (`profiles.funding_type`);
* роль «Студент» (код `student`) — выдаётся, если её нет;
* учебная группа — `profiles.study_group_id`; группы, которой нет в системе,
  заводится по направлению, найденному сначала по префиксу шифра, затем по коду
  направления, затем по названию;
* контакты — все телефоны и адреса почты из книги заменяют значения того же
  типа в БД (тип, которого в книге нет, не трогается);
* Telegram — `UserID в ТГ` записывается в профиль и `messenger_accounts`, имя
  пользователя сохраняется в снимке мессенджера и как ссылка-контакт.

Направления скрипт **не создаёт**: это структура кафедр, её ведёт
администратор. Строки с неизвестным направлением попадают в отчёт — заведите
направление и повторите прогон.

Студентов, которые есть в БД, но отсутствуют в книге, скрипт не трогает: они
перечислены на листе отчёта «Нет в книге» — отчислять или переводить их
решает человек.

Отчёт с расхождениями пишется .xlsx-файлом и в dry-run, и при `--apply`.

    python scripts/import_students.py --workbook "data/Студенты_ИПТИП_2026.xlsx"
    python scripts/import_students.py --workbook "../магистры_1курс.xlsx" \
      --workbook "../Студенты_ЭЭ_ЭН_2_3_курс_с_данными_ТГ.xlsx" --apply
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import time
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import partial
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter

STUDENT_ROLE = "student"
# Куратор-студент — сам студент старшего курса. Совпадение только по ФИО с таким
# профилем не блокируется: ему выдаётся роль «Студент» и назначается группа.
STUDENT_CURATOR_ROLE = "student_curator"
CONTACT_TYPE_EMAIL = "email"
CONTACT_TYPE_PHONE = "phone"
CONTACT_TYPE_TELEGRAM = "telegram"
TELEGRAM_CHANNEL = "telegram"

DEFAULT_REPORT = "students_import_report.xlsx"
# Сколько ждать чужую блокировку, прежде чем упасть с ошибкой, а не висеть.
LOCK_TIMEOUT = "30s"

EDUCATION_LEVEL_BACHELOR = "bachelor"
EDUCATION_LEVEL_MASTER = "master"
EDUCATION_LEVEL_SPECIALIST = "specialist"

# Коды вида затрат в БД — латиницей, как `education_level`; в книге они по-русски.
FUNDING_TYPE_BUDGET = "budget"
FUNDING_TYPE_CONTRACT = "contract"
FUNDING_TYPE_LABELS = {
    FUNDING_TYPE_BUDGET: "бюджет",
    FUNDING_TYPE_CONTRACT: "по договору",
}


# ---------------------------------------------------------------------------
# Нормализация
# ---------------------------------------------------------------------------
def _norm(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return " ".join(str(value).replace("\xa0", " ").split())


def _norm_header(value: object) -> str:
    return _norm(value).lower()


def normalize_name(value: str) -> str:
    """Ключ сравнения ФИО: регистр, «ё» и лишние знаки не должны разводить людей."""
    text = unicodedata.normalize("NFC", value or "")
    text = re.sub(r"[^\w\s-]", " ", text, flags=re.UNICODE)
    text = " ".join(text.split())
    return text.casefold().replace("ё", "е")


def normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 11 and digits[0] in "78":
        return "+7" + digits[1:]
    if len(digits) == 10:
        return "+7" + digits
    return _norm(raw)


def normalize_group(raw: str) -> str:
    return _norm(raw).upper().replace("Ё", "Е")


def normalize_personal_number(raw: object) -> str:
    """Личный номер — строка: ведущие нули значимы, а Excel отдаёт число.

    Целое приходит как `12345.0`; дробную часть отбрасываем, всё остальное
    оставляем как есть, только без пробелов.
    """
    if isinstance(raw, float) and raw.is_integer():
        return str(int(raw))
    return _norm(raw).replace(" ", "")


# Латинские буквы, неотличимые от кириллических. В личных номерах буква одна
# («24Т0562»), и в разных выгрузках она бывает то латинской, то кириллической.
_LATIN_LOOKALIKES = str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ")


def personal_number_key(value: str) -> str:
    """Ключ сравнения личного номера: регистр и алфавит буквы не различают людей."""
    return (value or "").upper().translate(_LATIN_LOOKALIKES).replace("Ё", "Е")


def normalize_subdivision(raw: object) -> str:
    """Ключ сравнения подразделения: «Кафедра ИП (Кафедра)» → «кафедра ип».

    В выгрузке к названию дописан тип подразделения в скобках, в БД его нет.
    """
    text = re.sub(r"\s*\([^)]*\)\s*$", "", _norm(raw))
    return normalize_name(text)


def normalize_email(raw: object) -> str:
    return _norm(raw).lower()


_TELEGRAM_USERNAME_RE = re.compile(r"[A-Za-z0-9_]{1,64}")


def parse_telegram_username(raw: object) -> tuple[str, str]:
    value = _norm(raw).lstrip("@").strip()
    if not value:
        return "", ""
    if not _TELEGRAM_USERNAME_RE.fullmatch(value):
        return "", f"Telegram username «{_norm(raw)}» содержит недопустимые символы"
    return value, ""


def telegram_contact(username: str) -> str:
    return f"https://t.me/{username}" if username else ""


def parse_telegram_user_id(raw: object) -> tuple[int | None, str]:
    """Разбирает BIGINT Telegram без округления строковых идентификаторов."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None, ""
    value = normalize_personal_number(raw)
    if not value.isdecimal():
        return None, f"Telegram UserID «{_norm(raw)}» не является целым числом"
    parsed = int(value)
    if not 0 < parsed <= 2**63 - 1:
        return None, f"Telegram UserID «{_norm(raw)}» вне диапазона BIGINT"
    return parsed, ""


_DATE_RE = re.compile(r"^(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4})$")


def parse_birth_date(raw: object) -> tuple[date | None, str]:
    """Разбирает дату рождения. Возвращает (дата, замечание)."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None, ""
    if isinstance(raw, datetime):
        return raw.date(), ""
    if isinstance(raw, date):
        return raw, ""
    text = _norm(raw)
    match = _DATE_RE.match(text)
    if match:
        day, month, year = (int(part) for part in match.groups())
    else:
        # Ячейка с настоящей датой могла прийти сюда уже как ISO (`_norm`).
        iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", text)
        if not iso:
            return None, f"дата рождения «{text}» не разобрана"
        year, month, day = (int(part) for part in iso.groups())
    try:
        return date(year, month, day), ""
    except ValueError:
        return None, f"дата рождения «{text}» не существует"


_FUNDING_CONTRACT_MARKERS = ("договор", "платн", "внебюджет", "коммерч", "контракт")


def parse_funding_type(raw: str) -> tuple[str, str]:
    """Разбирает вид затрат. Возвращает (код, замечание)."""
    text = _norm(raw).lower()
    if not text:
        return "", ""
    if "бюджет" in text and "внебюджет" not in text:
        return FUNDING_TYPE_BUDGET, ""
    if any(marker in text for marker in _FUNDING_CONTRACT_MARKERS):
        return FUNDING_TYPE_CONTRACT, ""
    return "", f"вид затрат «{_norm(raw)}» не распознан"


# Слаг новой учебной группы строится так же, как в users-service и
# `sync_curators.py`: шифр «ТХБО-01-24» → «thbo-01-24».
_CYRILLIC_MAP = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "д": "d",
    "е": "e",
    "ё": "e",
    "ж": "zh",
    "з": "z",
    "и": "i",
    "й": "y",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "h",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "sch",
    "ъ": "",
    "ы": "y",
    "ь": "",
    "э": "e",
    "ю": "yu",
    "я": "ya",
}


def slugify(value: str) -> str:
    ascii_value = "".join(_CYRILLIC_MAP.get(ch.lower(), ch) for ch in value or "")
    ascii_value = re.sub(r"[^a-z0-9]+", "-", ascii_value.lower())
    return ascii_value.strip("-") or "item"


def education_level_from_prefix(prefix: str) -> str:
    """Определяет уровень образования по третьей букве шифра: Б/М/С."""
    if len(prefix) >= 3:
        letter = prefix[2].upper()
        if letter == "Б":
            return EDUCATION_LEVEL_BACHELOR
        if letter == "М":
            return EDUCATION_LEVEL_MASTER
        if letter == "С":
            return EDUCATION_LEVEL_SPECIALIST
    return ""


_GROUP_YEAR_RE = re.compile(r"-(\d{2})$")


def course_from_title(title: str, today: date) -> int | None:
    """Выводит курс из года набора в шифре: «ИКБО-01-24» + сентябрь 2026 → 3.

    Курса в книге студентов нет, а `study_groups.course` нужен фильтрам портала.
    Учебный год считается начавшимся с сентября. Значение вне 1..8 — признак
    того, что шифр разобран неверно; тогда курс остаётся пустым.
    """
    match = _GROUP_YEAR_RE.search(title)
    if not match:
        return None
    year = 2000 + int(match.group(1))
    course = today.year - year + (1 if today.month >= 9 else 0)
    # В июле-августе уже приходят ведомости нового набора с текущим годом в
    # шифре. Для них «нулевой курс» не имеет смысла: это будущий первый курс.
    if course == 0 and year == today.year:
        course = 1
    return course if 1 <= course <= 8 else None


def _split_name(full_name: str) -> tuple[str, str, str]:
    parts = full_name.split()
    surname = parts[0] if parts else ""
    first = parts[1] if len(parts) > 1 else ""
    patronymic = " ".join(parts[2:])
    return surname, first, patronymic


# ---------------------------------------------------------------------------
# Разбор книги
# ---------------------------------------------------------------------------
@dataclass
class Layout:
    fio_col: int
    surname_col: int | None
    first_name_col: int | None
    patronymic_col: int | None
    birth_col: int | None
    number_col: int | None
    group_col: int | None
    course_col: int | None
    direction_code_col: int | None
    direction_col: int | None
    funding_col: int | None
    state_col: int | None
    subdivision_col: int | None
    phone_cols: tuple[int, ...]
    email_cols: tuple[int, ...]
    telegram_id_col: int | None
    telegram_username_col: int | None
    header_row: int


def _find_column(headers: dict[int, str], predicate) -> int | None:
    """Возвращает номер первой колонки, чей заголовок подошёл предикату."""
    for col in sorted(headers):
        if headers[col] and predicate(headers[col]):
            return col
    return None


def _find_columns(headers: dict[int, str], predicate) -> tuple[int, ...]:
    return tuple(
        col for col in sorted(headers) if headers[col] and predicate(headers[col])
    )


def detect_layout(ws) -> Layout | None:
    """Находит шапку и колонки листа. Возвращает None, если листа со студентами нет.

    Шапка ищется в первых десяти строках: перед ней в книгах учебного отдела
    обычно стоит название списка и пустые строки.
    """
    for header_row in range(1, min(ws.max_row, 10) + 1):
        headers = {
            col: _norm_header(ws.cell(row=header_row, column=col).value)
            for col in range(1, ws.max_column + 1)
        }
        fio_col = _find_column(headers, lambda h: "фио" in h)
        surname_col = _find_column(headers, lambda h: h == "фамилия")
        first_name_col = _find_column(headers, lambda h: h == "имя")
        patronymic_col = _find_column(headers, lambda h: h == "отчество")
        if fio_col is None:
            fio_col = surname_col
        if fio_col is None:
            continue

        find = partial(_find_column, headers)

        # «Направление подготовки с кодом» и «Направление подготовки» отличаются
        # только словом «код», поэтому колонку с кодом ищем первой и вторую берём
        # уже без неё — иначе обе укажут на один столбец.
        direction_code_col = find(lambda h: "направлен" in h and "код" in h)
        direction_col = find(
            lambda h: "направлен" in h and "код" not in h and "профил" not in h
        )
        if direction_col is None:
            direction_col = find(lambda h: "профил" in h)
        return Layout(
            fio_col=fio_col,
            surname_col=surname_col,
            first_name_col=first_name_col,
            patronymic_col=patronymic_col,
            birth_col=find(lambda h: "рожд" in h),
            number_col=find(
                lambda h: (
                    ("личный" in h and ("номер" in h or "№" in h))
                    or ("номер" in h and "билет" in h)
                )
            ),
            group_col=find(lambda h: "групп" in h),
            course_col=find(lambda h: h == "курс" or h.startswith("курс ")),
            direction_code_col=direction_code_col,
            direction_col=direction_col,
            funding_col=find(lambda h: "вид затрат" in h or "основа" in h),
            state_col=find(lambda h: h.startswith("состояние") or h == "статус"),
            subdivision_col=find(
                lambda h: "выпуска" in h or h.startswith("подразделен") or h == "кафедра"
            ),
            phone_cols=_find_columns(
                headers, lambda h: "телефон" in h or "мобильн" in h
            ),
            email_cols=_find_columns(headers, lambda h: "почта" in h or "mail" in h or "@" in h),
            telegram_id_col=find(
                lambda h: (
                    "userid" in h.replace(" ", "") and ("тг" in h or "telegram" in h)
                )
            ),
            telegram_username_col=find(
                lambda h: (
                    "username" in h.replace(" ", "") and ("тг" in h or "telegram" in h)
                )
            ),
            header_row=header_row,
        )
    return None


@dataclass
class SourceStudent:
    """Один студент, как он записан в книге."""

    workbook: str
    sheet: str
    row: int
    full_name: str
    surname: str = ""
    first_name: str = ""
    patronymic: str = ""
    birth_date: date | None = None
    personal_number: str = ""
    group: str = ""
    course: int | None = None
    direction_code: str = ""
    direction_name: str = ""
    funding_type: str = ""
    state: str = ""
    subdivision: str = ""
    phones: tuple[str, ...] = ()
    emails: tuple[str, ...] = ()
    telegram_user_id: int | None = None
    telegram_username: str = ""

    @property
    def location(self) -> str:
        """Возвращает адрес строки в книге для отчёта."""
        return f"{self.workbook} / {self.sheet}!{self.row}"

    @property
    def contacts(self) -> dict[str, tuple[str, ...]]:
        contacts = {
            CONTACT_TYPE_PHONE: self.phones,
            CONTACT_TYPE_EMAIL: self.emails,
        }
        tg = telegram_contact(self.telegram_username)
        if tg:
            contacts[CONTACT_TYPE_TELEGRAM] = (tg,)
        return contacts


@dataclass
class ParsedWorkbook:
    students: list[SourceStudent]
    warnings: list[str]


def _unique(values: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value for value in values if value))


ACTIVE_STATES = {"активный", "активен", "обучается"}


def is_active_state(state: str) -> bool:
    """Пустое состояние — книга без этой колонки, такие строки импортируются."""
    return not state or state.lower().replace("ё", "е") in ACTIVE_STATES


def _parse_course(raw: object) -> tuple[int | None, str]:
    value = normalize_personal_number(raw)
    if not value:
        return None, ""
    if not value.isdecimal() or not 1 <= int(value) <= 8:
        return None, f"курс «{_norm(raw)}» не распознан"
    return int(value), ""


def parse_sheet(
    ws, layout: Layout, warnings: list[str], *, workbook: str
) -> list[SourceStudent]:
    """Читает студентов одного листа, дописывая замечания к его строкам."""

    def cell(row: int, col: int | None) -> object:
        return None if col is None else ws.cell(row=row, column=col).value

    students: list[SourceStudent] = []
    for row in range(layout.header_row + 1, ws.max_row + 1):
        full_name = _norm(cell(row, layout.fio_col))
        if not full_name:
            continue
        explicit_surname = _norm(cell(row, layout.surname_col))
        explicit_first_name = _norm(cell(row, layout.first_name_col))
        explicit_patronymic = _norm(cell(row, layout.patronymic_col))
        surname, first_name, patronymic = _split_name(full_name)
        explicit_full_name = " ".join(
            value
            for value in (
                explicit_surname,
                explicit_first_name,
                explicit_patronymic,
            )
            if value
        )
        use_explicit_parts = bool(explicit_full_name) and (
            normalize_name(explicit_full_name) == normalize_name(full_name)
        )
        student = SourceStudent(
            workbook=workbook,
            sheet=ws.title,
            row=row,
            full_name=full_name,
            surname=explicit_surname if use_explicit_parts else surname,
            first_name=explicit_first_name if use_explicit_parts else first_name,
            patronymic=explicit_patronymic if use_explicit_parts else patronymic,
        )
        if explicit_full_name and not use_explicit_parts:
            warnings.append(
                f"{student.location} ({full_name}): отдельные колонки ФИО дают "
                f"«{explicit_full_name}» — использовано полное ФИО"
            )
        birth_date, birth_warning = parse_birth_date(cell(row, layout.birth_col))
        student.birth_date = birth_date
        if birth_warning:
            warnings.append(f"{student.location} ({full_name}): {birth_warning}")
        student.personal_number = normalize_personal_number(
            cell(row, layout.number_col)
        )
        student.group = normalize_group(_norm(cell(row, layout.group_col)))
        student.course, course_warning = _parse_course(cell(row, layout.course_col))
        if course_warning:
            warnings.append(f"{student.location} ({full_name}): {course_warning}")
        student.direction_code = _norm(cell(row, layout.direction_code_col))
        student.direction_name = _norm(cell(row, layout.direction_col))
        funding_type, funding_warning = parse_funding_type(
            _norm(cell(row, layout.funding_col))
        )
        student.funding_type = funding_type
        student.state = _norm(cell(row, layout.state_col))
        student.subdivision = _norm(cell(row, layout.subdivision_col))
        if funding_warning:
            warnings.append(f"{student.location} ({full_name}): {funding_warning}")
        student.phones = _unique(
            [normalize_phone(_norm(cell(row, col))) for col in layout.phone_cols]
        )
        student.emails = _unique(
            [normalize_email(cell(row, col)) for col in layout.email_cols]
        )
        student.telegram_user_id, telegram_warning = parse_telegram_user_id(
            cell(row, layout.telegram_id_col)
        )
        if telegram_warning:
            warnings.append(f"{student.location} ({full_name}): {telegram_warning}")
        student.telegram_username, username_warning = parse_telegram_username(
            cell(row, layout.telegram_username_col)
        )
        if username_warning:
            warnings.append(f"{student.location} ({full_name}): {username_warning}")
        students.append(student)
    return students


def _enrich_students(
    students: list[SourceStudent], enrichment: list[SourceStudent], warnings: list[str]
) -> None:
    """Дополняет учебные строки данными листа персон без создания дублей."""
    by_exact: dict[tuple[str, date | None], list[SourceStudent]] = defaultdict(list)
    by_name: dict[str, list[SourceStudent]] = defaultdict(list)
    for person in enrichment:
        name = normalize_name(person.full_name)
        by_exact[(name, person.birth_date)].append(person)
        by_name[name].append(person)

    for student in students:
        name = normalize_name(student.full_name)
        candidates = by_exact.get((name, student.birth_date), [])
        if not candidates:
            candidates = by_name.get(name, [])
        if not candidates:
            continue
        if len(candidates) > 1:
            warnings.append(
                f"{student.location} ({student.full_name}): на листе персон найдено "
                f"{len(candidates)} совпадения — контакты не перенесены"
            )
            continue
        person = candidates[0]
        if student.birth_date is None:
            student.birth_date = person.birth_date
        student.phones = _unique([*student.phones, *person.phones])
        student.emails = _unique([*student.emails, *person.emails])


def parse_workbook(path: Path) -> ParsedWorkbook:
    wb = openpyxl.load_workbook(path, data_only=True)
    students: list[SourceStudent] = []
    enrichment: list[SourceStudent] = []
    warnings: list[str] = []

    for ws in wb.worksheets:
        layout = detect_layout(ws)
        if layout is None:
            continue
        parsed = parse_sheet(ws, layout, warnings, workbook=path.name)
        if layout.number_col is None and layout.group_col is None:
            if layout.birth_col is not None or layout.phone_cols or layout.email_cols:
                enrichment.extend(parsed)
            continue
        for name, col in (
            ("Личный номер", layout.number_col),
            ("Группа", layout.group_col),
        ):
            if col is None:
                warnings.append(f"лист «{ws.title}»: колонка «{name}» не найдена")
        students.extend(parsed)

    wb.close()
    _enrich_students(students, enrichment, warnings)

    # Личный номер уникален по смыслу: две строки с одним номером — это либо
    # дубль, либо ошибка ведомости. Разбирается руками, поэтому только замечание.
    by_number: dict[str, SourceStudent] = {}
    for student in students:
        if not student.personal_number:
            warnings.append(
                f"{student.location} ({student.full_name}): нет личного номера — "
                "сверка по почте и ФИО"
            )
            continue
        first = by_number.setdefault(personal_number_key(student.personal_number), student)
        if first is not student:
            warnings.append(
                f"{student.location} ({student.full_name}): личный номер "
                f"{student.personal_number} уже встречался в {first.location} "
                f"({first.full_name})"
            )

    return ParsedWorkbook(students=students, warnings=warnings)


def parse_workbooks(paths: list[Path]) -> ParsedWorkbook:
    students: list[SourceStudent] = []
    warnings: list[str] = []
    for path in paths:
        parsed = parse_workbook(path)
        students.extend(parsed.students)
        warnings.extend(parsed.warnings)
    return ParsedWorkbook(students=students, warnings=warnings)


# ---------------------------------------------------------------------------
# План изменений
# ---------------------------------------------------------------------------
MATCH_NUMBER = "по личному номеру"
MATCH_TELEGRAM = "по Telegram ID"
MATCH_EMAIL = "по почте"
MATCH_NAME = "по ФИО"
MATCH_NEW = "будет создан"
MATCH_BLOCKED = "не сопоставлен"
MATCH_INACTIVE = "не активен в книге"


@dataclass
class NewGroup:
    """Учебная группа, которой нет в системе и которую скрипт создаст."""

    title: str
    direction_id: int
    direction_name: str
    course: int | None
    education_level: str


@dataclass
class StudentPlan:
    source: SourceStudent
    profile_id: int | None = None
    matched_by: str = MATCH_NEW
    # Строка, которую нельзя выполнить вслепую: ФИО совпало с несколькими
    # профилями, профиль уже занят другой строкой книги или под этим ФИО в базе
    # числится сотрудник. Такие пропускаются даже с --apply.
    blocked: bool = False
    grant_role: bool = False
    # (поле, было, стало) — только там, где значения разошлись.
    field_changes: list[tuple[str, str, str]] = field(default_factory=list)
    # (тип контакта, было, станет): у одного типа может быть несколько значений.
    contact_changes: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = field(
        default_factory=list
    )
    telegram_before: str = ""
    telegram_after: str = ""
    telegram_username_before: str = ""
    telegram_username_after: str = ""
    group_before: str = ""
    group_after: str = ""
    group_create: str = ""
    problems: list[str] = field(default_factory=list)

    @property
    def group_changed(self) -> bool:
        """Сообщает, меняется ли учебная группа студента."""
        return bool(self.group_after) and self.group_after != self.group_before

    @property
    def touched(self) -> bool:
        """Сообщает, есть ли для студента хоть одно изменение."""
        if self.blocked:
            return False
        return bool(
            self.profile_id is None
            or self.grant_role
            or self.field_changes
            or self.contact_changes
            or self.telegram_after
            or self.group_changed
        )


@dataclass
class DbSnapshot:
    role_id: int
    role_names: dict[int, str]
    # Нормализованный шифр -> (id, как записано в БД).
    groups: dict[str, tuple[int, str]]
    group_titles: dict[int, str]
    # Направление ищется по трём ключам: код («09.03.01»), префикс шифра,
    # название. Учебную группу без направления создать нельзя:
    # `study_groups.direction_id` NOT NULL.
    directions_by_prefix: dict[str, list[int]]
    directions_by_code: dict[str, list[int]]
    directions_by_name: dict[str, list[int]]
    direction_names: dict[int, str]
    profiles_by_number: dict[str, list[int]]
    profiles_by_email: dict[str, list[int]]
    profiles_by_telegram: dict[int, list[int]]
    profiles_by_name: dict[str, list[int]]
    profile_names: dict[int, str]
    # id профиля -> (дата рождения, личный номер, вид затрат, id группы, Telegram ID).
    profile_fields: dict[int, tuple[date | None, str, str, int | None, int | None]]
    profile_roles: dict[int, set[int]]
    profile_contacts: dict[int, list[tuple[int, str, str]]]
    telegram_usernames: dict[int, str]
    # Кафедра направления и кафедры по названию — чтобы выбрать одно из
    # нескольких направлений с тем же кодом по «Выпускающему подразделению».
    direction_subdivisions: dict[int, int] = field(default_factory=dict)
    subdivisions_by_name: dict[str, list[int]] = field(default_factory=dict)
    # Роли, с которыми совпадение по одному ФИО допустимо (куратор-студент).
    student_like_role_ids: set[int] = field(default_factory=set)


async def load_snapshot(conn) -> DbSnapshot:
    role_id = await conn.fetchval(
        "SELECT id FROM users.roles WHERE code = $1", STUDENT_ROLE
    )
    if role_id is None:
        raise SystemExit(
            "роль student отсутствует — запустите users-service, чтобы прошёл seed ролей"
        )
    role_rows = await conn.fetch("SELECT id, code, name FROM users.roles")
    role_names = {row["id"]: row["name"] or row["code"] for row in role_rows}
    student_like_role_ids = {
        row["id"] for row in role_rows if row["code"] == STUDENT_CURATOR_ROLE
    }

    groups: dict[str, tuple[int, str]] = {}
    group_titles: dict[int, str] = {}
    for row in await conn.fetch("SELECT id, title FROM users.study_groups"):
        groups[normalize_group(row["title"])] = (row["id"], row["title"])
        group_titles[row["id"]] = row["title"]

    directions_by_prefix: dict[str, list[int]] = defaultdict(list)
    directions_by_code: dict[str, list[int]] = defaultdict(list)
    directions_by_name: dict[str, list[int]] = defaultdict(list)
    direction_names: dict[int, str] = {}
    direction_subdivisions: dict[int, int] = {}
    for row in await conn.fetch(
        "SELECT id, name, code, group_prefix, subdivision_id FROM users.directions"
    ):
        direction_names[row["id"]] = row["name"]
        direction_subdivisions[row["id"]] = row["subdivision_id"]
        if row["group_prefix"]:
            directions_by_prefix[normalize_group(row["group_prefix"])].append(row["id"])
        if row["code"]:
            directions_by_code[_norm(row["code"])].append(row["id"])
        if row["name"]:
            directions_by_name[normalize_name(row["name"])].append(row["id"])

    subdivisions_by_name: dict[str, list[int]] = defaultdict(list)
    for row in await conn.fetch("SELECT id, name, short_name FROM users.subdivisions"):
        for name in {row["name"], row["short_name"]}:
            key = normalize_subdivision(name)
            if key and row["id"] not in subdivisions_by_name[key]:
                subdivisions_by_name[key].append(row["id"])

    profiles_by_number: dict[str, list[int]] = defaultdict(list)
    profiles_by_name: dict[str, list[int]] = defaultdict(list)
    profile_names: dict[int, str] = {}
    profile_fields: dict[int, tuple[date | None, str, str, int | None, int | None]] = {}
    profiles_by_telegram: dict[int, list[int]] = defaultdict(list)
    for row in await conn.fetch(
        """
        SELECT id, full_name, birth_date, personal_number, funding_type,
               study_group_id, telegram_user_id
        FROM users.profiles
        """
    ):
        profiles_by_name[normalize_name(row["full_name"])].append(row["id"])
        profile_names[row["id"]] = row["full_name"]
        profile_fields[row["id"]] = (
            row["birth_date"],
            row["personal_number"] or "",
            row["funding_type"] or "",
            row["study_group_id"],
            row["telegram_user_id"],
        )
        if row["personal_number"]:
            profiles_by_number[personal_number_key(row["personal_number"])].append(
                row["id"]
            )
        if row["telegram_user_id"] is not None:
            profiles_by_telegram[int(row["telegram_user_id"])].append(row["id"])

    profiles_by_email: dict[str, list[int]] = defaultdict(list)
    for row in await conn.fetch(
        """
        SELECT pc.profile_id, lower(c.value) AS value
        FROM users.profile_contacts pc
        JOIN users.contacts c ON c.id = pc.contact_id
        WHERE c.type = $1
        """,
        CONTACT_TYPE_EMAIL,
    ):
        profile_ids = profiles_by_email[row["value"]]
        if row["profile_id"] not in profile_ids:
            profile_ids.append(row["profile_id"])

    telegram_usernames: dict[int, str] = {}
    for row in await conn.fetch(
        """
        SELECT user_id, profile_id, username
        FROM users.messenger_accounts
        WHERE channel = $1
        """,
        TELEGRAM_CHANNEL,
    ):
        user_id = int(row["user_id"])
        telegram_usernames[user_id] = row["username"] or ""
        if row["profile_id"] is not None:
            profile_ids = profiles_by_telegram[user_id]
            if row["profile_id"] not in profile_ids:
                profile_ids.append(row["profile_id"])

    profile_roles: dict[int, set[int]] = defaultdict(set)
    for row in await conn.fetch("SELECT profile_id, role_id FROM users.profile_roles"):
        profile_roles[row["profile_id"]].add(row["role_id"])

    profile_contacts: dict[int, list[tuple[int, str, str]]] = defaultdict(list)
    for row in await conn.fetch(
        """
        SELECT pc.profile_id, c.id, c.type, c.value
        FROM users.profile_contacts pc
        JOIN users.contacts c ON c.id = pc.contact_id
        """
    ):
        profile_contacts[row["profile_id"]].append(
            (row["id"], row["type"], row["value"])
        )

    return DbSnapshot(
        role_id=role_id,
        role_names=role_names,
        groups=groups,
        group_titles=group_titles,
        directions_by_prefix=dict(directions_by_prefix),
        directions_by_code=dict(directions_by_code),
        directions_by_name=dict(directions_by_name),
        direction_names=direction_names,
        profiles_by_number=dict(profiles_by_number),
        profiles_by_email=dict(profiles_by_email),
        profiles_by_telegram=dict(profiles_by_telegram),
        profiles_by_name=dict(profiles_by_name),
        profile_names=profile_names,
        profile_fields=profile_fields,
        profile_roles=profile_roles,
        profile_contacts=profile_contacts,
        telegram_usernames=telegram_usernames,
        direction_subdivisions=direction_subdivisions,
        subdivisions_by_name=dict(subdivisions_by_name),
        student_like_role_ids=student_like_role_ids,
    )


_DIRECTION_CODE_RE = re.compile(r"\d{2}\.\d{2}\.\d{2}")


def _resolve_direction(source: SourceStudent, db: DbSnapshot) -> tuple[int | None, str]:
    """Ищет направление под новую группу. Возвращает (id, причина неудачи).

    Код направления из книги точнее префикса шифра: один префикс («ЭФБО») бывает
    у групп разных направлений. Если кандидатов несколько, выбор сужается
    выпускающей кафедрой, а затем пересечением кода и префикса.
    """
    subdivision_ids = set(
        db.subdivisions_by_name.get(normalize_subdivision(source.subdivision), [])
    )

    def by_subdivision(candidates: list[int]) -> list[int]:
        narrowed = [
            c for c in candidates if db.direction_subdivisions.get(c) in subdivision_ids
        ]
        return narrowed or candidates

    # Код в книге записан вместе с названием («09.03.01 Информатика ...»),
    # поэтому берём из ячейки первое, что похоже на код направления.
    direction_text = source.direction_code or source.direction_name
    code_match = _DIRECTION_CODE_RE.search(direction_text)
    code = code_match.group(0) if code_match else ""
    by_code = by_subdivision(db.directions_by_code.get(code, [])) if code else []
    if len(by_code) == 1:
        return by_code[0], ""

    prefix = normalize_group(source.group[:4])
    by_prefix = by_subdivision(db.directions_by_prefix.get(prefix, []))
    if by_code and by_prefix:
        by_prefix = [c for c in by_prefix if c in by_code] or by_prefix
    if len(by_prefix) == 1:
        return by_prefix[0], ""

    name = re.sub(r"^\s*\d{2}\.\d{2}\.\d{2}\s*", "", source.direction_name) or re.sub(
        r"^\s*\d{2}\.\d{2}\.\d{2}\s*", "", source.direction_code
    )
    by_name = (
        by_subdivision(db.directions_by_name.get(normalize_name(name), []))
        if name
        else []
    )
    if len(by_name) == 1:
        return by_name[0], ""

    if by_code:
        return None, f"код {code} у нескольких направлений в БД"
    if by_prefix:
        return None, f"префикс {prefix} у нескольких направлений в БД"
    if by_name:
        return None, f"название «{name}» у нескольких направлений в БД"
    return (
        None,
        f"направление не найдено ни по коду, ни по префиксу {prefix}, ни по названию",
    )


def build_plan(
    data: ParsedWorkbook, db: DbSnapshot, *, today: date
) -> tuple[list[StudentPlan], dict[str, NewGroup]]:
    plans: list[StudentPlan] = []
    # Профиль не должен достаться двум строкам книги: иначе второй студент молча
    # затрёт контакты первого.
    claimed: dict[int, str] = {}
    # Строки книги, уже занявшие личный номер и — для новых людей — ФИО. Без них
    # дубль в ведомости превращается в два профиля: в снимке БД созданного на
    # этом же прогоне человека ещё нет, и второй строке его не найти.
    seen_numbers: dict[str, SourceStudent] = {}
    seen_telegram: dict[int, SourceStudent] = {}
    seen_new_names: dict[str, SourceStudent] = {}
    seen_new_emails: dict[str, SourceStudent] = {}
    # Группы, которых нет в системе, — общие на весь прогон: одну группу из
    # тридцати строк книги нужно создать один раз.
    to_create: dict[str, NewGroup] = {}

    for source in data.students:
        plan = StudentPlan(source=source)
        number_key = personal_number_key(source.personal_number)

        # Отчисленный или ушедший в академ — не повод выдавать роль и менять
        # группу. Профиль ищем только чтобы показать его в отчёте и не записать
        # человека в «нет в книге».
        if not is_active_state(source.state):
            plan.blocked = True
            plan.matched_by = MATCH_INACTIVE
            candidates = db.profiles_by_number.get(number_key, []) if number_key else []
            if len(candidates) == 1:
                plan.profile_id = candidates[0]
            found = f" (в БД — профиль #{plan.profile_id})" if plan.profile_id else ""
            plan.problems.append(
                f"состояние «{source.state}» — строка пропущена{found}"
            )
            plans.append(plan)
            continue

        duplicate = seen_numbers.get(number_key) if number_key else None
        if duplicate is not None:
            plan.blocked = True
            plan.matched_by = MATCH_BLOCKED
            plan.problems.append(
                f"личный номер {source.personal_number} уже занят строкой "
                f"{duplicate.location} («{duplicate.full_name}») — строка пропущена"
            )
            plans.append(plan)
            continue
        if number_key:
            seen_numbers[number_key] = source

        duplicate_telegram = (
            seen_telegram.get(source.telegram_user_id)
            if source.telegram_user_id is not None
            else None
        )
        if duplicate_telegram is not None:
            plan.blocked = True
            plan.matched_by = MATCH_BLOCKED
            plan.problems.append(
                f"Telegram ID {source.telegram_user_id} уже указан в строке "
                f"{duplicate_telegram.location} («{duplicate_telegram.full_name}») — "
                "строка пропущена"
            )
            plans.append(plan)
            continue
        if source.telegram_user_id is not None:
            seen_telegram[source.telegram_user_id] = source

        profile_id = None
        if source.personal_number:
            candidates = db.profiles_by_number.get(number_key, [])
            if len(candidates) == 1:
                profile_id, plan.matched_by = candidates[0], MATCH_NUMBER
            elif len(candidates) > 1:
                plan.blocked = True
                plan.problems.append(
                    f"в БД {len(candidates)} профиля с личным номером "
                    f"{source.personal_number} (id: "
                    f"{', '.join(str(c) for c in candidates)}) — разберите вручную"
                )

        if not plan.blocked and source.telegram_user_id is not None:
            candidates = db.profiles_by_telegram.get(source.telegram_user_id, [])
            if len(candidates) > 1:
                plan.blocked = True
                plan.problems.append(
                    f"Telegram ID {source.telegram_user_id} связан с несколькими "
                    f"профилями (id: {', '.join(str(c) for c in candidates)})"
                )
            elif candidates:
                found = candidates[0]
                if profile_id is not None and profile_id != found:
                    plan.blocked = True
                    plan.problems.append(
                        f"личный номер указывает на профиль #{profile_id}, а Telegram ID "
                        f"{source.telegram_user_id} — на профиль #{found}"
                    )
                elif profile_id is None:
                    profile_id, plan.matched_by = found, MATCH_TELEGRAM

        if not plan.blocked and source.emails:
            email_candidates = {
                candidate
                for email in source.emails
                for candidate in db.profiles_by_email.get(email, [])
            }
            if len(email_candidates) > 1:
                plan.blocked = True
                plan.problems.append(
                    "адреса почты указывают на разные профили (id: "
                    f"{', '.join(str(c) for c in sorted(email_candidates))})"
                )
            elif email_candidates:
                found = next(iter(email_candidates))
                if profile_id is not None and profile_id != found:
                    plan.blocked = True
                    plan.problems.append(
                        f"сильный идентификатор указывает на профиль #{profile_id}, "
                        f"а почта — на профиль #{found}"
                    )
                elif profile_id is None:
                    profile_id, plan.matched_by = found, MATCH_EMAIL
        if profile_id is None and not plan.blocked:
            candidates = db.profiles_by_name.get(normalize_name(source.full_name), [])
            if len(candidates) == 1:
                profile_id, plan.matched_by = candidates[0], MATCH_NAME
            elif len(candidates) > 1:
                plan.blocked = True
                plan.problems.append(
                    f"в БД {len(candidates)} профиля с таким ФИО (id: "
                    f"{', '.join(str(c) for c in candidates)}) — сопоставьте вручную"
                )

        if profile_id is not None and profile_id in claimed:
            plan.blocked = True
            plan.problems.append(
                f"профиль #{profile_id} уже сопоставлен с «{claimed[profile_id]}» — строка пропущена"
            )
        # Однофамилец-сотрудник опаснее лишнего профиля: по одному ФИО студента к
        # чужой карточке не привязываем. Куратор-студент — исключение: это тот
        # же студент, заведённый раньше импортом кураторов без номера и группы.
        if profile_id is not None and plan.matched_by == MATCH_NAME:
            profile_role_ids = db.profile_roles.get(profile_id, set())
            other_roles = [
                db.role_names.get(rid, str(rid))
                for rid in sorted(profile_role_ids)
                if rid != db.role_id and rid not in db.student_like_role_ids
            ]
            if not other_roles and profile_role_ids & db.student_like_role_ids:
                plan.problems.append(
                    f"профиль #{profile_id} — куратор-студент, сопоставлен только по "
                    "ФИО; проверьте, что это тот же человек"
                )
            if other_roles:
                plan.blocked = True
                plan.problems.append(
                    f"совпадение только по ФИО, а профиль #{profile_id} — это "
                    f"{', '.join(other_roles)}; сверьте вручную"
                )

        if plan.blocked:
            # Ничего не планируем: пока человек не сопоставлен вручную, любое
            # изменение ушло бы не в тот профиль.
            plan.matched_by = MATCH_BLOCKED
            plans.append(plan)
            continue

        if profile_id is not None:
            claimed[profile_id] = source.full_name
            plan.profile_id = profile_id
            plan.grant_role = db.role_id not in db.profile_roles.get(profile_id, set())
            stored_name = db.profile_names.get(profile_id, "")
            if normalize_name(stored_name) != normalize_name(source.full_name):
                plan.problems.append(f"в БД ФИО записано как «{stored_name}»")
        else:
            # Новый человек. Одно и то же ФИО дважды — либо дубль строки, либо
            # настоящие однофамильцы: разные личные номера или разные уникальные
            # адреса почты позволяют завести две карточки без слияния.
            name_key = normalize_name(source.full_name)
            twin = seen_new_names.get(name_key)
            email_twin = next(
                (seen_new_emails[email] for email in source.emails
                 if email in seen_new_emails), None
            )
            if email_twin is not None:
                plan.blocked = True
                plan.matched_by = MATCH_BLOCKED
                plan.problems.append(
                    f"такая же почта уже указана в строке {email_twin.location} — "
                    "строка пропущена"
                )
                plans.append(plan)
                continue
            distinct_emails = bool(source.emails and twin and twin.emails) and not (
                set(source.emails) & set(twin.emails)
            )
            if twin is not None and not (
                source.personal_number and twin.personal_number
            ) and not distinct_emails:
                plan.blocked = True
                plan.matched_by = MATCH_BLOCKED
                plan.problems.append(
                    f"такое же ФИО уже заводится строкой {twin.location}, а личного "
                    "номера или разной почты, чтобы развести людей, нет — строка пропущена"
                )
                plans.append(plan)
                continue
            if twin is not None:
                plan.problems.append(
                    f"однофамилец в строке {twin.location} — заводится вторым профилем "
                    f"(разные идентификаторы: личные номера или почта)"
                )
            seen_new_names[name_key] = source
            for email in source.emails:
                seen_new_emails[email] = source
            plan.grant_role = True

        # Поля профиля: книга — источник истины, но затираем только тем, что в
        # ней есть. Пустая ячейка ничего не стирает.
        (
            birth_before,
            number_before,
            funding_before,
            group_id_before,
            telegram_before,
        ) = db.profile_fields.get(profile_id or -1, (None, "", "", None, None))
        if source.birth_date and source.birth_date != birth_before:
            plan.field_changes.append(
                (
                    "Дата рождения",
                    birth_before.isoformat() if birth_before else "",
                    source.birth_date.isoformat(),
                )
            )
        if source.personal_number and source.personal_number != number_before:
            plan.field_changes.append(
                ("Личный номер", number_before, source.personal_number)
            )
        if source.funding_type and source.funding_type != funding_before:
            plan.field_changes.append(
                (
                    "Вид затрат",
                    FUNDING_TYPE_LABELS.get(funding_before, funding_before),
                    FUNDING_TYPE_LABELS[source.funding_type],
                )
            )

        if source.telegram_user_id is not None:
            stored_username = db.telegram_usernames.get(source.telegram_user_id, "")
            messenger_missing = source.telegram_user_id not in db.telegram_usernames
            if (
                telegram_before != source.telegram_user_id
                or messenger_missing
                or (
                    source.telegram_username
                    and source.telegram_username != stored_username
                )
            ):
                plan.telegram_before = str(telegram_before or "")
                plan.telegram_after = str(source.telegram_user_id)
                plan.telegram_username_before = stored_username
                plan.telegram_username_after = source.telegram_username
        elif source.telegram_username:
            plan.problems.append(
                "Telegram username указан без UserID — сохранится только ссылка-контакт"
            )

        # Контакты: тип, который есть в книге, приводится ко всем значениям книги.
        stored_contacts = db.profile_contacts.get(profile_id or -1, [])
        for contact_type, wanted in source.contacts.items():
            if not wanted:
                continue
            current = tuple(
                value for _id, ctype, value in stored_contacts if ctype == contact_type
            )
            if sorted(current) == sorted(wanted):
                continue
            plan.contact_changes.append((contact_type, current, wanted))

        # Учебная группа.
        plan.group_before = db.group_titles.get(group_id_before or -1, "")
        if not source.group:
            plan.problems.append("в книге не указана группа")
        else:
            entry = db.groups.get(source.group)
            if entry is not None:
                plan.group_after = entry[1]
            elif source.group in to_create:
                plan.group_after = to_create[source.group].title
                plan.group_create = source.group
            else:
                direction_id, reason = _resolve_direction(source, db)
                if direction_id is None:
                    plan.problems.append(f"группа {source.group} не заведена: {reason}")
                else:
                    prefix = normalize_group(source.group[:4])
                    to_create[source.group] = NewGroup(
                        title=source.group,
                        direction_id=direction_id,
                        direction_name=db.direction_names.get(direction_id, ""),
                        course=source.course or course_from_title(source.group, today),
                        education_level=education_level_from_prefix(prefix),
                    )
                    plan.group_after = source.group
                    plan.group_create = source.group

        plans.append(plan)

    return plans, to_create


def students_missing_from_book(
    plans: list[StudentPlan], db: DbSnapshot
) -> list[tuple[int, str, str, str]]:
    """Студенты из БД, которых книга не назвала: (id, ФИО, личный номер, группа).

    Имеет смысл, когда книга — полный контингент. Профили строк, пропущенных
    из-за неоднозначного сопоставления, сюда тоже попадают: их id план не знает.
    """
    named = {plan.profile_id for plan in plans if plan.profile_id is not None}
    missing = []
    for profile_id, roles in db.profile_roles.items():
        if db.role_id not in roles or profile_id in named:
            continue
        _birth, number, _funding, group_id, _telegram = db.profile_fields.get(
            profile_id, (None, "", "", None, None)
        )
        missing.append(
            (
                profile_id,
                db.profile_names.get(profile_id, ""),
                number,
                db.group_titles.get(group_id or -1, ""),
            )
        )
    return sorted(missing, key=lambda item: (item[3], normalize_name(item[1])))


# ---------------------------------------------------------------------------
# Запись в БД
# ---------------------------------------------------------------------------
@dataclass
class Stats:
    profiles_created: int = 0
    profiles_updated: int = 0
    roles_granted: int = 0
    contacts_updated: int = 0
    telegram_bound: int = 0
    groups_assigned: int = 0
    groups_created: int = 0
    skipped: int = 0


async def _unique_group_slug(conn, title: str) -> str:
    """Подбирает свободный слаг: `study_groups.slug` UNIQUE на всю таблицу."""
    candidate = slugify(title)
    unique, suffix = candidate, 1
    while await conn.fetchval(
        "SELECT 1 FROM users.study_groups WHERE slug = $1", unique
    ):
        suffix += 1
        unique = f"{candidate}-{suffix}"
    return unique


async def _create_groups(conn, db: DbSnapshot, to_create: dict[str, NewGroup]) -> int:
    """Заводит недостающие учебные группы и добавляет их в снимок."""
    created = 0
    for key, group in sorted(to_create.items()):
        # Повторная проверка: группа могла появиться между снимком и записью.
        existing = await conn.fetchval(
            "SELECT id FROM users.study_groups WHERE upper(btrim(title)) = $1", key
        )
        if existing is None:
            existing = await conn.fetchval(
                """
                INSERT INTO users.study_groups
                    (title, slug, direction_id, course, education_level, created_at, updated_at)
                VALUES ($1, $2, $3, $4, $5, now(), now()) RETURNING id
                """,
                group.title,
                await _unique_group_slug(conn, group.title),
                group.direction_id,
                group.course,
                group.education_level,
            )
            created += 1
        db.groups[key] = (existing, group.title)
        db.group_titles[existing] = group.title
    return created


async def _upsert_telegram_account(
    conn, *, profile_id: int, user_id: int, username: str
) -> None:
    """Синхронизирует денормализованный ID и канонический снимок канала."""
    await conn.execute(
        """
        UPDATE users.messenger_accounts
        SET profile_id = NULL, updated_at = now()
        WHERE profile_id = $1 AND channel = $2 AND user_id <> $3
        """,
        profile_id,
        TELEGRAM_CHANNEL,
        user_id,
    )
    await conn.execute(
        """
        INSERT INTO users.messenger_accounts
            (profile_id, channel, user_id, first_name, last_name, display_name,
             username, created_at, updated_at)
        VALUES ($1, $2, $3, '', '', '', $4, now(), now())
        ON CONFLICT (channel, user_id) DO UPDATE SET
            profile_id = EXCLUDED.profile_id,
            username = COALESCE(NULLIF(EXCLUDED.username, ''), messenger_accounts.username),
            updated_at = now()
        """,
        profile_id,
        TELEGRAM_CHANNEL,
        user_id,
        username,
    )


PROGRESS_EVERY = 200


class _Progress:
    """Печатает ход записи: на тысячах строк без него прогон неотличим от зависания."""

    def __init__(self, title: str, total: int) -> None:
        self.title = title
        self.total = total
        self.done = 0
        self.started = time.monotonic()
        if total:
            print(f"  {title}: 0/{total}", flush=True)

    def step(self) -> None:
        self.done += 1
        if self.done == self.total or self.done % PROGRESS_EVERY == 0:
            elapsed = time.monotonic() - self.started
            print(f"  {self.title}: {self.done}/{self.total} ({elapsed:.0f} с)", flush=True)


async def apply_plan(
    conn, plans: list[StudentPlan], db: DbSnapshot, to_create: dict[str, NewGroup]
) -> Stats:
    """Записывает план.

    Однотипные обновления уходят пакетами (`executemany`): при удалённой БД
    построчные запросы на тысячах студентов растягивались на десятки минут без
    единой строки вывода. Построчно остаются только вставки новых профилей —
    нужен их id — и редкие контакты с Telegram, и у них печатается прогресс.
    """
    stats = Stats()
    print("\nзапись:", flush=True)
    # Группы создаются до студентов: дальше они привязываются тем же кодом, что и
    # давно существующие.
    stats.groups_created = await _create_groups(conn, db, to_create)
    print(f"  учебных групп создано: {stats.groups_created}", flush=True)

    active = [plan for plan in plans if not plan.blocked]
    stats.skipped = len(plans) - len(active)

    def group_id_of(plan: StudentPlan) -> int | None:
        if not plan.group_changed:
            return None
        return db.groups[normalize_group(plan.group_after)][0]

    new_plans = [plan for plan in active if plan.profile_id is None]
    existing = [plan for plan in active if plan.profile_id is not None]

    progress = _Progress("новые профили", len(new_plans))
    for plan in new_plans:
        source = plan.source
        group_id = group_id_of(plan)
        plan.profile_id = await conn.fetchval(
            """
            INSERT INTO users.profiles
                (surname, first_name, patronymic, full_name, birth_date,
                 personal_number, funding_type, study_group_id, telegram_user_id,
                 is_active, created_at, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, true, now(), now())
            RETURNING id
            """,
            source.surname,
            source.first_name,
            source.patronymic,
            source.full_name,
            source.birth_date,
            source.personal_number,
            source.funding_type,
            group_id,
            source.telegram_user_id,
        )
        stats.profiles_created += 1
        if group_id is not None:
            stats.groups_assigned += 1
        progress.step()

    field_rows = [
        (
            plan.profile_id,
            plan.source.birth_date,
            plan.source.personal_number,
            plan.source.funding_type,
            plan.source.telegram_user_id,
        )
        for plan in existing
        if plan.field_changes or plan.telegram_after
    ]
    if field_rows:
        print(f"  поля профилей: {len(field_rows)}…", flush=True)
        await conn.executemany(
            """
            UPDATE users.profiles SET
                birth_date = COALESCE($2::date, birth_date),
                personal_number = COALESCE(NULLIF($3::varchar, ''), personal_number),
                funding_type = COALESCE(NULLIF($4::varchar, ''), funding_type),
                telegram_user_id = COALESCE($5::bigint, telegram_user_id),
                updated_at = now()
            WHERE id = $1
            """,
            field_rows,
        )
        stats.profiles_updated = len(field_rows)

    group_rows = [
        (plan.profile_id, group_id)
        for plan in existing
        if (group_id := group_id_of(plan)) is not None
    ]
    if group_rows:
        print(f"  привязки к группам: {len(group_rows)}…", flush=True)
        await conn.executemany(
            "UPDATE users.profiles SET study_group_id = $2, updated_at = now() WHERE id = $1",
            group_rows,
        )
        stats.groups_assigned += len(group_rows)

    role_rows = [(plan.profile_id, db.role_id) for plan in active if plan.grant_role]
    if role_rows:
        print(f"  роли «Студент»: {len(role_rows)}…", flush=True)
        # Сколько выдано на самом деле — разница до и после: ON CONFLICT молча
        # пропускает существующие, а executemany не отдаёт RETURNING.
        count_sql = "SELECT count(*) FROM users.profile_roles WHERE role_id = $1"
        before = await conn.fetchval(count_sql, db.role_id)
        await conn.executemany(
            """
            INSERT INTO users.profile_roles (profile_id, role_id) VALUES ($1, $2)
            ON CONFLICT ON CONSTRAINT uq_profile_roles_profile_role DO NOTHING
            """,
            role_rows,
        )
        stats.roles_granted = await conn.fetchval(count_sql, db.role_id) - before

    extra = [
        plan
        for plan in active
        if plan.contact_changes
        or (plan.source.telegram_user_id is not None and plan.telegram_after)
    ]
    progress = _Progress("контакты и Telegram", len(extra))
    for plan in extra:
        source = plan.source
        profile_id = plan.profile_id
        if source.telegram_user_id is not None and plan.telegram_after:
            await _upsert_telegram_account(
                conn,
                profile_id=profile_id,
                user_id=source.telegram_user_id,
                username=source.telegram_username,
            )
            stats.telegram_bound += 1

        for contact_type, _before, after in plan.contact_changes:
            old_ids = [
                cid
                for cid, ctype, _value in db.profile_contacts.get(profile_id, [])
                if ctype == contact_type
            ]
            if old_ids:
                await conn.execute(
                    "DELETE FROM users.profile_contacts WHERE profile_id = $1 AND contact_id = ANY($2::int[])",
                    profile_id,
                    old_ids,
                )
                await conn.execute(
                    "DELETE FROM users.contacts WHERE id = ANY($1::int[])", old_ids
                )
            for value in after:
                contact_id = await conn.fetchval(
                    """
                    INSERT INTO users.contacts (type, value, created_at, updated_at)
                    VALUES ($1, $2, now(), now()) RETURNING id
                    """,
                    contact_type,
                    value,
                )
                await conn.execute(
                    "INSERT INTO users.profile_contacts (profile_id, contact_id) VALUES ($1, $2)",
                    profile_id,
                    contact_id,
                )
            stats.contacts_updated += 1
        progress.step()

    return stats


# ---------------------------------------------------------------------------
# Отчёт
# ---------------------------------------------------------------------------
def _autosize(ws, widths: list[int]) -> None:
    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width


def write_report(
    path: Path,
    plans: list[StudentPlan],
    to_create: dict[str, NewGroup],
    warnings: list[str],
    *,
    applied: bool,
    missing: list[tuple[int, str, str, str]] = (),
) -> None:
    wb = openpyxl.Workbook()

    ws = wb.active
    ws.title = "Студенты"
    ws.append(
        [
            "Строка книги",
            "ФИО",
            "Сопоставление",
            "Роль",
            "Дата рождения: было",
            "Дата рождения: станет",
            "Личный номер: было",
            "Личный номер: станет",
            "Вид затрат: было",
            "Вид затрат: станет",
            "Группа: было",
            "Группа: станет",
            "Телефон: было",
            "Телефон: станет",
            "Почта: было",
            "Почта: станет",
            "Telegram ID: было",
            "Telegram ID: станет",
            "Telegram username: было",
            "Telegram username: станет",
            "Замечания",
        ]
    )
    for plan in plans:
        fields = {name: (before, after) for name, before, after in plan.field_changes}
        contacts = {
            ctype: (before, after) for ctype, before, after in plan.contact_changes
        }
        birth_before, birth_after = fields.get("Дата рождения", ("", ""))
        number_before, number_after = fields.get("Личный номер", ("", ""))
        funding_before, funding_after = fields.get("Вид затрат", ("", ""))
        phone_before, phone_after = contacts.get(CONTACT_TYPE_PHONE, ((), ()))
        email_before, email_after = contacts.get(CONTACT_TYPE_EMAIL, ((), ()))
        ws.append(
            [
                plan.source.location,
                plan.source.full_name,
                plan.matched_by,
                "—" if plan.blocked else ("выдать" if plan.grant_role else "есть"),
                birth_before,
                birth_after,
                number_before,
                number_after,
                funding_before,
                funding_after,
                plan.group_before,
                plan.group_after if plan.group_changed else "",
                ", ".join(phone_before),
                ", ".join(phone_after),
                ", ".join(email_before),
                ", ".join(email_after),
                plan.telegram_before,
                plan.telegram_after,
                plan.telegram_username_before,
                plan.telegram_username_after,
                "; ".join(plan.problems),
            ]
        )
    _autosize(
        ws,
        [
            34,
            34,
            20,
            8,
            20,
            22,
            20,
            22,
            18,
            20,
            16,
            16,
            22,
            22,
            32,
            32,
            20,
            20,
            24,
            24,
            52,
        ],
    )
    ws.freeze_panes = "A2"

    ws = wb.create_sheet("Новые группы")
    ws.append(["Группа", "Направление", "Курс", "Уровень", "Студентов в книге"])
    counts: dict[str, int] = defaultdict(int)
    for plan in plans:
        if plan.group_create:
            counts[plan.group_create] += 1
    for key, group in sorted(to_create.items()):
        ws.append(
            [
                group.title,
                group.direction_name,
                group.course if group.course is not None else "",
                group.education_level,
                counts.get(key, 0),
            ]
        )
    _autosize(ws, [16, 52, 8, 14, 20])
    ws.freeze_panes = "A2"

    ws = wb.create_sheet("Нет в книге")
    ws.append(["id профиля", "ФИО", "Личный номер", "Группа в БД"])
    for row in missing:
        ws.append(list(row))
    _autosize(ws, [12, 40, 16, 16])
    ws.freeze_panes = "A2"

    ws = wb.create_sheet("Замечания")
    ws.append(["Замечание"])
    for warning in warnings:
        ws.append([warning])
    _autosize(ws, [120])

    ws = wb.create_sheet("Сводка")
    rows = [
        (
            "Режим",
            "изменения записаны" if applied else "предпросмотр (--apply не задан)",
        ),
        ("Студентов в книге", len(plans)),
        ("Из них с изменениями", sum(1 for p in plans if p.touched)),
        (
            "Не найдены в БД (будут созданы)",
            sum(1 for p in plans if p.matched_by == MATCH_NEW),
        ),
        (
            "Сопоставлены по личному номеру",
            sum(1 for p in plans if p.matched_by == MATCH_NUMBER),
        ),
        (
            "Сопоставлены по Telegram ID",
            sum(1 for p in plans if p.matched_by == MATCH_TELEGRAM),
        ),
        ("Сопоставлены по почте", sum(1 for p in plans if p.matched_by == MATCH_EMAIL)),
        ("Сопоставлены по ФИО", sum(1 for p in plans if p.matched_by == MATCH_NAME)),
        (
            "Не сопоставлены (пропускаются)",
            sum(1 for p in plans if p.matched_by == MATCH_BLOCKED),
        ),
        (
            "Не активны в книге (пропускаются)",
            sum(1 for p in plans if p.matched_by == MATCH_INACTIVE),
        ),
        ("Студентов в БД нет в книге", len(missing)),
        ("Роль «Студент» выдать", sum(1 for p in plans if p.grant_role)),
        ("Обновлений полей профиля", sum(len(p.field_changes) for p in plans)),
        ("Обновлений контактов", sum(len(p.contact_changes) for p in plans)),
        ("Привязок Telegram", sum(1 for p in plans if p.telegram_after)),
        ("Смен учебной группы", sum(1 for p in plans if p.group_changed)),
        ("Групп будет создано", len(to_create)),
        ("Замечаний", len(warnings)),
    ]
    for name, value in rows:
        ws.append([name, value])
    _autosize(ws, [40, 44])

    wb.save(path)


def print_summary(
    plans: list[StudentPlan],
    to_create: dict[str, NewGroup],
    warnings: list[str],
    missing: list[tuple[int, str, str, str]] = (),
) -> None:
    print(f"студентов в книге: {len(plans)}")
    print(
        f"  сопоставлено по номеру:  {sum(1 for p in plans if p.matched_by == MATCH_NUMBER)}"
    )
    print(
        f"  сопоставлено по Telegram:{sum(1 for p in plans if p.matched_by == MATCH_TELEGRAM):3}"
    )
    print(
        f"  сопоставлено по почте:   {sum(1 for p in plans if p.matched_by == MATCH_EMAIL)}"
    )
    print(
        f"  сопоставлено по ФИО:     {sum(1 for p in plans if p.matched_by == MATCH_NAME)}"
    )
    print(
        f"  не найдено (создадутся): {sum(1 for p in plans if p.matched_by == MATCH_NEW)}"
    )
    print(
        f"  не сопоставлено (пропуск): {sum(1 for p in plans if p.matched_by == MATCH_BLOCKED)}"
    )
    print(
        f"  не активны (пропуск):    {sum(1 for p in plans if p.matched_by == MATCH_INACTIVE)}"
    )
    print(f"  студентов БД нет в книге: {len(missing)} (см. лист «Нет в книге»)")
    print(f"  роль выдать:             {sum(1 for p in plans if p.grant_role)}")
    print(f"  полей профиля обновить:  {sum(len(p.field_changes) for p in plans)}")
    print(f"  обновлений контактов:    {sum(len(p.contact_changes) for p in plans)}")
    print(f"  привязок Telegram:       {sum(1 for p in plans if p.telegram_after)}")
    print(f"  смен учебной группы:     {sum(1 for p in plans if p.group_changed)}")
    print(f"  групп будет создано:     {len(to_create)}")

    problems = [
        (p.source.location, p.source.full_name, problem)
        for p in plans
        for problem in p.problems
    ]
    if problems:
        print(f"\nтребуют внимания ({len(problems)}):")
        for location, name, problem in problems:
            print(f"  - {location} {name}: {problem}")
    if to_create:
        print(f"\nбудут созданы группы ({len(to_create)}):")
        for group in sorted(to_create.values(), key=lambda g: g.title):
            course = (
                f"{group.course} курс"
                if group.course is not None
                else "курс неизвестен"
            )
            print(f"  - {group.title} — {group.direction_name} ({course})")
    if warnings:
        print(f"\nзамечания к книге ({len(warnings)}):")
        for warning in warnings:
            print(f"  - {warning}")


# ---------------------------------------------------------------------------
def _asyncpg_dsn(url: str) -> str:
    scheme, _, rest = url.partition("://")
    return "postgresql://" + rest if "+" in scheme else url


async def _run_db(
    database_url: str,
    data: ParsedWorkbook,
    *,
    apply: bool,
    report: Path | None,
    today: date,
) -> None:
    import asyncpg

    conn = await asyncpg.connect(_asyncpg_dsn(database_url))
    try:
        tx = conn.transaction()
        await tx.start()
        try:
            # Чужая блокировка (users-service, недобитый прошлый прогон) иначе
            # превращает импорт в бесконечное ожидание без единой строки вывода.
            await conn.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
            db = await load_snapshot(conn)
            plans, to_create = build_plan(data, db, today=today)
            missing = students_missing_from_book(plans, db)
            print_summary(plans, to_create, data.warnings, missing)
            if apply:
                stats = await apply_plan(conn, plans, db, to_create)
                print("\nзаписано:")
                print(f"  профилей создано:        {stats.profiles_created}")
                print(f"  профилей обновлено:      {stats.profiles_updated}")
                print(f"  учебных групп создано:   {stats.groups_created}")
                print(f"  ролей выдано:            {stats.roles_granted}")
                print(f"  контактов обновлено:     {stats.contacts_updated}")
                print(f"  Telegram привязано:      {stats.telegram_bound}")
                print(f"  привязок к группе:       {stats.groups_assigned}")
                print(f"  строк пропущено:         {stats.skipped}")
            if report is not None:
                print(f"\nпишу отчёт {report}…", flush=True)
                write_report(
                    report, plans, to_create, data.warnings, applied=apply, missing=missing
                )
                print(f"\nотчёт: {report}")
            if apply:
                await tx.commit()
                print("Готово, изменения зафиксированы.")
            else:
                await tx.rollback()
                print(
                    "\nПредпросмотр (изменения откачены). Для записи добавьте --apply."
                )
        except Exception:
            await tx.rollback()
            raise
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Импорт обучающихся из книги со списком студентов"
    )
    parser.add_argument(
        "--workbook",
        required=True,
        action="append",
        help="путь к .xlsx со студентами; параметр можно повторять",
    )
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument(
        "--apply",
        action="store_true",
        help="записать изменения (по умолчанию предпросмотр)",
    )
    parser.add_argument(
        "--report", default=DEFAULT_REPORT, help="куда положить .xlsx-отчёт"
    )
    parser.add_argument("--no-report", action="store_true", help="не писать отчёт")
    parser.add_argument(
        "--as-of",
        default="",
        help="дата, от которой считается курс новых групп (ГГГГ-ММ-ДД); по умолчанию сегодня",
    )
    args = parser.parse_args()

    workbook_paths = [Path(value) for value in args.workbook]
    missing = [path for path in workbook_paths if not path.exists()]
    if missing:
        parser.error(f"книга не найдена: {missing[0]}")
    report = None if args.no_report else Path(args.report)
    try:
        today = (
            date.fromisoformat(args.as_of)
            if args.as_of
            else datetime.now().astimezone().date()
        )
    except ValueError:
        parser.error(
            f"--as-of ожидает дату в формате ГГГГ-ММ-ДД, получено: {args.as_of}"
        )

    data = parse_workbooks(workbook_paths)

    if not args.database_url:
        if args.apply:
            parser.error("--apply требует --database-url")
        print(f"разобрано студентов: {len(data.students)}")
        groups = {s.group for s in data.students if s.group}
        print(f"  групп:                   {len(groups)}")
        print(
            f"  с личным номером:        {sum(1 for s in data.students if s.personal_number)}"
        )
        print(
            f"  с датой рождения:        {sum(1 for s in data.students if s.birth_date)}"
        )
        print(
            f"  с видом затрат:          {sum(1 for s in data.students if s.funding_type)}"
        )
        print(
            f"  не активны:              {sum(1 for s in data.students if not is_active_state(s.state))}"
        )
        print(f"  с телефоном:             {sum(1 for s in data.students if s.phones)}")
        print(f"  с почтой:                {sum(1 for s in data.students if s.emails)}")
        print(
            f"  с Telegram ID:           {sum(1 for s in data.students if s.telegram_user_id)}"
        )
        if data.warnings:
            print(f"  замечания ({len(data.warnings)}):")
            for warning in data.warnings:
                print(f"    - {warning}")
        print(
            "\nбез --database-url сверять не с чем: укажите DSN, чтобы увидеть "
            "расхождения, и добавьте --apply, чтобы записать."
        )
        return

    import asyncpg

    try:
        asyncio.run(
            _run_db(
                args.database_url,
                data,
                apply=args.apply,
                report=report,
                today=today,
            )
        )
    except asyncpg.LockNotAvailableError:
        raise SystemExit(
            f"\nтаблицу держит чужая транзакция дольше {LOCK_TIMEOUT} — ничего не записано.\n"
            "Кто держит: SELECT pid, state, xact_start, query FROM pg_stat_activity\n"
            "  WHERE datname = current_database() AND state LIKE 'idle in transaction%';\n"
            "Завершите её (pg_terminate_backend(pid)) и повторите прогон."
        ) from None


if __name__ == "__main__":
    main()
