"""Atomic import of a merged institute's departments, offerings and students.

Usage:
    python scripts/import_merged_institute.py --workbook "../Обучающиеся (20).xlsx" \
        --database-url "$DATABASE_URL" --report merged_import.xlsx
    python scripts/import_merged_institute.py --workbook "../Обучающиеся (20).xlsx" \
        --database-url "$DATABASE_URL" --report merged_import.xlsx --apply

Without --apply the same transaction is rolled back after planning. Requires the
users-service direction_profiles migration (0029) and the student role seed.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import openpyxl

from import_students import (
    _asyncpg_dsn, _norm, build_plan, load_snapshot, normalize_group,
    normalize_name, normalize_subdivision, parse_workbook,
    slugify, students_missing_from_book, write_report, apply_plan,
)

CODE = re.compile(r"^(\d{2}\.\d{2}\.\d{2})\s+(.+?)(?:\s+\([^)]*\))?$")


def read_offerings(path: Path):
    """Read the six-column export, retaining source rows for student matching."""
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = book.active
        headers = [_norm(value).casefold() for value in next(sheet.values)]
        expected = ["фио", "@edu.mirea.ru", "группа", "выпускающее подр.",
                    "направление подготовки (специальность)", "направленность"]
        if headers[:6] != expected:
            raise ValueError(f"Неожиданные заголовки книги: {headers[:6]}")
        rows = {}
        offerings = {}
        groups = defaultdict(Counter)
        for row_number, row in enumerate(sheet.values, 1):
            if row_number == 1:
                continue
            fio, email, group, department, direction, profile = map(_norm, row[:6])
            if not all((fio, group, department, direction, profile)):
                raise ValueError(f"Неполная строка {row_number}")
            match = CODE.match(direction)
            if not match:
                raise ValueError(f"Строка {row_number}: не распознан код направления: {direction}")
            code, direction_name = match.groups()
            department = re.sub(r"\s*\(Кафедра\)$", "", department, flags=re.I)
            key = (department, code, profile, group[:4].upper())
            offerings[key] = direction_name
            rows[row_number] = (key, group)
            groups[normalize_group(group)][key] += 1
        return rows, offerings, groups
    finally:
        book.close()


async def free_slug(conn, table: str, name: str) -> str:
    base = slugify(name)
    slug = base
    suffix = 1
    while await conn.fetchval(f"SELECT 1 FROM users.{table} WHERE slug = $1", slug):
        suffix += 1
        slug = f"{base}-{suffix}"
    return slug


async def ensure_structure(conn, offerings, groups, *, today: date):
    """Create only absent records; return counts and ambiguous group titles."""
    counts = Counter()
    department_ids = {}
    for department in sorted({key[0] for key in offerings}):
        matches = [row for row in await conn.fetch(
            "SELECT id, name FROM users.subdivisions WHERE type = 'department'"
        ) if normalize_subdivision(row['name']) == normalize_subdivision(department)]
        if len(matches) > 1:
            raise ValueError(f"Кафедра «{department}» неоднозначна в БД")
        if matches:
            department_ids[department] = matches[0]['id']
        else:
            department_ids[department] = await conn.fetchval(
                """INSERT INTO users.subdivisions
                   (name, short_name, slug, type, created_at, updated_at)
                   VALUES ($1, '', $2, 'department', now(), now()) RETURNING id""",
                department, await free_slug(conn, 'subdivisions', department),
            )
            counts['departments'] += 1

    direction_ids = {}
    profile_ids = {}
    for key, direction_name in sorted(offerings.items()):
        department, code, profile_name, prefix = key
        inserted = await conn.execute(
            """INSERT INTO users.catalog_directions (code, name) VALUES ($1, $2)
               ON CONFLICT (code) DO NOTHING""", code, direction_name,
        )
        if inserted == 'INSERT 0 1':
            counts['catalog_directions'] += 1
        profile_matches = [row for row in await conn.fetch(
            "SELECT id, name FROM users.direction_profiles WHERE direction_code = $1", code
        ) if normalize_name(row['name']) == normalize_name(profile_name)]
        if len(profile_matches) > 1:
            raise ValueError(f"Профиль «{profile_name}» ({code}) неоднозначен в БД")
        if profile_matches:
            profile_id = profile_matches[0]['id']
        else:
            profile_id = await conn.fetchval(
                """INSERT INTO users.direction_profiles
                   (direction_code, name, source_id, education_level_id)
                   VALUES ($1, $2, NULL, NULL) RETURNING id""", code, profile_name,
            )
            counts['profiles'] += 1
        profile_ids[key] = profile_id
        department_id = department_ids[department]
        matches = [row for row in await conn.fetch(
            "SELECT id, name, catalog_profile_id FROM users.directions "
            "WHERE subdivision_id = $1 AND code = $2", department_id, code,
        ) if row['catalog_profile_id'] == profile_id or
                   normalize_name(row['name']) == normalize_name(profile_name)]
        if len(matches) > 1:
            raise ValueError(f"Направленность «{profile_name}» ({code}) неоднозначна в БД")
        if matches:
            direction_id = matches[0]['id']
            if matches[0]['catalog_profile_id'] is None:
                await conn.execute(
                    "UPDATE users.directions SET catalog_profile_id = $1, updated_at = now() WHERE id = $2",
                    profile_id, direction_id,
                )
        else:
            direction_id = await conn.fetchval(
                """INSERT INTO users.directions
                   (name, code, catalog_profile_id, group_prefix, subdivision_id,
                    slug, created_at, updated_at)
                   VALUES ($1, $2, $3, $4, $5, $6, now(), now()) RETURNING id""",
                profile_name, code, profile_id, prefix, department_id,
                await free_slug(conn, 'directions', f'{department}-{code}-{profile_name}'),
            )
            counts['offerings'] += 1
        direction_ids[key] = direction_id

    ambiguous = []
    for group, choices in sorted(groups.items()):
        # A group has one direction/profile slot. Use the most frequent offering
        # for its direction, and leave profile unset if source rows disagree.
        chosen = sorted(choices, key=lambda key: (-choices[key], key))[0]
        profile_id = profile_ids[chosen] if len(choices) == 1 else None
        if len(choices) > 1:
            ambiguous.append(group)
        existing = await conn.fetchrow(
            "SELECT id, direction_id, profile_id FROM users.study_groups WHERE upper(title) = $1", group
        )
        if existing:
            # The source is authoritative for this group's offering. A mixed
            # group cannot truthfully carry one profile in the current schema.
            if (existing['direction_id'] != direction_ids[chosen]
                    or existing['profile_id'] != profile_id):
                await conn.execute(
                    """UPDATE users.study_groups SET direction_id = $1, profile_id = $2,
                       updated_at = now() WHERE id = $3""",
                    direction_ids[chosen], profile_id, existing['id'],
                )
                counts['groups_updated'] += 1
            continue
        from import_students import course_from_title, education_level_from_prefix
        level = education_level_from_prefix(group[:4])
        if not level:
            level = {'03': 'bachelor', '04': 'master', '05': 'specialist'}.get(
                chosen[1].split('.')[1], 'bachelor'
            )
        await conn.execute(
            """INSERT INTO users.study_groups
               (title, slug, direction_id, profile_id, course, education_level,
                created_at, updated_at)
               VALUES ($1, $2, $3, $4, $5, $6, now(), now())""",
            group, await free_slug(conn, 'study_groups', group), direction_ids[chosen],
            profile_id, course_from_title(group, today),
            level,
        )
        counts['groups'] += 1
    return counts, ambiguous


async def run(path: Path, database_url: str, report: Path | None, apply: bool,
              *, today: date):
    import asyncpg
    rows, offerings, groups = read_offerings(path)
    data = parse_workbook(path)
    for student in data.students:
        key, _group = rows[student.row]
        student.direction_code = key[1]
        student.direction_name = key[2]
    conn = await asyncpg.connect(_asyncpg_dsn(database_url))
    try:
        tx = conn.transaction()
        await tx.start()
        try:
            await conn.execute("SET LOCAL lock_timeout = '30s'")
            counts, ambiguous = await ensure_structure(conn, offerings, groups, today=today)
            snapshot = await load_snapshot(conn)
            plans, to_create = build_plan(data, snapshot, today=today)
            missing = students_missing_from_book(plans, snapshot)
            print(f"Строк: {len(data.students)}; кафедр: {len({k[0] for k in offerings})}; "
                  f"предложений: {len(offerings)}; групп: {len(groups)}")
            print('Создано:', dict(counts))
            if ambiguous:
                print('Группы с несколькими профилями:', ', '.join(ambiguous))
            blocked = [plan for plan in plans if plan.blocked]
            print('Сопоставлено:', sum(plan.profile_id is not None for plan in plans),
                  'новых:', sum(plan.profile_id is None and not plan.blocked for plan in plans),
                  'пропущено:', len(blocked), 'замечаний:', len(data.warnings))
            if blocked:
                print('Причины пропусков:', dict(Counter(
                    reason for plan in blocked for reason in plan.problems
                )))
            if apply:
                stats = await apply_plan(conn, plans, snapshot, to_create)
                print('Студенческих профилей создано:', stats.profiles_created,
                      'обновлено:', stats.profiles_updated, 'пропущено:', stats.skipped)
            if report:
                write_report(report, plans, to_create, data.warnings,
                             applied=apply, missing=missing)
                print('Отчёт:', report)
            if apply:
                await tx.commit()
            else:
                await tx.rollback()
                print('Предпросмотр: транзакция отменена.')
        except BaseException:
            await tx.rollback()
            raise
    finally:
        await conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workbook', type=Path, required=True)
    parser.add_argument('--database-url', default=os.environ.get('DATABASE_URL', ''))
    parser.add_argument('--database-url-stdin', action='store_true',
                        help='прочитать DSN из стандартного ввода')
    parser.add_argument('--report', type=Path, default=Path('merged_import_report.xlsx'))
    parser.add_argument('--no-report', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--as-of', type=date.fromisoformat, default=date.today())
    args = parser.parse_args()
    if not args.workbook.is_file():
        parser.error('книга не найдена')
    database_url = sys.stdin.readline().strip() if args.database_url_stdin else args.database_url
    if not database_url:
        parser.error('укажите --database-url или DATABASE_URL')
    asyncio.run(run(args.workbook, database_url,
                    None if args.no_report else args.report, args.apply,
                    today=args.as_of))


if __name__ == '__main__':
    main()
