"""Актуализация кураторов-преподавателей по книге «Кураторы ИПТИП по фамилиям».

Отличается от `backfill_curators.py` и раскладкой книги, и назначением.
`backfill_curators.py` заводил оргструктуру с нуля из книги, где строка — это
учебная группа, а лист — курс. Здесь книга уже «по фамилиям»: одна строка —
один куратор, а его группы разложены по парам колонок «Кол-во | Группы» для
каждого курса. Кафедры и направления при этом считаются существующими — скрипт
сверяет с ними людей и правит то, что относится к куратору: контакты, ссылку на
личную папку, роль, кафедру и связи куратор↔группа. Из самой оргструктуры он
заводит только учебные группы, которых недостаёт под уже существующим
направлением.

Что делает:

* контакты — телефон и почта из книги заменяют значения того же типа в БД
  (тип, которого в книге нет, не трогается);
* личная папка — `profiles.personal_folder_url`;
* роль «Куратор-преподаватель» (код `curator`) — выдаётся, если её нет;
* кафедра — связь профиля с подразделением, если её нет;
* группы — недостающие связи куратор↔группа создаются, а лишние (есть в БД,
  нет в книге) по умолчанию только показываются в отчёте; снять их можно
  флагом `--prune`;
* сами учебные группы — если группы из книги нет в системе, она заводится по
  направлению, найденному по префиксу шифра. Направление скрипт не создаёт: его
  названия в книге нет.

Отчёт с расхождениями пишется .xlsx-файлом и в dry-run, и при `--apply`.

    python scripts/sync_curators.py --workbook "data/Кураторы_ИПТИП_по_фамилиям.xlsx"
    python scripts/sync_curators.py --workbook "..." --apply
    python scripts/sync_curators.py --workbook "..." --apply --prune
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter

CURATOR_ROLE = "curator"
CONTACT_TYPE_EMAIL = "email"
CONTACT_TYPE_PHONE = "phone"

DEFAULT_REPORT = "curators_sync_report.xlsx"

EDUCATION_LEVEL_BACHELOR = "bachelor"
EDUCATION_LEVEL_MASTER = "master"
EDUCATION_LEVEL_SPECIALIST = "specialist"


# ---------------------------------------------------------------------------
# Нормализация
# ---------------------------------------------------------------------------
def _norm(value: object) -> str:
    if value is None:
        return ""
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


def normalize_kafedra(raw: str) -> str:
    """Ключ сравнения кафедр: «Кафедра НЭ» и «кафедра нэ» — одно подразделение."""
    text = normalize_name(raw)
    text = re.sub(r"^кафедра\s+", "", text)
    return text


def normalize_group(raw: str) -> str:
    return _norm(raw).upper().replace("Ё", "Е")


# Слаг новой учебной группы строится так же, как в users-service и
# `backfill_curators.py`: шифр «ТХБО-01-24» → «thbo-01-24».
_CYRILLIC_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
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


# ---------------------------------------------------------------------------
# Разбор книги
# ---------------------------------------------------------------------------
_COURSE_RE = re.compile(r"(\d+)\s*курс")


@dataclass(frozen=True)
class CourseColumns:
    """Пара колонок одного курса: «Кол-во» и «Группы»."""

    course: int
    education_level: str
    count_col: int
    groups_col: int

    @property
    def label(self) -> str:
        """Возвращает человекочитаемое имя курса для отчёта."""
        suffix = " (маг.)" if self.education_level == EDUCATION_LEVEL_MASTER else ""
        return f"{self.course} курс{suffix}"


@dataclass
class Layout:
    fio_col: int
    position_col: int | None
    kafedra_full_col: int | None
    kafedra_short_col: int | None
    folder_col: int | None
    phone_col: int | None
    email_col: int | None
    courses: list[CourseColumns]
    first_data_row: int


def detect_layout(ws) -> Layout:
    """Находит колонки книги по двухэтажной шапке (строки 1-2 с объединениями)."""
    top = {c: _norm_header(ws.cell(row=1, column=c).value) for c in range(1, ws.max_column + 1)}
    sub = {c: _norm_header(ws.cell(row=2, column=c).value) for c in range(1, ws.max_column + 1)}

    def find(predicate) -> int | None:
        for col in sorted(top):
            if top[col] and predicate(top[col]):
                return col
        return None

    fio_col = find(lambda h: "куратор" in h or "фио" in h)
    if fio_col is None:
        raise SystemExit("в книге не найдена колонка «Куратор» (или «ФИО»)")

    # Пары «Кол-во | Группы» подписаны курсом в объединённой ячейке первой строки:
    # у правой колонки пары верхний заголовок пуст, поэтому берём ближайший слева.
    courses: list[CourseColumns] = []
    pending: dict[tuple[int, str], int] = {}
    for col in sorted(sub):
        if sub[col] not in ("кол-во", "группы"):
            continue
        header = next((top[c] for c in range(col, 0, -1) if top[c]), "")
        match = _COURSE_RE.search(header)
        if not match:
            continue
        course = int(match.group(1))
        level = EDUCATION_LEVEL_MASTER if "маг" in header else EDUCATION_LEVEL_BACHELOR
        key = (course, level)
        if sub[col] == "кол-во":
            pending[key] = col
        elif key in pending:
            courses.append(CourseColumns(course, level, pending.pop(key), col))

    # Ссылка на папку — единственная колонка без заголовка в обоих этажах шапки,
    # в которой лежат http-адреса. Искать её по названию нельзя: его нет.
    folder_col = None
    for col in sorted(top):
        if top[col] or sub[col]:
            continue
        for row in range(3, min(ws.max_row, 40) + 1):
            if _norm(ws.cell(row=row, column=col).value).startswith("http"):
                folder_col = col
                break
        if folder_col is not None:
            break

    return Layout(
        fio_col=fio_col,
        position_col=find(lambda h: "должность" in h),
        kafedra_full_col=find(lambda h: "полное" in h and "кафедр" in h),
        kafedra_short_col=find(lambda h: "коротк" in h and "кафедр" in h),
        folder_col=folder_col,
        phone_col=find(lambda h: "телефон" in h or "мобильн" in h),
        email_col=find(lambda h: "почта" in h or "mail" in h),
        courses=courses,
        first_data_row=3,
    )


@dataclass
class SourceCurator:
    """Один куратор, как он записан в книге."""

    row: int
    full_name: str
    position: str = ""
    kafedra_full: str = ""
    kafedra_short: str = ""
    folder_url: str = ""
    phone: str = ""
    email: str = ""
    # Группа -> курс, в колонке которого она встретилась. Нужен не только для
    # отчёта: если группы нет в системе, из него берутся `course` и
    # `education_level` создаваемой записи.
    groups: dict[str, CourseColumns] = field(default_factory=dict)

    @property
    def kafedra(self) -> str:
        """Возвращает название кафедры, предпочитая полное."""
        return self.kafedra_full or self.kafedra_short


@dataclass
class ParsedWorkbook:
    curators: list[SourceCurator]
    warnings: list[str]


def parse_workbook(path: Path) -> ParsedWorkbook:
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    layout = detect_layout(ws)
    warnings: list[str] = []
    if not layout.courses:
        warnings.append("в шапке не найдено ни одной пары «Кол-во | Группы»")
    if layout.folder_col is None:
        warnings.append("колонка со ссылками на личные папки не найдена")

    by_name: dict[str, SourceCurator] = {}
    order: list[SourceCurator] = []
    group_owners: dict[str, list[str]] = defaultdict(list)

    def cell(row: int, col: int | None) -> str:
        return "" if col is None else _norm(ws.cell(row=row, column=col).value)

    for row in range(layout.first_data_row, ws.max_row + 1):
        full_name = cell(row, layout.fio_col)
        if not full_name:
            continue
        key = normalize_name(full_name)
        curator = by_name.get(key)
        if curator is None:
            curator = SourceCurator(row=row, full_name=full_name)
            by_name[key] = curator
            order.append(curator)
        else:
            warnings.append(
                f"строка {row}: «{full_name}» уже встречался в строке {curator.row} — строки объединены"
            )

        curator.position = cell(row, layout.position_col) or curator.position
        curator.kafedra_full = cell(row, layout.kafedra_full_col) or curator.kafedra_full
        curator.kafedra_short = cell(row, layout.kafedra_short_col) or curator.kafedra_short
        curator.folder_url = cell(row, layout.folder_col) or curator.folder_url
        curator.email = (cell(row, layout.email_col) or curator.email).lower()
        phone = cell(row, layout.phone_col)
        if phone:
            curator.phone = normalize_phone(phone)

        for course in layout.courses:
            raw = ws.cell(row=row, column=course.groups_col).value
            titles = [normalize_group(part) for part in str(raw or "").splitlines()]
            titles = [t for t in titles if t]
            declared = _norm(ws.cell(row=row, column=course.count_col).value)
            if declared.isdigit() and int(declared) != len(titles):
                warnings.append(
                    f"строка {row} ({full_name}), {course.label}: «Кол-во» = {declared}, "
                    f"а перечислено групп {len(titles)}"
                )
            for title in titles:
                curator.groups[title] = course
                if full_name not in group_owners[title]:
                    group_owners[title].append(full_name)

    wb.close()

    for title, owners in sorted(group_owners.items()):
        if len(owners) > 1:
            warnings.append(f"группа {title} указана у нескольких кураторов: {', '.join(owners)}")
    for curator in order:
        if not curator.email:
            warnings.append(f"«{curator.full_name}»: в книге нет почты — сверка только по ФИО")
        if not curator.groups:
            warnings.append(f"«{curator.full_name}»: в книге не указано ни одной группы")

    return ParsedWorkbook(curators=order, warnings=warnings)


# ---------------------------------------------------------------------------
# План изменений
# ---------------------------------------------------------------------------
MATCH_EMAIL = "по почте"
MATCH_NAME = "по ФИО"
MATCH_NEW = "будет создан"
MATCH_BLOCKED = "не сопоставлен"


@dataclass
class NewGroup:
    """Учебная группа, которой нет в системе и которую скрипт создаст."""

    title: str
    direction_id: int
    course: int
    education_level: str


@dataclass
class GroupDeviation:
    curator: str
    title: str
    course: str
    kind: str
    detail: str = ""


@dataclass
class CuratorPlan:
    source: SourceCurator
    profile_id: int | None = None
    matched_by: str = MATCH_NEW
    # Строка, которую нельзя выполнить вслепую: ФИО совпало с несколькими профилями
    # или профиль уже занят другой строкой книги. Такие пропускаются даже с --apply.
    blocked: bool = False
    grant_role: bool = False
    subdivision_id: int | None = None
    subdivision_name: str = ""
    link_subdivision: bool = False
    # (тип контакта, было, стало) — только там, где значения разошлись.
    contact_changes: list[tuple[str, str, str]] = field(default_factory=list)
    folder_before: str = ""
    folder_after: str = ""
    groups_ok: list[str] = field(default_factory=list)
    groups_add: list[str] = field(default_factory=list)
    groups_extra: list[str] = field(default_factory=list)
    # Групп нет в системе, но направление по префиксу шифра есть — создадим их и
    # сразу привяжем к куратору.
    groups_create: list[str] = field(default_factory=list)
    # Нет ни группы, ни направления: имени направления в книге нет, выдумывать его
    # скрипт не станет — такие строки только в отчёт.
    groups_blocked: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def folder_changed(self) -> bool:
        """Сообщает, отличается ли ссылка на папку от сохранённой."""
        return bool(self.folder_after) and self.folder_after != self.folder_before

    @property
    def touched(self) -> bool:
        """Сообщает, есть ли для куратора хоть одно изменение."""
        if self.blocked:
            return False
        return bool(
            self.profile_id is None
            or self.grant_role
            or self.link_subdivision
            or self.contact_changes
            or self.folder_changed
            or self.groups_add
            or self.groups_create
        )


@dataclass
class DbSnapshot:
    role_id: int
    # Ключ нормализации -> id подразделения; и полное имя, и короткое.
    subdivisions: dict[str, tuple[int, str]]
    groups: dict[str, tuple[int, str]]
    # Префикс шифра («ЭФБО») -> id направления. Учебную группу без направления
    # создать нельзя: `study_groups.direction_id` NOT NULL.
    directions: dict[str, int]
    profiles_by_email: dict[str, int]
    profiles_by_name: dict[str, list[int]]
    profile_names: dict[int, str]
    profile_folders: dict[int, str]
    profile_roles: dict[int, set[int]]
    profile_subdivisions: dict[int, set[int]]
    profile_contacts: dict[int, list[tuple[int, str, str]]]
    curator_links: dict[int, set[int]]
    group_curators: dict[int, list[int]]


async def load_snapshot(conn) -> DbSnapshot:
    role_id = await conn.fetchval("SELECT id FROM users.roles WHERE code = $1", CURATOR_ROLE)
    if role_id is None:
        raise SystemExit(
            "роль curator отсутствует — запустите users-service, чтобы прошёл seed ролей"
        )

    subdivisions: dict[str, tuple[int, str]] = {}
    for row in await conn.fetch("SELECT id, name, short_name FROM users.subdivisions"):
        for candidate in (row["name"], row["short_name"]):
            key = normalize_kafedra(candidate or "")
            if key:
                subdivisions.setdefault(key, (row["id"], row["name"]))

    groups = {
        normalize_group(row["title"]): (row["id"], row["title"])
        for row in await conn.fetch("SELECT id, title FROM users.study_groups")
    }

    directions = {
        normalize_group(row["group_prefix"]): row["id"]
        for row in await conn.fetch(
            "SELECT id, group_prefix FROM users.directions WHERE group_prefix <> ''"
        )
    }

    profiles_by_email: dict[str, int] = {}
    for row in await conn.fetch(
        """
        SELECT pc.profile_id, lower(c.value) AS value
        FROM users.profile_contacts pc
        JOIN users.contacts c ON c.id = pc.contact_id
        WHERE c.type = $1
        """,
        CONTACT_TYPE_EMAIL,
    ):
        profiles_by_email.setdefault(row["value"], row["profile_id"])

    profiles_by_name: dict[str, list[int]] = defaultdict(list)
    profile_names: dict[int, str] = {}
    profile_folders: dict[int, str] = {}
    for row in await conn.fetch(
        "SELECT id, full_name, personal_folder_url FROM users.profiles"
    ):
        profiles_by_name[normalize_name(row["full_name"])].append(row["id"])
        profile_names[row["id"]] = row["full_name"]
        profile_folders[row["id"]] = row["personal_folder_url"] or ""

    profile_roles: dict[int, set[int]] = defaultdict(set)
    for row in await conn.fetch("SELECT profile_id, role_id FROM users.profile_roles"):
        profile_roles[row["profile_id"]].add(row["role_id"])

    profile_subdivisions: dict[int, set[int]] = defaultdict(set)
    for row in await conn.fetch(
        "SELECT profile_id, subdivision_id FROM users.profile_subdivisions"
    ):
        profile_subdivisions[row["profile_id"]].add(row["subdivision_id"])

    profile_contacts: dict[int, list[tuple[int, str, str]]] = defaultdict(list)
    for row in await conn.fetch(
        """
        SELECT pc.profile_id, c.id, c.type, c.value
        FROM users.profile_contacts pc
        JOIN users.contacts c ON c.id = pc.contact_id
        """
    ):
        profile_contacts[row["profile_id"]].append((row["id"], row["type"], row["value"]))

    curator_links: dict[int, set[int]] = defaultdict(set)
    group_curators: dict[int, list[int]] = defaultdict(list)
    for row in await conn.fetch("SELECT profile_id, study_group_id FROM users.curator_groups"):
        curator_links[row["profile_id"]].add(row["study_group_id"])
        group_curators[row["study_group_id"]].append(row["profile_id"])

    return DbSnapshot(
        role_id=role_id,
        subdivisions=subdivisions,
        groups=groups,
        directions=directions,
        profiles_by_email=profiles_by_email,
        profiles_by_name=profiles_by_name,
        profile_names=profile_names,
        profile_folders=profile_folders,
        profile_roles=profile_roles,
        profile_subdivisions=profile_subdivisions,
        profile_contacts=profile_contacts,
        curator_links=curator_links,
        group_curators=group_curators,
    )


def build_plan(
    data: ParsedWorkbook, db: DbSnapshot
) -> tuple[list[CuratorPlan], list[GroupDeviation], dict[str, NewGroup]]:
    plans: list[CuratorPlan] = []
    deviations: list[GroupDeviation] = []
    # Профиль не должен достаться двум строкам книги: иначе второй куратор молча
    # затрёт контакты первого.
    claimed: dict[int, str] = {}
    # Группы, которых нет в системе, — общие на весь прогон: если одна и та же
    # группа указана у двух кураторов, создать её нужно один раз.
    to_create: dict[str, NewGroup] = {}

    for source in data.curators:
        plan = CuratorPlan(source=source)
        plan.folder_after = source.folder_url

        profile_id = db.profiles_by_email.get(source.email) if source.email else None
        if profile_id is not None:
            plan.matched_by = MATCH_EMAIL
        else:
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
        if plan.blocked:
            # Ничего не планируем: пока человек не сопоставлен вручную, любое
            # изменение ушло бы не в тот профиль.
            plan.matched_by = MATCH_BLOCKED
            plan.folder_after = ""
            plans.append(plan)
            continue
        if profile_id is not None:
            claimed[profile_id] = source.full_name
            plan.profile_id = profile_id
            plan.folder_before = db.profile_folders.get(profile_id, "")
            plan.grant_role = db.role_id not in db.profile_roles.get(profile_id, set())
            stored = db.profile_names.get(profile_id, "")
            if normalize_name(stored) != normalize_name(source.full_name):
                plan.problems.append(f"в БД ФИО записано как «{stored}»")
        else:
            plan.grant_role = True

        # Кафедра.
        if source.kafedra:
            found = db.subdivisions.get(normalize_kafedra(source.kafedra_full)) or db.subdivisions.get(
                normalize_kafedra(source.kafedra_short)
            )
            if found is None:
                plan.problems.append(f"кафедра «{source.kafedra}» не найдена в БД")
            else:
                plan.subdivision_id, plan.subdivision_name = found
                linked = db.profile_subdivisions.get(plan.profile_id or -1, set())
                plan.link_subdivision = plan.subdivision_id not in linked

        # Контакты: тип, который есть в книге, приводится к её значению.
        stored_contacts = db.profile_contacts.get(plan.profile_id or -1, [])
        for contact_type, wanted in (
            (CONTACT_TYPE_PHONE, source.phone),
            (CONTACT_TYPE_EMAIL, source.email),
        ):
            if not wanted:
                continue
            current = [value for _id, ctype, value in stored_contacts if ctype == contact_type]
            if current == [wanted]:
                continue
            plan.contact_changes.append((contact_type, ", ".join(current), wanted))

        # Группы.
        db_group_ids = db.curator_links.get(plan.profile_id or -1, set())
        wanted_ids: set[int] = set()
        for title, course in sorted(source.groups.items()):
            entry = db.groups.get(title)
            if entry is None:
                prefix = normalize_group(title[:4])
                direction_id = db.directions.get(prefix)
                if direction_id is None:
                    # Направление тоже отсутствует, а его названия в книге нет —
                    # придумывать его скрипт не вправе.
                    plan.groups_blocked.append(title)
                    deviations.append(
                        GroupDeviation(
                            source.full_name,
                            title,
                            course.label,
                            "нет ни группы, ни направления",
                            f"направление с префиксом {prefix} не заведено — "
                            "создайте его, затем повторите прогон",
                        )
                    )
                    continue
                plan.groups_create.append(title)
                to_create[title] = NewGroup(
                    title=title,
                    direction_id=direction_id,
                    course=course.course,
                    education_level=education_level_from_prefix(prefix)
                    or course.education_level,
                )
                deviations.append(
                    GroupDeviation(
                        source.full_name,
                        title,
                        course.label,
                        "нет в системе — группа будет создана",
                        f"направление {prefix}, курс {course.course}",
                    )
                )
                continue
            group_id, stored_title = entry
            wanted_ids.add(group_id)
            if group_id in db_group_ids:
                plan.groups_ok.append(stored_title)
                continue
            plan.groups_add.append(stored_title)
            others = [
                db.profile_names.get(pid, str(pid))
                for pid in db.group_curators.get(group_id, [])
                if pid != plan.profile_id
            ]
            deviations.append(
                GroupDeviation(
                    source.full_name,
                    stored_title,
                    course.label,
                    "нет связи в БД — будет добавлена",
                    f"сейчас куратор в БД: {', '.join(others)}" if others else "куратора в БД нет",
                )
            )
        for group_id in sorted(db_group_ids - wanted_ids):
            title = next((t for _k, (gid, t) in db.groups.items() if gid == group_id), str(group_id))
            plan.groups_extra.append(title)
            deviations.append(
                GroupDeviation(source.full_name, title, "", "есть в БД, но нет в книге")
            )

        plans.append(plan)

    return plans, deviations, to_create


# ---------------------------------------------------------------------------
# Запись в БД
# ---------------------------------------------------------------------------
@dataclass
class Stats:
    profiles_created: int = 0
    roles_granted: int = 0
    subdivision_links: int = 0
    contacts_updated: int = 0
    folders_updated: int = 0
    group_links_added: int = 0
    group_links_removed: int = 0
    groups_created: int = 0
    skipped: int = 0


def _split_name(full_name: str) -> tuple[str, str, str]:
    parts = full_name.split()
    surname = parts[0] if parts else ""
    first = parts[1] if len(parts) > 1 else ""
    patronymic = " ".join(parts[2:])
    return surname, first, patronymic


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
    return created


async def apply_plan(
    conn,
    plans: list[CuratorPlan],
    db: DbSnapshot,
    to_create: dict[str, NewGroup],
    *,
    prune: bool,
) -> Stats:
    stats = Stats()
    # Группы создаются до кураторов: дальше их связи ставятся тем же кодом, что и
    # связи с давно существующими группами.
    stats.groups_created = await _create_groups(conn, db, to_create)
    for plan in plans:
        source = plan.source
        if plan.blocked:
            stats.skipped += 1
            continue

        profile_id = plan.profile_id
        if profile_id is None:
            surname, first_name, patronymic = _split_name(source.full_name)
            profile_id = await conn.fetchval(
                """
                INSERT INTO users.profiles
                    (surname, first_name, patronymic, full_name, personal_folder_url,
                     is_active, created_at, updated_at)
                VALUES ($1, $2, $3, $4, $5, true, now(), now()) RETURNING id
                """,
                surname,
                first_name,
                patronymic,
                source.full_name,
                source.folder_url,
                )
            stats.profiles_created += 1
            plan.profile_id = profile_id
        elif plan.folder_changed:
            await conn.execute(
                "UPDATE users.profiles SET personal_folder_url = $2, updated_at = now() WHERE id = $1",
                profile_id,
                plan.folder_after,
            )
            stats.folders_updated += 1

        if plan.grant_role:
            granted = await conn.fetchval(
                """
                INSERT INTO users.profile_roles (profile_id, role_id) VALUES ($1, $2)
                ON CONFLICT ON CONSTRAINT uq_profile_roles_profile_role DO NOTHING RETURNING id
                """,
                profile_id,
                db.role_id,
            )
            if granted is not None:
                stats.roles_granted += 1

        if plan.subdivision_id is not None and plan.link_subdivision:
            linked = await conn.fetchval(
                """
                INSERT INTO users.profile_subdivisions (profile_id, subdivision_id) VALUES ($1, $2)
                ON CONFLICT ON CONSTRAINT uq_profile_subdivisions_profile_subdivision
                DO NOTHING RETURNING id
                """,
                profile_id,
                plan.subdivision_id,
            )
            if linked is not None:
                stats.subdivision_links += 1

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
            contact_id = await conn.fetchval(
                """
                INSERT INTO users.contacts (type, value, created_at, updated_at)
                VALUES ($1, $2, now(), now()) RETURNING id
                """,
                contact_type,
                after,
            )
            await conn.execute(
                "INSERT INTO users.profile_contacts (profile_id, contact_id) VALUES ($1, $2)",
                profile_id,
                contact_id,
            )
            stats.contacts_updated += 1

        # Только что созданные группы привязываются наравне с существующими:
        # `_create_groups` уже положил их в снимок.
        for title in (*plan.groups_add, *plan.groups_create):
            group_id = db.groups[normalize_group(title)][0]
            linked = await conn.fetchval(
                """
                INSERT INTO users.curator_groups (profile_id, study_group_id) VALUES ($1, $2)
                ON CONFLICT ON CONSTRAINT uq_curator_groups_profile_group DO NOTHING RETURNING id
                """,
                profile_id,
                group_id,
            )
            if linked is not None:
                stats.group_links_added += 1

        if prune:
            for title in plan.groups_extra:
                group_id = db.groups[normalize_group(title)][0]
                removed = await conn.fetchval(
                    """
                    DELETE FROM users.curator_groups
                    WHERE profile_id = $1 AND study_group_id = $2 RETURNING id
                    """,
                    profile_id,
                    group_id,
                )
                if removed is not None:
                    stats.group_links_removed += 1

    return stats


# ---------------------------------------------------------------------------
# Отчёт
# ---------------------------------------------------------------------------
def _autosize(ws, widths: list[int]) -> None:
    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width


def write_report(
    path: Path,
    plans: list[CuratorPlan],
    deviations: list[GroupDeviation],
    warnings: list[str],
    *,
    applied: bool,
    pruned: bool,
) -> None:
    wb = openpyxl.Workbook()

    ws = wb.active
    ws.title = "Кураторы"
    ws.append(
        [
            "Куратор",
            "Сопоставление",
            "Кафедра",
            "Роль",
            "Телефон: было",
            "Телефон: станет",
            "Почта: было",
            "Почта: станет",
            "Папка: было",
            "Папка: станет",
            "Групп совпало",
            "Групп добавить",
            "Лишних связей",
            "Групп создать",
            "Без направления",
            "Замечания",
        ]
    )
    for plan in plans:
        contacts = {ctype: (before, after) for ctype, before, after in plan.contact_changes}
        phone_before, phone_after = contacts.get(CONTACT_TYPE_PHONE, ("", ""))
        email_before, email_after = contacts.get(CONTACT_TYPE_EMAIL, ("", ""))
        ws.append(
            [
                plan.source.full_name,
                plan.matched_by,
                plan.subdivision_name or plan.source.kafedra,
                "—" if plan.blocked else ("выдать" if plan.grant_role else "есть"),
                phone_before,
                phone_after,
                email_before,
                email_after,
                plan.folder_before,
                plan.folder_after if plan.folder_changed else "",
                len(plan.groups_ok),
                ", ".join(plan.groups_add),
                ", ".join(plan.groups_extra),
                ", ".join(plan.groups_create),
                ", ".join(plan.groups_blocked),
                "; ".join(plan.problems),
            ]
        )
    _autosize(ws, [34, 14, 32, 8, 16, 16, 26, 26, 46, 46, 14, 30, 30, 24, 24, 46])
    ws.freeze_panes = "A2"

    ws = wb.create_sheet("Расхождения по группам")
    ws.append(["Куратор", "Группа", "Курс", "Расхождение", "Подробности"])
    for dev in deviations:
        ws.append([dev.curator, dev.title, dev.course, dev.kind, dev.detail])
    _autosize(ws, [34, 16, 16, 32, 52])
    ws.freeze_panes = "A2"

    ws = wb.create_sheet("Замечания")
    ws.append(["Замечание"])
    for warning in warnings:
        ws.append([warning])
    _autosize(ws, [120])

    ws = wb.create_sheet("Сводка")
    changed = [p for p in plans if p.touched]
    rows = [
        ("Режим", "изменения записаны" if applied else "предпросмотр (--apply не задан)"),
        ("Лишние связи с группами", "сняты (--prune)" if pruned else "только показаны"),
        ("Кураторов в книге", len(plans)),
        ("Из них с изменениями", len(changed)),
        ("Не найдены в БД (будут созданы)", sum(1 for p in plans if p.matched_by == MATCH_NEW)),
        ("Сопоставлены по почте", sum(1 for p in plans if p.matched_by == MATCH_EMAIL)),
        ("Сопоставлены по ФИО", sum(1 for p in plans if p.matched_by == MATCH_NAME)),
        ("Не сопоставлены (пропускаются)", sum(1 for p in plans if p.blocked)),
        ("Обновлений контактов", sum(len(p.contact_changes) for p in plans)),
        ("Ссылок на папки", sum(1 for p in plans if p.folder_changed)),
        ("Связей с группами добавить", sum(len(p.groups_add) for p in plans)),
        ("Лишних связей с группами", sum(len(p.groups_extra) for p in plans)),
        ("Групп будет создано", len({t for p in plans for t in p.groups_create})),
        ("Групп без направления (пропуск)", sum(len(p.groups_blocked) for p in plans)),
        ("Замечаний", len(warnings)),
    ]
    for name, value in rows:
        ws.append([name, value])
    _autosize(ws, [40, 44])

    wb.save(path)


def print_summary(plans: list[CuratorPlan], deviations: list[GroupDeviation], warnings: list[str]) -> None:
    print(f"кураторов в книге: {len(plans)}")
    print(f"  сопоставлено по почте:   {sum(1 for p in plans if p.matched_by == MATCH_EMAIL)}")
    print(f"  сопоставлено по ФИО:     {sum(1 for p in plans if p.matched_by == MATCH_NAME)}")
    print(f"  не найдено (создадутся): {sum(1 for p in plans if p.matched_by == MATCH_NEW)}")
    print(f"  не сопоставлено (пропуск): {sum(1 for p in plans if p.blocked)}")
    print(f"  обновлений контактов:    {sum(len(p.contact_changes) for p in plans)}")
    print(f"  ссылок на папки:         {sum(1 for p in plans if p.folder_changed)}")
    print(f"  роль выдать:             {sum(1 for p in plans if p.grant_role)}")
    print(f"  привязок к кафедре:      {sum(1 for p in plans if p.link_subdivision)}")
    print(f"  связей с группами +:     {sum(len(p.groups_add) for p in plans)}")
    print(f"  лишних связей:           {sum(len(p.groups_extra) for p in plans)}")
    print(f"  групп будет создано:     {len({t for p in plans for t in p.groups_create})}")
    print(f"  групп без направления:   {sum(len(p.groups_blocked) for p in plans)}")

    problems = [(p.source.full_name, problem) for p in plans for problem in p.problems]
    if problems:
        print(f"\nтребуют внимания ({len(problems)}):")
        for name, problem in problems:
            print(f"  - {name}: {problem}")
    if deviations:
        print(f"\nрасхождения по группам ({len(deviations)}):")
        for dev in deviations:
            detail = f" ({dev.detail})" if dev.detail else ""
            print(f"  - {dev.curator}: {dev.title} — {dev.kind}{detail}")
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
    prune: bool,
    report: Path | None,
) -> None:
    import asyncpg

    conn = await asyncpg.connect(_asyncpg_dsn(database_url))
    try:
        tx = conn.transaction()
        await tx.start()
        try:
            db = await load_snapshot(conn)
            plans, deviations, to_create = build_plan(data, db)
            print_summary(plans, deviations, data.warnings)
            if apply:
                stats = await apply_plan(conn, plans, db, to_create, prune=prune)
                print("\nзаписано:")
                print(f"  профилей создано:        {stats.profiles_created}")
                print(f"  учебных групп создано:   {stats.groups_created}")
                print(f"  ролей выдано:            {stats.roles_granted}")
                print(f"  привязок к кафедре:      {stats.subdivision_links}")
                print(f"  контактов обновлено:     {stats.contacts_updated}")
                print(f"  ссылок на папки:         {stats.folders_updated}")
                print(f"  связей с группами +:     {stats.group_links_added}")
                print(f"  связей с группами -:     {stats.group_links_removed}")
                print(f"  строк пропущено:         {stats.skipped}")
            if report is not None:
                write_report(
                    report, plans, deviations, data.warnings, applied=apply, pruned=prune
                )
                print(f"\nотчёт: {report}")
            if apply:
                await tx.commit()
                print("Готово, изменения зафиксированы.")
            else:
                await tx.rollback()
                print("\nПредпросмотр (изменения откачены). Для записи добавьте --apply.")
        except Exception:
            await tx.rollback()
            raise
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Актуализация кураторов по книге «Кураторы ИПТИП по фамилиям»"
    )
    parser.add_argument("--workbook", required=True, help="путь к .xlsx с кураторами")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument(
        "--apply", action="store_true", help="записать изменения (по умолчанию предпросмотр)"
    )
    parser.add_argument(
        "--prune",
        action="store_true",
        help="снять связи с группами, которых нет в книге (по умолчанию только показать)",
    )
    parser.add_argument("--report", default=DEFAULT_REPORT, help="куда положить .xlsx-отчёт")
    parser.add_argument("--no-report", action="store_true", help="не писать отчёт")
    args = parser.parse_args()

    workbook_path = Path(args.workbook)
    if not workbook_path.exists():
        parser.error(f"книга не найдена: {workbook_path}")
    report = None if args.no_report else Path(args.report)

    data = parse_workbook(workbook_path)

    if not args.database_url:
        if args.apply:
            parser.error("--apply требует --database-url")
        print(f"разобрано кураторов: {len(data.curators)}")
        total = sum(len(c.groups) for c in data.curators)
        with_folder = sum(1 for c in data.curators if c.folder_url)
        print(f"  связей куратор→группа:   {total}")
        print(f"  со ссылкой на папку:     {with_folder}")
        if data.warnings:
            print(f"  замечания ({len(data.warnings)}):")
            for warning in data.warnings:
                print(f"    - {warning}")
        print(
            "\nбез --database-url сверять не с чем: укажите DSN, чтобы увидеть "
            "расхождения, и добавьте --apply, чтобы записать."
        )
        return

    asyncio.run(
        _run_db(
            args.database_url,
            data,
            apply=args.apply,
            prune=args.prune,
            report=report,
        )
    )


if __name__ == "__main__":
    main()
