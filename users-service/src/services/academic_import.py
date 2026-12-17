"""Strict first-sheet academic import. Does not create or change person identities."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timezone
from io import BytesIO
import hashlib
import math
import re
import unicodedata
from zoneinfo import ZoneInfo
from zipfile import ZipFile

from openpyxl import load_workbook
from sqlalchemy import select, delete, text
from src.config import get_settings
from src.db.models import AcademicGroupReport, AcademicStudentMetric, Profile, ProfileAlias, BroadcastEnrollment, StudyGroup

FILE_RE = re.compile(r'^(\d{8})\s+(.+)\.xlsx$', re.I)
HEADERS = ('№', 'ФИО', 'Группа', 'Средняя посещаемость по всем дисциплинам, %',
    'Средний балл за посещения по дисциплинам (Макс. 30)',
    'Средний общий балл по дисциплинам (Макс. 120)')


def norm(value):
    return ' '.join(unicodedata.normalize('NFC', str(value or '')).split()).casefold().replace('ё', 'е')


def file_identity(name):
    match = FILE_RE.fullmatch(name)
    if not match or '/' in name or '\\' in name:
        raise ValueError('Expected dated group XLSX filename')
    return datetime.strptime(match[1], '%Y%m%d').date(), match[2].strip()


def numeric(value, *, percent=False):
    if value is None or (isinstance(value, str) and norm(value) in ('', '-', '—', '–', 'нет', 'nan', 'none', 'null')):
        return None
    if isinstance(value, bool):
        raise ValueError('Boolean metric')
    if isinstance(value, str):
        value = value.strip().replace('\u00a0','').replace(' ','').replace(',', '.')
        if percent: value = value.rstrip('%')
    try: result = float(value)
    except (ValueError, TypeError): raise ValueError('Invalid academic metric') from None
    if not math.isfinite(result) or result < 0 or (percent and result > 100):
        raise ValueError('Out-of-range academic metric')
    return result


def parse_workbook(data: bytes, source_name: str, expected_group: str | None = None):
    report_date, group_name = file_identity(source_name)
    if expected_group is not None and norm(group_name) != norm(expected_group):
        raise ValueError('Filename group mismatch')
    if len(data) > 8 * 1024 * 1024: raise ValueError('Report too large')
    with ZipFile(BytesIO(data)) as archive:
        if sum(x.file_size for x in archive.infolist()) > 64 * 1024 * 1024:
            raise ValueError('Expanded report too large')
    workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
    try:
        sheet = workbook.worksheets[0]
        # OnlyOffice can omit <dimension>; do not force an unbounded dimension scan.
        if (sheet.max_row is not None and sheet.max_row > 2000) or (sheet.max_column is not None and sheet.max_column > 32):
            raise ValueError('Unexpected summary size')
        raw = iter(sheet.iter_rows(values_only=True, max_col=33))
        header = next(raw, ())
        if any(x is not None for x in header[32:]): raise ValueError('Unexpected summary width')
        if tuple(norm(x) for x in header[:6]) != tuple(norm(x) for x in HEADERS):
            raise ValueError('Unexpected first-sheet summary headers')
        rows, keys = [], set()
        for source_row, values in enumerate(raw, 2):
            if source_row > 2000: raise ValueError('Unexpected summary row count')
            if any(x is not None for x in values[32:]): raise ValueError('Unexpected summary width')
            if not any(x is not None for x in values): continue
            if len(values) < 6 or not norm(values[1]): raise ValueError('Missing summary FIO')
            if norm(values[2]) != norm(group_name): raise ValueError('Mixed or mismatched group in report')
            key = norm(values[1])
            if key in keys: raise ValueError('Duplicate FIO within group report')
            keys.add(key)
            rows.append({'source_row': source_row, 'full_name': str(values[1]).strip(),
                'attendance_percent': numeric(values[3], percent=True),
                'attendance_points': numeric(values[4]), 'average_brs': numeric(values[5])})
        if not rows: raise ValueError('Empty group summary')
        details = {'source_rows': len(rows), 'first_sheet': sheet.title,
            'missing_attendance': sum(x['attendance_percent'] is None for x in rows),
            'missing_brs': sum(x['average_brs'] is None for x in rows)}
        return {'report_date': report_date, 'group_name': group_name, 'source_name': source_name,
            'source_sha256': hashlib.sha256(data).hexdigest(), 'rows': rows, 'details': details}
    finally: workbook.close()


def match_rows(rows, group_id, profiles, enrollments, aliases):
    canonical = {p['id']: p['id'] for p in profiles}
    amap = {x['profile_id']: x['canonical_profile_id'] for x in aliases}
    for pid in canonical:
        seen, target = set(), pid
        while target in amap:
            if target in seen: raise ValueError('Alias cycle')
            seen.add(target);target = amap[target]
        if target not in canonical: raise ValueError('Missing canonical identity')
        canonical[pid] = target
    groups = defaultdict(set)
    for item in enrollments: groups[canonical[item['profile_id']]].add(item['study_group_id'])
    verified, legacy = defaultdict(set), defaultdict(set)
    for p in profiles:
        if canonical[p['id']] != p['id'] or not p['is_active']: continue
        if p['broadcast_education_allowed'] is True and group_id in groups[p['id']]:
            verified[norm(p['full_name'])].add(p['id'])
        elif not groups[p['id']] and p['study_group_id'] == group_id:
            legacy[norm(p['full_name'])].add(p['id'])
    matched, unresolved = [], []
    for row in rows:
        candidates = verified[norm(row['full_name'])] or legacy[norm(row['full_name'])]
        if len(candidates) == 1:
            matched.append({**row, 'profile_id': next(iter(candidates))})
        else:
            unresolved.append({'source_row': row['source_row'], 'full_name': row['full_name'],
                'reason': 'ambiguous' if candidates else 'unmatched', 'candidate_ids': sorted(candidates)})
    return matched, unresolved


async def identity_snapshot(session):
    return {
        'profiles': [dict(x) for x in (await session.execute(select(Profile.id, Profile.full_name, Profile.study_group_id, Profile.is_active, Profile.broadcast_education_allowed))).mappings()],
        'enrollments': [dict(x) for x in (await session.execute(select(BroadcastEnrollment.profile_id, BroadcastEnrollment.study_group_id))).mappings()],
        'aliases': [dict(x) for x in (await session.execute(select(ProfileAlias.profile_id, ProfileAlias.canonical_profile_id))).mappings()]}


async def import_report(session, group_id, data, source_name, *, snapshot=None, cloud_etag=None):
    group = await session.get(StudyGroup, group_id)
    if group is None: raise ValueError('Unknown group')
    parsed = parse_workbook(data, source_name, group.title)
    if parsed['report_date'] < get_settings().academic_reports_not_before:
        raise ValueError('Report predates configured academic period')
    if parsed['report_date'] > datetime.now(ZoneInfo('Europe/Moscow')).date(): raise ValueError('Future dated report')
    # Serialize concurrent group refreshes; no person/initiative tables are locked or written.
    if session.bind.dialect.name == 'postgresql':
        await session.execute(text('SELECT pg_advisory_xact_lock(7421, :gid)'), {'gid': group_id})
    old = await session.get(AcademicGroupReport, group_id, populate_existing=True)
    if old is not None:
        if old.report_date > parsed['report_date']: return {'status': 'older_skipped', 'group_id': group_id}
        if (old.source_sha256 == parsed['source_sha256'] and old.report_date == parsed['report_date']
                and old.source_name == parsed['source_name']):
            return {'status': 'unchanged', 'group_id': group_id}
    snapshot = snapshot or await identity_snapshot(session)
    matched, unresolved = match_rows(parsed['rows'], group_id, **snapshot)
    if not matched: raise ValueError('No unambiguous existing students matched')
    if old is None:
        old = AcademicGroupReport(study_group_id=group_id)
        session.add(old)
    for key in ('report_date','source_name','source_sha256'): setattr(old,key,parsed[key])
    old.workbook=data
    old.details={**parsed['details'], 'matched_rows': len(matched), 'unresolved_rows': len(unresolved), 'cloud_etag': cloud_etag}
    old.imported_at=datetime.now(timezone.utc)
    await session.flush()
    await session.execute(delete(AcademicStudentMetric).where(AcademicStudentMetric.study_group_id == group_id))
    for row in matched:
        session.add(AcademicStudentMetric(study_group_id=group_id, profile_id=row['profile_id'],
            attendance_percent=row['attendance_percent'], attendance_points=row['attendance_points'], average_brs=row['average_brs']))
    await session.flush()
    return {'status': 'imported', 'group_id': group_id, 'report_date': parsed['report_date'].isoformat(),
        'matched': len(matched), 'unresolved': unresolved}
