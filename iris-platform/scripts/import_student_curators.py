"""Назначает кураторов-студентов по книге «Кураторы-студенты».

Куратор-студент — «младший» куратор учебной группы: сам обучающийся, обычно
старшего курса. В системе это роль `student_curator` плюс обычная связь
`curator_groups` — та же, что у куратора-преподавателя. Из области `curated` роль
даёт только просмотр: свои группы и их состав, без рассылок и переписки.

Раскладка книги простейшая: два столбца — «Учебная группа» и «Куратор-студент»,
одна строка на группу. ФИО в ней записано двумя словами («Фамилия Имя») — без
отчества, поэтому профиль ищется по паре «фамилия + имя», а неоднозначные строки
пропускаются, а не угадываются.

Что делает:

* профиль — если куратора-студента в системе нет, заводит его по ФИО из книги.
  Профиль выходит неполным (ни личного номера, ни учебной группы — в книге их
  нет); довозит его `import_students.py`, который найдёт человека по тому же ФИО;
* роль «Куратор-студент» (`student_curator`) — выдаётся, если её нет;
* связь куратор↔группа — недостающая создаётся, лишняя (есть в БД, нет в книге)
  по умолчанию только показывается в отчёте, снимается флагом `--prune`.

Расклад назначений: **1 группа = 1 куратор-преподаватель + 1 куратор-студент**, но
у одного куратора групп бывает несколько. Поэтому профиль заводится **на человека,
а не на строку**: две строки с одним ФИО дают один профиль и две связи. Если у
группы в БД уже числится другой куратор-студент, это видно в отчёте — снимет
старую связь только `--prune`.

Чем отличается от `sync_curators.py`:

* учебных групп не создаёт — книга описывает только назначения, а названия
  направления в ней нет;
* трогает исключительно свои связи. При `--prune` снимаются лишние связи только у
  профилей с ролью `student_curator`; кураторы-преподаватели остаются как есть.

Отчёт с расхождениями пишется .xlsx-файлом и в dry-run, и при `--apply`.

    python scripts/import_student_curators.py --workbook "data/Кураторы_студенты_2026.xlsx"
    python scripts/import_student_curators.py --workbook "..." --apply
    python scripts/import_student_curators.py --workbook "..." --apply --prune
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

STUDENT_CURATOR_ROLE = "student_curator"

DEFAULT_REPORT = "student_curators_report.xlsx"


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


def normalize_group(raw: str) -> str:
    return _norm(raw).upper().replace("Ё", "Е")


def name_key(value: str) -> str:
    """Ключ «фамилия + имя»: в книге отчества нет, а в БД оно есть.

    Сравнивать полные ФИО нельзя — не совпадёт ни одна строка. Поэтому от обеих
    сторон берутся первые два слова: этого хватает, а на однофамильцах с тем же
    именем скрипт честно останавливается и просит развести их вручную.
    """
    parts = normalize_name(value).split()
    return " ".join(parts[:2])


# В книге встречается «Фамилия Имя (ДругаяФамилия)» — вторая фамилия человека
# (девичья, до или после смены). Скобки дают второй ключ поиска, а не мусор.
_ALIAS_RE = re.compile(r"^(?P<main>[^(]+?)\s*\((?P<alias>[^)]+)\)\s*$")


def name_keys(raw: str) -> list[str]:
    """Возвращает ключи поиска: основной и, если в скобках вторая фамилия, второй."""
    value = _norm(raw)
    match = _ALIAS_RE.match(value)
    if match is None:
        return [name_key(value)]
    main = _norm(match.group("main"))
    alias = _norm(match.group("alias"))
    keys = [name_key(main)]
    # «Бараникови Георгий (Иващенко)» — то же имя с другой фамилией.
    first_name = main.split()[1] if len(main.split()) > 1 else ""
    if alias and first_name:
        keys.append(name_key(f"{alias} {first_name}"))
    elif alias:
        keys.append(name_key(alias))
    return list(dict.fromkeys(k for k in keys if k))


# ---------------------------------------------------------------------------
# Разбор книги
# ---------------------------------------------------------------------------
@dataclass
class Layout:
    group_col: int
    curator_col: int
    first_data_row: int


def detect_layout(ws) -> Layout:
    """Находит колонки по однострочной шапке: «Учебная группа» и «Куратор-студент»."""
    header = {
        col: _norm_header(ws.cell(row=1, column=col).value)
        for col in range(1, ws.max_column + 1)
    }

    def find(predicate) -> int | None:
        for col in sorted(header):
            if header[col] and predicate(header[col]):
                return col
        return None

    group_col = find(lambda h: "групп" in h)
    curator_col = find(lambda h: "куратор" in h)
    if group_col is None:
        raise SystemExit("в книге не найдена колонка «Учебная группа»")
    if curator_col is None:
        raise SystemExit("в книге не найдена колонка «Куратор-студент»")
    return Layout(group_col=group_col, curator_col=curator_col, first_data_row=2)


@dataclass
class SourceRow:
    """Одна строка книги: группа и назначенный ей куратор-студент."""

    row: int
    group: str
    full_name: str

    @property
    def keys(self) -> list[str]:
        return name_keys(self.full_name)

    @property
    def display_name(self) -> str:
        """ФИО для нового профиля — без скобок со второй фамилией.

        Скобки в книге помечают альтернативную фамилию человека, а не часть его
        имени: искать по ней надо, писать её в `profiles.full_name` — нет.
        """
        match = _ALIAS_RE.match(_norm(self.full_name))
        return _norm(match.group("main")) if match else _norm(self.full_name)


@dataclass
class ParsedWorkbook:
    rows: list[SourceRow]
    # Группы без куратора — не ошибка книги, а «ещё не назначен». В план они не
    # попадают, но в сводке видны: по ним понятно, что осталось добрать.
    groups_without_curator: list[str]
    warnings: list[str]


def parse_workbook(path: Path) -> ParsedWorkbook:
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    layout = detect_layout(ws)
    rows: list[SourceRow] = []
    empty: list[str] = []
    warnings: list[str] = []
    seen_groups: dict[str, int] = {}

    for row in range(layout.first_data_row, ws.max_row + 1):
        group = normalize_group(_norm(ws.cell(row=row, column=layout.group_col).value))
        full_name = _norm(ws.cell(row=row, column=layout.curator_col).value)
        if not group and not full_name:
            continue
        if not group:
            warnings.append(f"строка {row}: указан куратор «{full_name}» без группы")
            continue
        if group in seen_groups:
            warnings.append(
                f"строка {row}: группа {group} уже встречалась в строке {seen_groups[group]}"
            )
        seen_groups[group] = row
        if not full_name:
            empty.append(group)
            continue
        if len(_norm(full_name).split()) < 2:
            warnings.append(
                f"строка {row} ({group}): «{full_name}» — в ФИО меньше двух слов, "
                "сопоставить не по чему"
            )
            continue
        rows.append(SourceRow(row=row, group=group, full_name=full_name))

    wb.close()

    by_person: dict[str, list[str]] = defaultdict(list)
    for entry in rows:
        by_person[entry.keys[0]].append(entry.group)
    for key, groups in sorted(by_person.items()):
        if len(groups) > 1:
            name = next(e.full_name for e in rows if e.keys[0] == key)
            warnings.append(
                f"«{name}» курирует несколько групп: {', '.join(sorted(groups))}"
            )

    return ParsedWorkbook(rows=rows, groups_without_curator=empty, warnings=warnings)


# ---------------------------------------------------------------------------
# План изменений
# ---------------------------------------------------------------------------
MATCH_FOUND = "найден"
MATCH_ALIAS = "найден по второй фамилии"
MATCH_NEW = "будет создан"
MATCH_AMBIGUOUS = "неоднозначно"
MATCH_NO_GROUP = "группы нет в системе"


@dataclass
class RowPlan:
    source: SourceRow
    profile_id: int | None = None
    profile_name: str = ""
    profile_group: str = ""
    group_id: int | None = None
    matched_by: str = MATCH_NEW
    # Профиля в системе нет — заведём по ФИО из книги. Ключ дедупликации общий на
    # все строки одного человека: у куратора бывает несколько групп, а профиль у
    # него один.
    create_profile: bool = False
    person_key: str = ""
    grant_role: bool = False
    link_group: bool = False
    # Строка, которую нельзя выполнить вслепую: группы нет либо подходящих
    # профилей несколько. Такие пропускаются даже с --apply.
    blocked: bool = True
    problems: list[str] = field(default_factory=list)

    @property
    def touched(self) -> bool:
        return not self.blocked and (
            self.create_profile or self.grant_role or self.link_group
        )

    @property
    def claim_key(self) -> object:
        """Ключ «это один и тот же человек» — общий у всех его строк книги.

        У найденного это id профиля, у заводимого — нормализованное ФИО: id ему
        выдаст только запись в БД, а сводить строки надо уже на этапе плана.
        """
        return self.profile_id if self.profile_id is not None else self.person_key


@dataclass
class ExtraLink:
    """Связь куратор-студент↔группа, которой нет в книге."""

    profile_id: int
    profile_name: str
    group_id: int
    group_title: str


@dataclass
class DbSnapshot:
    role_id: int
    groups: dict[str, tuple[int, str]]
    # Ключ «фамилия имя» -> профили. Отчества в книге нет, поэтому ключ короткий,
    # а разрешение неоднозначностей — ниже, в build_plan.
    profiles_by_name: dict[str, list[int]]
    profile_names: dict[int, str]
    profile_group_ids: dict[int, int | None]
    profile_roles: dict[int, set[int]]
    curator_links: dict[int, set[int]]
    # Связи людей, у которых уже есть роль куратора-студента: только их и вправе
    # снимать --prune.
    student_curator_ids: set[int]
    # Группа -> её кураторы-студенты в БД. Нужно для правила «1 группа = 1
    # куратор-студент»: если в книге у группы другой человек, это надо показать.
    group_student_curators: dict[int, list[int]]


async def load_snapshot(conn) -> DbSnapshot:
    role_id = await conn.fetchval(
        "SELECT id FROM users.roles WHERE code = $1", STUDENT_CURATOR_ROLE
    )
    if role_id is None:
        raise SystemExit(
            f"роль {STUDENT_CURATOR_ROLE} отсутствует — накатите миграцию "
            "0019_student_curator_role (или запустите users-service, чтобы прошёл "
            "seed ролей)"
        )

    groups = {
        normalize_group(row["title"]): (row["id"], row["title"])
        for row in await conn.fetch("SELECT id, title FROM users.study_groups")
    }

    profiles_by_name: dict[str, list[int]] = defaultdict(list)
    profile_names: dict[int, str] = {}
    profile_group_ids: dict[int, int | None] = {}
    for row in await conn.fetch(
        "SELECT id, full_name, study_group_id FROM users.profiles WHERE is_active"
    ):
        profiles_by_name[name_key(row["full_name"])].append(row["id"])
        profile_names[row["id"]] = row["full_name"]
        profile_group_ids[row["id"]] = row["study_group_id"]

    profile_roles: dict[int, set[int]] = defaultdict(set)
    student_curator_ids: set[int] = set()
    for row in await conn.fetch("SELECT profile_id, role_id FROM users.profile_roles"):
        profile_roles[row["profile_id"]].add(row["role_id"])
        if row["role_id"] == role_id:
            student_curator_ids.add(row["profile_id"])

    curator_links: dict[int, set[int]] = defaultdict(set)
    group_student_curators: dict[int, list[int]] = defaultdict(list)
    for row in await conn.fetch(
        "SELECT profile_id, study_group_id FROM users.curator_groups"
    ):
        curator_links[row["profile_id"]].add(row["study_group_id"])
        if row["profile_id"] in student_curator_ids:
            group_student_curators[row["study_group_id"]].append(row["profile_id"])

    return DbSnapshot(
        role_id=role_id,
        groups=groups,
        profiles_by_name=profiles_by_name,
        profile_names=profile_names,
        profile_group_ids=profile_group_ids,
        profile_roles=profile_roles,
        curator_links=curator_links,
        student_curator_ids=student_curator_ids,
        group_student_curators=group_student_curators,
    )


def _narrow(candidates: list[int], db: DbSnapshot, group_id: int | None) -> list[int]:
    """Сужает однофамильцев по признакам куратора-студента.

    Сначала — только обучающиеся (у профиля есть учебная группа): куратор-студент
    сам учится, а однофамилец-сотрудник им быть не может. Затем отбрасываются
    студенты самой курируемой группы: куратор приходит со старшего курса, а не из
    той же группы, которую ведёт.
    """
    students = [pid for pid in candidates if db.profile_group_ids.get(pid) is not None]
    narrowed = students or candidates
    if group_id is not None and len(narrowed) > 1:
        outside = [pid for pid in narrowed if db.profile_group_ids.get(pid) != group_id]
        if outside:
            narrowed = outside
    return narrowed


def _describe(pid: int, db: DbSnapshot) -> str:
    group_id = db.profile_group_ids.get(pid)
    title = ""
    if group_id is not None:
        title = next(
            (t for _key, (gid, t) in db.groups.items() if gid == group_id), str(group_id)
        )
    return f"#{pid} {db.profile_names.get(pid, '')}" + (f" ({title})" if title else "")


def _resolve_profile(plan: RowPlan, db: DbSnapshot, group_id: int | None) -> int | None:
    """Ищет профиль куратора-студента.

    Возвращает id найденного профиля либо `None`. `None` означает две разные
    вещи, и различает их `plan.matched_by`: `MATCH_NEW` — человека в системе нет
    и его надо завести, `MATCH_AMBIGUOUS` — подходящих профилей несколько, и
    тогда строка пропускается. Заводить третьего однофамильца скрипт не станет.
    """
    for index, key in enumerate(plan.source.keys):
        candidates = db.profiles_by_name.get(key, [])
        if not candidates:
            continue
        narrowed = _narrow(candidates, db, group_id)
        if len(narrowed) == 1:
            plan.matched_by = MATCH_FOUND if index == 0 else MATCH_ALIAS
            return narrowed[0]
        plan.matched_by = MATCH_AMBIGUOUS
        plan.problems.append(
            "в БД несколько подходящих профилей: "
            + "; ".join(_describe(pid, db) for pid in narrowed)
            + " — сопоставьте вручную"
        )
        return None
    plan.matched_by = MATCH_NEW
    return None


def build_plan(
    data: ParsedWorkbook, db: DbSnapshot
) -> tuple[list[RowPlan], list[ExtraLink]]:
    plans: list[RowPlan] = []
    # Один человек — один профиль, даже если групп у него несколько: ключ здесь
    # общий на все его строки. Для найденных ключ — id профиля, для заводимых —
    # нормализованное «фамилия имя», по которому их и сведёт apply_plan.
    claimed: dict[object, list[str]] = defaultdict(list)

    for source in data.rows:
        plan = RowPlan(source=source, person_key=source.keys[0])
        entry = db.groups.get(source.group)
        if entry is None:
            plan.matched_by = MATCH_NO_GROUP
            plan.problems.append(
                f"учебной группы {source.group} нет в системе — заведите её и повторите прогон"
            )
            plans.append(plan)
            continue
        plan.group_id, _title = entry

        profile_id = _resolve_profile(plan, db, plan.group_id)
        if profile_id is None and plan.matched_by == MATCH_AMBIGUOUS:
            plans.append(plan)
            continue

        plan.blocked = False
        if profile_id is None:
            # Человека в системе нет: заводим профиль по ФИО из книги. Учебной
            # группы и личного номера у него не будет — их в книге нет; довезёт
            # `import_students.py`, он сопоставит по тому же ФИО.
            plan.create_profile = True
            plan.profile_name = source.display_name
            plan.grant_role = True
            plan.link_group = True
        else:
            plan.profile_id = profile_id
            plan.profile_name = db.profile_names.get(profile_id, "")
            own_group_id = db.profile_group_ids.get(profile_id)
            if own_group_id is not None:
                plan.profile_group = next(
                    (t for _k, (gid, t) in db.groups.items() if gid == own_group_id), ""
                )
            else:
                plan.problems.append(
                    "у профиля нет учебной группы — возможно, это не студент"
                )
            plan.grant_role = db.role_id not in db.profile_roles.get(profile_id, set())
            plan.link_group = plan.group_id not in db.curator_links.get(
                profile_id, set()
            )

        # 1 группа = 1 куратор-студент: если в БД у группы значится кто-то другой,
        # книга его заменяет — но снимет старую связь только --prune.
        others = [
            pid
            for pid in db.group_student_curators.get(plan.group_id, [])
            if pid != profile_id
        ]
        if others:
            plan.problems.append(
                "у группы уже есть куратор-студент: "
                + "; ".join(_describe(pid, db) for pid in others)
                + " — старая связь снимется только с --prune"
            )

        claimed[plan.claim_key].append(source.group)
        plans.append(plan)

    for key, groups in claimed.items():
        if len(groups) <= 1:
            continue
        for plan in plans:
            if not plan.blocked and plan.claim_key == key:
                plan.problems.append(
                    "этот же человек назначен на группы "
                    + ", ".join(sorted(groups))
                    + " — связи будут созданы все, профиль остаётся один; сверьте, "
                    "что это не однофамильцы"
                )

    # Лишние связи считаются только у тех, кто уже числится куратором-студентом:
    # связи кураторов-преподавателей этой книге не принадлежат.
    wanted: dict[int, set[int]] = defaultdict(set)
    for plan in plans:
        if plan.profile_id is not None and plan.group_id is not None:
            wanted[plan.profile_id].add(plan.group_id)

    extra: list[ExtraLink] = []
    for profile_id in sorted(db.student_curator_ids):
        for group_id in sorted(db.curator_links.get(profile_id, set()) - wanted[profile_id]):
            title = next(
                (t for _k, (gid, t) in db.groups.items() if gid == group_id), str(group_id)
            )
            extra.append(
                ExtraLink(
                    profile_id=profile_id,
                    profile_name=db.profile_names.get(profile_id, ""),
                    group_id=group_id,
                    group_title=title,
                )
            )

    return plans, extra


# ---------------------------------------------------------------------------
# Запись в БД
# ---------------------------------------------------------------------------
@dataclass
class Stats:
    profiles_created: int = 0
    roles_granted: int = 0
    group_links_added: int = 0
    group_links_removed: int = 0
    skipped: int = 0


def _split_name(full_name: str) -> tuple[str, str, str]:
    parts = full_name.split()
    surname = parts[0] if parts else ""
    first = parts[1] if len(parts) > 1 else ""
    patronymic = " ".join(parts[2:])
    return surname, first, patronymic


async def _create_profile(conn, full_name: str) -> int:
    """Заводит профиль куратора-студента по одному ФИО.

    Больше в книге ничего нет: ни личного номера, ни учебной группы, ни даты
    рождения. Профиль намеренно остаётся неполным — доводит его
    `import_students.py`, который найдёт этого человека по тому же ФИО.
    """
    surname, first_name, patronymic = _split_name(full_name)
    return await conn.fetchval(
        """
        INSERT INTO users.profiles
            (surname, first_name, patronymic, full_name, is_active, created_at, updated_at)
        VALUES ($1, $2, $3, $4, true, now(), now()) RETURNING id
        """,
        surname,
        first_name,
        patronymic,
        full_name,
    )


async def apply_plan(
    conn, plans: list[RowPlan], db: DbSnapshot, extra: list[ExtraLink], *, prune: bool
) -> Stats:
    stats = Stats()
    # Профиль на человека, а не на строку: у куратора бывает несколько групп, и
    # второй его строке достаётся тот же id, что и первой.
    created: dict[str, int] = {}
    for plan in plans:
        if plan.blocked or plan.group_id is None:
            stats.skipped += 1
            continue
        if plan.create_profile:
            profile_id = created.get(plan.person_key)
            if profile_id is None:
                profile_id = await _create_profile(conn, plan.profile_name)
                created[plan.person_key] = profile_id
                stats.profiles_created += 1
            plan.profile_id = profile_id
        if plan.profile_id is None:
            stats.skipped += 1
            continue
        if plan.grant_role:
            granted = await conn.fetchval(
                """
                INSERT INTO users.profile_roles (profile_id, role_id) VALUES ($1, $2)
                ON CONFLICT ON CONSTRAINT uq_profile_roles_profile_role
                DO NOTHING RETURNING id
                """,
                plan.profile_id,
                db.role_id,
            )
            if granted is not None:
                stats.roles_granted += 1
        if plan.link_group:
            linked = await conn.fetchval(
                """
                INSERT INTO users.curator_groups (profile_id, study_group_id)
                VALUES ($1, $2)
                ON CONFLICT ON CONSTRAINT uq_curator_groups_profile_group
                DO NOTHING RETURNING id
                """,
                plan.profile_id,
                plan.group_id,
            )
            if linked is not None:
                stats.group_links_added += 1

    if prune:
        for link in extra:
            removed = await conn.fetchval(
                """
                DELETE FROM users.curator_groups
                WHERE profile_id = $1 AND study_group_id = $2 RETURNING id
                """,
                link.profile_id,
                link.group_id,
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
    plans: list[RowPlan],
    extra: list[ExtraLink],
    data: ParsedWorkbook,
    *,
    applied: bool,
    pruned: bool,
) -> None:
    wb = openpyxl.Workbook()

    ws = wb.active
    ws.title = "Назначения"
    ws.append(
        [
            "Группа",
            "Куратор-студент (книга)",
            "Сопоставление",
            "Профиль",
            "Своя группа",
            "Роль",
            "Связь с группой",
            "Замечания",
        ]
    )
    for plan in plans:
        ws.append(
            [
                plan.source.group,
                plan.source.full_name,
                plan.matched_by,
                (
                    f"будет создан: {plan.profile_name}"
                    if plan.create_profile
                    else plan.profile_name
                ),
                plan.profile_group,
                "—" if plan.blocked else ("выдать" if plan.grant_role else "есть"),
                "—" if plan.blocked else ("добавить" if plan.link_group else "есть"),
                "; ".join(plan.problems),
            ]
        )
    _autosize(ws, [16, 34, 26, 40, 16, 10, 16, 70])
    ws.freeze_panes = "A2"

    ws = wb.create_sheet("Лишние связи")
    ws.append(["Куратор-студент", "Группа", "Что будет"])
    for link in extra:
        ws.append(
            [
                link.profile_name,
                link.group_title,
                "снята (--prune)" if pruned else "только показана",
            ]
        )
    _autosize(ws, [34, 16, 24])
    ws.freeze_panes = "A2"

    ws = wb.create_sheet("Группы без куратора")
    ws.append(["Группа"])
    for group in data.groups_without_curator:
        ws.append([group])
    _autosize(ws, [24])

    ws = wb.create_sheet("Замечания")
    ws.append(["Замечание"])
    for warning in data.warnings:
        ws.append([warning])
    _autosize(ws, [120])

    ws = wb.create_sheet("Сводка")
    rows = [
        ("Режим", "изменения записаны" if applied else "предпросмотр (--apply не задан)"),
        ("Лишние связи", "сняты (--prune)" if pruned else "только показаны"),
        ("Строк в книге с куратором", len(plans)),
        ("Групп без куратора", len(data.groups_without_curator)),
        ("Сопоставлено", sum(1 for p in plans if not p.blocked)),
        ("Из них по второй фамилии", sum(1 for p in plans if p.matched_by == MATCH_ALIAS)),
        ("Профилей будет создано", len({p.person_key for p in plans if p.create_profile})),
        ("Строк с новым профилем", sum(1 for p in plans if p.create_profile)),
        ("Неоднозначно (пропуск)", sum(1 for p in plans if p.matched_by == MATCH_AMBIGUOUS)),
        ("Групп нет в системе (пропуск)", sum(1 for p in plans if p.matched_by == MATCH_NO_GROUP)),
        ("Ролей выдать", sum(1 for p in plans if p.grant_role)),
        ("Связей добавить", sum(1 for p in plans if p.link_group)),
        ("Лишних связей", len(extra)),
        ("Замечаний к книге", len(data.warnings)),
    ]
    for name, value in rows:
        ws.append([name, value])
    _autosize(ws, [34, 44])

    wb.save(path)


def print_summary(
    plans: list[RowPlan], extra: list[ExtraLink], data: ParsedWorkbook
) -> None:
    print(f"строк в книге с куратором: {len(plans)}")
    print(f"  сопоставлено:            {sum(1 for p in plans if not p.blocked)}")
    print(f"  по второй фамилии:       {sum(1 for p in plans if p.matched_by == MATCH_ALIAS)}")
    print(f"  профилей создать:        {len({p.person_key for p in plans if p.create_profile})}")
    print(f"  неоднозначно (пропуск):  {sum(1 for p in plans if p.matched_by == MATCH_AMBIGUOUS)}")
    print(f"  групп нет (пропуск):     {sum(1 for p in plans if p.matched_by == MATCH_NO_GROUP)}")
    print(f"  роль выдать:             {sum(1 for p in plans if p.grant_role)}")
    print(f"  связей с группами +:     {sum(1 for p in plans if p.link_group)}")
    print(f"  лишних связей:           {len(extra)}")
    print(f"  групп без куратора:      {len(data.groups_without_curator)}")

    problems = [
        (plan.source.group, plan.source.full_name, problem)
        for plan in plans
        for problem in plan.problems
    ]
    if problems:
        print(f"\nтребуют внимания ({len(problems)}):")
        for group, name, problem in problems:
            print(f"  - {group}, {name}: {problem}")
    if extra:
        print(f"\nлишние связи ({len(extra)}):")
        for link in extra:
            print(f"  - {link.profile_name}: {link.group_title}")
    if data.warnings:
        print(f"\nзамечания к книге ({len(data.warnings)}):")
        for warning in data.warnings:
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
            plans, extra = build_plan(data, db)
            print_summary(plans, extra, data)
            if apply:
                stats = await apply_plan(conn, plans, db, extra, prune=prune)
                print("\nзаписано:")
                print(f"  профилей создано:        {stats.profiles_created}")
                print(f"  ролей выдано:            {stats.roles_granted}")
                print(f"  связей с группами +:     {stats.group_links_added}")
                print(f"  связей с группами -:     {stats.group_links_removed}")
                print(f"  строк пропущено:         {stats.skipped}")
            if report is not None:
                write_report(
                    report, plans, extra, data, applied=apply, pruned=prune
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
        description="Назначение кураторов-студентов по книге «Кураторы-студенты»"
    )
    parser.add_argument(
        "--workbook", required=True, help="путь к .xlsx с кураторами-студентами"
    )
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument(
        "--apply",
        action="store_true",
        help="записать изменения (по умолчанию предпросмотр)",
    )
    parser.add_argument(
        "--prune",
        action="store_true",
        help="снять связи кураторов-студентов, которых нет в книге "
        "(по умолчанию только показать)",
    )
    parser.add_argument(
        "--report", default=DEFAULT_REPORT, help="куда положить .xlsx-отчёт"
    )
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
        print(f"разобрано назначений: {len(data.rows)}")
        print(f"  групп без куратора:      {len(data.groups_without_curator)}")
        people = {row.keys[0] for row in data.rows}
        print(f"  кураторов-студентов:     {len(people)}")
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
