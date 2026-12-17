
from __future__ import annotations

import argparse
import asyncio
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import openpyxl

CURATOR_ROLE = "curator"
SUBDIVISION_TYPE_DEPARTMENT = "department"
CONTACT_TYPE_EMAIL = "email"
CONTACT_TYPE_PHONE = "phone"


EDUCATION_LEVEL_BACHELOR = "bachelor"
EDUCATION_LEVEL_MASTER = "master"
EDUCATION_LEVEL_SPECIALIST = "specialist"

DEFAULT_WORKBOOK = "data/Кураторы_ИПТИП_2026.xlsx"


# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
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


def transliterate(value: str) -> str:
    out: list[str] = []
    for ch in value:
        lower = ch.lower()
        mapped = _CYRILLIC_MAP.get(lower)
        if mapped is None:
            out.append(ch)
        elif ch.isupper():
            out.append(mapped.upper())
        else:
            out.append(mapped)
    return "".join(out)


def slugify(value: str) -> str:
    ascii_value = transliterate(value or "").lower()
    ascii_value = re.sub(r"[^a-z0-9]+", "-", ascii_value)
    return ascii_value.strip("-") or "item"


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
def _norm(value: object) -> str:
    if value is None:
        return ""
    return " ".join(str(value).replace("\xa0", " ").split())


def _norm_header(value: object) -> str:
    return _norm(value).lower()


def _detect_columns(ws) -> dict[str, int]:
    headers = {
        c: _norm_header(ws.cell(row=1, column=c).value)
        for c in range(1, ws.max_column + 1)
    }

    def find(predicate) -> int | None:
        for col, text in headers.items():
            if text and predicate(text):
                return col
        return None

    return {
        "code": find(lambda h: "код" in h),
        "profil": find(lambda h: "профил" in h),
        "kaf_full": find(lambda h: "полное" in h and "кафедр" in h),
        "kaf_short": find(lambda h: "кафедра" in h and "полное" not in h),
        "group": find(lambda h: "группа" in h and "численность" not in h),
        "fio": find(lambda h: "фио" in h),
        "phone": find(lambda h: "телефон" in h or "мобильн" in h),
        "email": find(lambda h: "почта" in h or "mail" in h),
    }


@dataclass
class Subdivision:
    name: str
    slug: str


@dataclass
class Direction:
    prefix: str
    name: str
    subdivision_key: str
    codes: Counter = field(default_factory=Counter)
    slug: str = ""

    @property
    def code(self) -> str:
        """Возвращает нормализованный код."""
        return self.codes.most_common(1)[0][0] if self.codes else ""


@dataclass
class StudyGroup:
    title: str
    prefix: str
    slug: str
    course: int | None = None
    education_level: str = ""


@dataclass
class Curator:
    key: str
    names: list[str] = field(default_factory=list)
    emails: set[str] = field(default_factory=set)
    phones: set[str] = field(default_factory=set)
    subdivision_keys: set[str] = field(default_factory=set)
    group_titles: set[str] = field(default_factory=set)

    @property
    def full_name(self) -> str:
        full = [n for n in self.names if not _is_initials(n)]
        pool = full or self.names
        return max(pool, key=len) if pool else ""


_INITIALS_RE = re.compile(r"[А-Яа-яЁё]\.")


def _is_initials(name: str) -> bool:
    return bool(_INITIALS_RE.search(name))


def _split_name(full_name: str) -> tuple[str, str, str]:
    parts = full_name.split()
    if not parts:
        return "", "", ""
    surname = parts[0]
    rest = " ".join(parts[1:]).strip()
    if not rest:
        return surname, "", ""
    if "." in rest:
        initials = [
            f"{piece.strip()}."
            for piece in rest.replace(" ", "").split(".")
            if piece.strip()
        ]
        first = initials[0] if initials else ""
        patronymic = initials[1] if len(initials) > 1 else ""
        return surname, first, patronymic
    words = rest.split()
    return surname, words[0], " ".join(words[1:])


def _normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits[0] in "78":
        return "+7" + digits[1:]
    if len(digits) == 10:
        return "+7" + digits
    return _norm(raw)


def _canonical_kafedra(raw: str) -> tuple[str, str]:
    name = re.sub(r"\s*\(кафедра\)\s*$", "", _norm(raw), flags=re.IGNORECASE).strip()
    key = name.lower()
    if key == "наноэлектроники":
        name, key = "Кафедра наноэлектроники", "кафедра наноэлектроники"
    if key.startswith("кафедра"):
        display = (
            "Кафедра" + name[len("Кафедра") :]
            if len(name) > len("Кафедра")
            else "Кафедра"
        )
    else:
        display = name[:1].upper() + name[1:] if name else name
    return key, display


def _is_real_kafedra(raw: str) -> bool:
    key, _ = _canonical_kafedra(raw)
    return "кафедр" in key


_SHEET_COURSE_RE = re.compile(r"(\d+)\s*курс", re.IGNORECASE)


def parse_sheet_course(title: str) -> tuple[int | None, str]:
    text = _norm(title)
    match = _SHEET_COURSE_RE.search(text)
    course = int(match.group(1)) if match else None
    level = (
        EDUCATION_LEVEL_MASTER if "маг" in text.lower() else EDUCATION_LEVEL_BACHELOR
    )
    return course, level


def education_level_from_prefix(prefix: str) -> str:
    if len(prefix) >= 3:
        ch = prefix[2].upper()
        if ch == "Б":
            return EDUCATION_LEVEL_BACHELOR
        if ch == "М":
            return EDUCATION_LEVEL_MASTER
        if ch == "С":
            return EDUCATION_LEVEL_SPECIALIST
    return ""


@dataclass
class ParsedWorkbook:
    subdivisions: dict[str, Subdivision]
    directions: dict[str, Direction]
    groups: dict[str, StudyGroup]
    curators: dict[str, Curator]
    rows: int
    warnings: list[str]


def parse_workbook(path: Path) -> ParsedWorkbook:
    wb = openpyxl.load_workbook(path, data_only=True)
    warnings: list[str] = []

    # Pass 1 -- collect rows, and learn кафедра names + short-code aliases.

    records: list[dict[str, str]] = []
    kafedra_display: dict[str, str] = {}
    alias: dict[str, str] = {}

    def register_real(raw: str) -> str:
        key, display = _canonical_kafedra(raw)
        kafedra_display.setdefault(key, display)
        return key

    for ws in wb.worksheets:
        cols = _detect_columns(ws)
        if not cols.get("group"):
            warnings.append(
                f"sheet '{ws.title}': no «Группа» column detected -- skipped"
            )
            continue
        sheet_course, sheet_level = parse_sheet_course(ws.title)
        if sheet_course is None:
            warnings.append(
                f"sheet '{ws.title}': course number not found in sheet name"
            )
        for row in ws.iter_rows(min_row=2, values_only=True):

            def cell(field_name: str) -> str:
                """Записывает значение в ячейку отчёта."""
                col = cols.get(field_name)
                if not col or col > len(row):
                    return ""
                return _norm(row[col - 1])

            title = cell("group")
            if not title:
                continue
            kaf_full, kaf_short = cell("kaf_full"), cell("kaf_short")
            real_key = None
            if kaf_full and _is_real_kafedra(kaf_full):
                real_key = register_real(kaf_full)
            if kaf_short and _is_real_kafedra(kaf_short):
                real_key = real_key or register_real(kaf_short)
            elif kaf_short and real_key:
                alias.setdefault(kaf_short.lower(), real_key)
            prefix = title[:4]
            records.append(
                {
                    "title": title,
                    "prefix": prefix,
                    "profil": cell("profil"),
                    "code": cell("code"),
                    "fio": cell("fio"),
                    "email": cell("email").lower(),
                    "phone": cell("phone"),
                    "kaf_full": kaf_full,
                    "kaf_short": kaf_short,
                    "course": sheet_course,
                    "education_level": education_level_from_prefix(prefix)
                    or sheet_level,
                }
            )
    wb.close()

    def resolve_kafedra(kaf_full: str, kaf_short: str) -> str | None:
        if kaf_full and _is_real_kafedra(kaf_full):
            return _canonical_kafedra(kaf_full)[0]
        if kaf_short and _is_real_kafedra(kaf_short):
            return _canonical_kafedra(kaf_short)[0]
        if kaf_short:
            return alias.get(kaf_short.lower())
        return None

    used_slugs_sub: set[str] = set()
    used_slugs_dir: set[str] = set()
    used_slugs_grp: set[str] = set()

    def _unique(base: str, used: set[str]) -> str:
        candidate = slugify(base)
        unique, suffix = candidate, 1
        while unique in used:
            suffix += 1
            unique = f"{candidate}-{suffix}"
        used.add(unique)
        return unique

    # Subdivisions: one row per real кафедра name (sorted for deterministic slugs).
    subdivisions: dict[str, Subdivision] = {}
    for key in sorted(kafedra_display):
        subdivisions[key] = Subdivision(
            name=kafedra_display[key],
            slug=_unique(kafedra_display[key], used_slugs_sub),
        )

    # Pass 2 -- build directions (1 per prefix), groups, curators with resolved кафедра.
    directions: dict[str, Direction] = {}
    groups: dict[str, StudyGroup] = {}
    curators: dict[str, Curator] = {}
    dir_subdivision_votes: dict[str, Counter] = defaultdict(Counter)

    for rec in records:
        prefix = rec["prefix"]
        sub_key = resolve_kafedra(rec["kaf_full"], rec["kaf_short"])

        direction = directions.get(prefix)
        if direction is None:
            name = rec["profil"] or prefix
            direction = Direction(
                prefix=prefix,
                name=name,
                subdivision_key="",
                slug=_unique(name, used_slugs_dir),
            )
            directions[prefix] = direction
        if rec["code"]:
            direction.codes[rec["code"]] += 1
        if sub_key:
            dir_subdivision_votes[prefix][sub_key] += 1

        grp_key = rec["title"].lower()
        existing_group = groups.get(grp_key)
        if existing_group is None:
            groups[grp_key] = StudyGroup(
                title=rec["title"],
                prefix=prefix,
                slug=_unique(rec["title"], used_slugs_grp),
                course=rec["course"],
                education_level=rec["education_level"],
            )
        elif (
            rec["course"] is not None
            and existing_group.course is not None
            and rec["course"] != existing_group.course
        ):
            # Same cipher on two course sheets (e.g. «2 курс (маг)» copy-pasted from

            warnings.append(
                f"group {rec['title']}: same title on sheets of different courses "
                f"({existing_group.course} and {rec['course']}) -> keeping {existing_group.course}"
            )

        fio, email, phone = rec["fio"], rec["email"], rec["phone"]
        if not fio and not email:
            continue
        cur_key = email or f"name:{fio.lower()}"
        curator = curators.get(cur_key)
        if curator is None:
            curator = Curator(key=cur_key)
            curators[cur_key] = curator
        if fio and fio not in curator.names:
            curator.names.append(fio)
        if email:
            curator.emails.add(email)
        if phone:
            curator.phones.add(_normalize_phone(phone))
        if sub_key:
            curator.subdivision_keys.add(sub_key)
        curator.group_titles.add(rec["title"])

    # Each direction takes the кафедра most of its rows point at.
    for prefix, direction in directions.items():
        votes = dir_subdivision_votes.get(prefix)
        if votes:
            direction.subdivision_key = votes.most_common(1)[0][0]
        else:
            warnings.append(
                f"prefix {prefix} ({direction.name}): кафедра not resolved -- direction skipped"
            )

    rows = len(records)

    for direction in directions.values():
        if len(direction.codes) > 1:
            picked = direction.code
            others = ", ".join(f"{c}×{n}" for c, n in direction.codes.most_common())
            warnings.append(
                f"prefix {direction.prefix} ({direction.name}): conflicting federal codes [{others}] -> using {picked}"
            )
    for curator in curators.values():
        full = [n for n in curator.names if not _is_initials(n)]
        if len({n.lower() for n in full}) > 1:
            warnings.append(
                f"curator {curator.key}: multiple full-name spellings {full} -> using '{curator.full_name}'"
            )
        if len(curator.phones) > 1:
            warnings.append(
                f"curator {curator.key}: multiple phones {sorted(curator.phones)} -> using one"
            )
        if len(curator.subdivision_keys) > 1:
            warnings.append(
                f"curator {curator.key}: linked to multiple кафедры {sorted(curator.subdivision_keys)}"
            )
        if not curator.emails:
            warnings.append(
                f"curator '{curator.full_name}': no e-mail in source -> deduped by name"
            )

    return ParsedWorkbook(subdivisions, directions, groups, curators, rows, warnings)


# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
def _asyncpg_dsn(url: str) -> str:
    scheme, _, rest = url.partition("://")
    return "postgresql://" + rest if "+" in scheme else url


@dataclass
class Stats:
    subdivisions_created: int = 0
    directions_created: int = 0
    groups_created: int = 0
    curators_created: int = 0
    roles_granted: int = 0
    subdivision_links: int = 0
    contacts_created: int = 0
    curator_group_links: int = 0
    existing: int = 0


async def _make_unique_slug_db(conn, table: str, base: str) -> str:
    candidate = slugify(base)
    unique, suffix = candidate, 1
    while await conn.fetchval(f"SELECT 1 FROM users.{table} WHERE slug = $1", unique):
        suffix += 1
        unique = f"{candidate}-{suffix}"
    return unique


async def _apply(conn, data: ParsedWorkbook, log) -> Stats:
    stats = Stats()

    role_id = await conn.fetchval(
        "SELECT id FROM users.roles WHERE code = $1", CURATOR_ROLE
    )
    if role_id is None:
        raise RuntimeError(
            "curator role missing -- start users-service once so roles are seeded"
        )

    sub_ids: dict[str, int] = {}
    for key, sub in data.subdivisions.items():
        existing_id = await conn.fetchval(
            "SELECT id FROM users.subdivisions WHERE slug = $1", sub.slug
        )
        if existing_id is None:
            existing_id = await conn.fetchval(
                """
                INSERT INTO users.subdivisions (name, slug, type, created_at, updated_at)
                VALUES ($1, $2, $3, now(), now()) RETURNING id
                """,
                sub.name,
                sub.slug,
                SUBDIVISION_TYPE_DEPARTMENT,
            )
            stats.subdivisions_created += 1
        else:
            stats.existing += 1
        sub_ids[key] = existing_id

    dir_ids: dict[str, int] = {}
    for prefix, direction in data.directions.items():
        subdivision_id = sub_ids.get(direction.subdivision_key)
        if subdivision_id is None:
            log(f"skip direction {prefix} ({direction.name}): кафедра unresolved")
            continue
        existing_id = await conn.fetchval(
            "SELECT id FROM users.directions WHERE group_prefix = $1", prefix
        )
        if existing_id is None:
            slug = await _make_unique_slug_db(conn, "directions", direction.name)
            existing_id = await conn.fetchval(
                """
                INSERT INTO users.directions (name, code, group_prefix, slug, subdivision_id, created_at, updated_at)
                VALUES ($1, $2, $3, $4, $5, now(), now()) RETURNING id
                """,
                direction.name,
                direction.code,
                prefix,
                slug,
                subdivision_id,
            )
            stats.directions_created += 1
        else:
            stats.existing += 1
        dir_ids[prefix] = existing_id

    group_ids: dict[str, int] = {}
    for key, group in data.groups.items():
        direction_id = dir_ids.get(group.prefix)
        if direction_id is None:
            log(
                f"skip group {group.title}: its direction ({group.prefix}) was not created"
            )
            continue
        existing_id = await conn.fetchval(
            "SELECT id FROM users.study_groups WHERE slug = $1", group.slug
        )
        if existing_id is None:
            existing_id = await conn.fetchval(
                """
                INSERT INTO users.study_groups
                    (title, slug, direction_id, course, education_level, created_at, updated_at)
                VALUES ($1, $2, $3, $4, $5, now(), now()) RETURNING id
                """,
                group.title,
                group.slug,
                direction_id,
                group.course,
                group.education_level,
            )
            stats.groups_created += 1
        else:
            if group.course is not None:
                await conn.execute(
                    """
                    UPDATE users.study_groups
                    SET course = $2, education_level = $3, updated_at = now()
                    WHERE id = $1
                      AND (course IS DISTINCT FROM $2 OR education_level IS DISTINCT FROM $3)
                    """,
                    existing_id,
                    group.course,
                    group.education_level,
                )
            stats.existing += 1
        group_ids[key] = existing_id

    for curator in data.curators.values():
        profile_id = await _find_curator(conn, curator, role_id)
        if profile_id is None:
            surname, first_name, patronymic = _split_name(curator.full_name)
            profile_id = await conn.fetchval(
                """
                INSERT INTO users.profiles
                    (surname, first_name, patronymic, full_name, is_active, created_at, updated_at)
                VALUES ($1, $2, $3, $4, true, now(), now()) RETURNING id
                """,
                surname,
                first_name,
                patronymic,
                curator.full_name,
            )
            stats.curators_created += 1
        else:
            stats.existing += 1

        granted = await conn.fetchval(
            """
            INSERT INTO users.profile_roles (profile_id, role_id)
            VALUES ($1, $2) ON CONFLICT ON CONSTRAINT uq_profile_roles_profile_role DO NOTHING RETURNING id
            """,
            profile_id,
            role_id,
        )
        if granted is not None:
            stats.roles_granted += 1

        for sub_key in curator.subdivision_keys:
            sub_id = sub_ids.get(sub_key)
            if sub_id is None:
                continue
            linked = await conn.fetchval(
                """
                INSERT INTO users.profile_subdivisions (profile_id, subdivision_id)
                VALUES ($1, $2)
                ON CONFLICT ON CONSTRAINT uq_profile_subdivisions_profile_subdivision DO NOTHING RETURNING id
                """,
                profile_id,
                sub_id,
            )
            if linked is not None:
                stats.subdivision_links += 1

        contacts = [(CONTACT_TYPE_EMAIL, e) for e in sorted(curator.emails)]
        contacts += [(CONTACT_TYPE_PHONE, p) for p in sorted(curator.phones)]
        for contact_type, value in contacts:
            if await _contact_exists(conn, profile_id, contact_type, value):
                continue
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
            stats.contacts_created += 1

        for title in curator.group_titles:
            group_id = group_ids.get(title.lower())
            if group_id is None:
                continue
            linked = await conn.fetchval(
                """
                INSERT INTO users.curator_groups (profile_id, study_group_id)
                VALUES ($1, $2)
                ON CONFLICT ON CONSTRAINT uq_curator_groups_profile_group DO NOTHING RETURNING id
                """,
                profile_id,
                group_id,
            )
            if linked is not None:
                stats.curator_group_links += 1

    return stats


async def _find_curator(conn, curator: Curator, role_id: int) -> int | None:
    for email in sorted(curator.emails):
        found = await conn.fetchval(
            """
            SELECT p.id FROM users.profiles p
            JOIN users.profile_contacts pc ON pc.profile_id = p.id
            JOIN users.contacts c ON c.id = pc.contact_id
            WHERE c.type = $1 AND lower(c.value) = $2
            LIMIT 1
            """,
            CONTACT_TYPE_EMAIL,
            email,
        )
        if found is not None:
            return found
    if not curator.emails and curator.full_name:
        return await conn.fetchval(
            """
            SELECT p.id FROM users.profiles p
            JOIN users.profile_roles pr ON pr.profile_id = p.id
            WHERE pr.role_id = $1 AND p.full_name = $2
            LIMIT 1
            """,
            role_id,
            curator.full_name,
        )
    return None


async def _contact_exists(conn, profile_id: int, contact_type: str, value: str) -> bool:
    return bool(
        await conn.fetchval(
            """
            SELECT 1 FROM users.profile_contacts pc
            JOIN users.contacts c ON c.id = pc.contact_id
            WHERE pc.profile_id = $1 AND c.type = $2 AND c.value = $3
            LIMIT 1
            """,
            profile_id,
            contact_type,
            value,
        )
    )


def _print_parse_summary(data: ParsedWorkbook) -> None:
    print(f"parsed {data.rows} rows with a group")
    print(f"  кафедры:      {len(data.subdivisions)}")
    print(f"  направления:  {len(data.directions)} (one per group prefix)")
    print(f"  группы:       {len(data.groups)}")
    course_counts: Counter = Counter()
    for group in data.groups.values():
        course = group.course if group.course is not None else "?"
        suffix = " (маг)" if group.education_level == EDUCATION_LEVEL_MASTER else ""
        course_counts[f"{course} курс{suffix}"] += 1
    if course_counts:
        print("  группы по курсам:")
        for label in sorted(course_counts):
            print(f"    {label}: {course_counts[label]}")
    print(f"  кураторы:     {len(data.curators)} (deduped by e-mail)")
    total_links = sum(len(c.group_titles) for c in data.curators.values())
    print(f"  куратор→группа связей: {total_links}")
    if data.warnings:
        print(f"  warnings ({len(data.warnings)}):")
        for w in data.warnings:
            print(f"    - {w}")


async def _run_db(database_url: str, data: ParsedWorkbook, apply: bool) -> None:
    import asyncpg

    conn = await asyncpg.connect(_asyncpg_dsn(database_url))
    prefix = "APPLY" if apply else "DRY-RUN"

    def log(msg: str) -> None:
        print(f"  [{prefix}] {msg}")

    try:
        tx = conn.transaction()
        await tx.start()
        try:
            stats = await _apply(conn, data, log)
            log(f"кафедры created:            {stats.subdivisions_created}")
            log(f"направления created:        {stats.directions_created}")
            log(f"группы created:             {stats.groups_created}")
            log(f"профили кураторов created:  {stats.curators_created}")
            log(f"роль «Куратор» granted:     {stats.roles_granted}")
            log(f"привязок к кафедре:         {stats.subdivision_links}")
            log(f"контактов создано:          {stats.contacts_created}")
            log(f"куратор→группа связей:      {stats.curator_group_links}")
            log(f"уже существовало (пропущено): {stats.existing}")
            if apply:
                await tx.commit()
                print("Done. Backfill committed.")
            else:
                await tx.rollback()
                print("Dry-run complete (rolled back). Re-run with --apply to commit.")
        except Exception:
            await tx.rollback()
            raise
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Backfill org structure + curators from the Кураторы ИПТИП workbook"
    )
    parser.add_argument(
        "--workbook", default=DEFAULT_WORKBOOK, help="path to the .xlsx workbook"
    )
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument(
        "--apply",
        action="store_true",
        help="commit changes (default: dry-run / parse-only)",
    )
    args = parser.parse_args()

    workbook_path = Path(args.workbook)
    if not workbook_path.exists():
        parser.error(f"workbook not found: {workbook_path}")

    data = parse_workbook(workbook_path)
    _print_parse_summary(data)

    if not args.database_url:
        if args.apply:
            parser.error("--apply requires --database-url")
        print(
            "\nparse-only: no --database-url given, nothing written. "
            "Pass --database-url to dry-run against the DB, add --apply to commit."
        )
        return

    asyncio.run(_run_db(args.database_url, data, args.apply))


if __name__ == "__main__":
    main()
