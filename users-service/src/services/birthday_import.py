"""Reviewed DOB-only reconciliation. Never creates people or changes identity."""
from __future__ import annotations

from collections import defaultdict, Counter
from datetime import date, datetime
import hashlib
import json
import unicodedata


def norm(value) -> str:
    return ' '.join(unicodedata.normalize('NFC', str(value or '')).split()).casefold().replace('ё', 'е')


def personal_number(value) -> str:
    return str(value or '').strip()


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), default=str).encode()).hexdigest()


def canonical_map(snapshot):
    aliases = {x['profile_id']: x['canonical_profile_id'] for x in snapshot['aliases']}
    result = {}
    for p in snapshot['profiles']:
        current, seen = p['id'], set()
        while current in aliases:
            if current in seen:
                raise ValueError('Profile alias cycle')
            seen.add(current)
            current = aliases[current]
        result[p['id']] = current
    return result


def identity_fingerprints(snapshot):
    parts = {p['id']: {'id': p['id'], 'full_name': p['full_name'],
        'personal_number': p['personal_number'], 'aliases': [], 'enrollments': [],
        'emails': [], 'email_ownership': []} for p in snapshot['profiles']}
    for x in snapshot['aliases']:
        pair = (x['profile_id'], x['canonical_profile_id'])
        for pid in pair:
            parts[pid]['aliases'].append(pair)
    for x in snapshot['enrollments']:
        parts[x['profile_id']]['enrollments'].append((x['study_group_id'], x['group_name'], x['source_sha256']))
    for x in snapshot['emails']:
        parts[x['profile_id']]['emails'].append(norm(x['email']))
    for x in snapshot['email_ownership']:
        parts[x['profile_id']]['email_ownership'].append((norm(x['email']), x['proof_sha256']))
    for value in parts.values():
        for key in ('aliases', 'enrollments', 'emails', 'email_ownership'):
            value[key].sort()
    return {pid: digest(value) for pid, value in parts.items()}


def build_plan(rows, snapshot, *, source_sha256, source_name, today=None):
    today = today or date.today()
    cmap = canonical_map(snapshot)
    fingerprints = identity_fingerprints(snapshot)
    profiles = {x['id']: x for x in snapshot['profiles'] if cmap[x['id']] == x['id']}
    by_number, by_name, by_email, by_name_group = (defaultdict(set) for _ in range(4))
    enrollment_groups = defaultdict(set)
    for x in snapshot['enrollments']:
        enrollment_groups[cmap[x['profile_id']]].add(norm(x['group_name']))
    for x in snapshot['profiles']:
        pid = cmap[x['id']]
        if pid not in profiles:
            raise ValueError('Alias target is absent')
        if personal_number(x['personal_number']):
            by_number[personal_number(x['personal_number'])].add(pid)
    for p in profiles.values():
        by_name[norm(p['full_name'])].add(p['id'])
        if p['broadcast_education_allowed'] is True:
            for group in enrollment_groups[p['id']]:
                by_name_group[(norm(p['full_name']), group)].add(p['id'])
    for x in snapshot['email_ownership']:
        if x['proof_sha256']:
            by_email[norm(x['email'])].add(cmap[x['profile_id']])
    contact_emails = defaultdict(set)
    for x in snapshot['emails']:
        contact_emails[cmap[x['profile_id']]].add(norm(x['email']))
    verified_student_emails = defaultdict(set)
    for pid, emails in contact_emails.items():
        if profiles[pid]['broadcast_education_allowed'] is True and enrollment_groups[pid]:
            for email in emails:
                verified_student_emails[(norm(profiles[pid]['full_name']), email)].add(pid)
    dates_by_name = defaultdict(set)
    for row in rows:
        dates_by_name[norm(row['full_name'])].add(row['birth_date'])
    matches, unresolved = [], []
    for row in rows:
        item = dict(row)
        try:
            born = date.fromisoformat(row['birth_date'])
            if born > today or born.year < 1900:
                raise ValueError
        except (ValueError, TypeError):
            unresolved.append({**item, 'reason': 'invalid_birth_date'})
            continue
        name = norm(row['full_name'])
        number_hits = by_number.get(personal_number(row['personal_number']), set())
        email_hits = by_email.get(norm(row['email']), set()) if row.get('email') else set()
        current_email_hits = verified_student_emails.get((name, norm(row.get('email'))), set()) if row.get('email') else set()
        group_hits = by_name_group.get((name, norm(row.get('group_name'))), set())
        # An ordinary contact is evidence only with exact FIO + verified enrollment.
        group_email_hits = {pid for pid in group_hits if norm(row.get('email')) in contact_emails[pid]}
        candidate, method = None, None
        if number_hits:
            if len(number_hits) != 1:
                confirmed = {pid for pid in number_hits & (email_hits | current_email_hits | group_email_hits)
                    if norm(profiles[pid]['full_name']) == name}
                if len(confirmed) != 1:
                    unresolved.append({**item, 'reason': 'ambiguous_personal_number', 'candidate_ids': sorted(number_hits)})
                    continue
                candidate, method = next(iter(confirmed)), 'personal_number_and_verified_email_enrollment'
            else:
                candidate, method = next(iter(number_hits)), 'personal_number'
            if (email_hits and candidate not in email_hits) or (current_email_hits and candidate not in current_email_hits):
                unresolved.append({**item, 'reason': 'contradictory_verified_anchors', 'candidate_ids': sorted(number_hits | email_hits | current_email_hits)})
                continue
        elif email_hits:
            if len(email_hits) == 1:
                candidate, method = next(iter(email_hits)), 'verified_email'
        elif len(current_email_hits) == 1:
            candidate, method = next(iter(current_email_hits)), 'verified_student_email_and_exact_fio'
        elif len(group_email_hits) == 1:
            candidate, method = next(iter(group_email_hits)), 'verified_enrollment_and_email'
        elif len(group_hits) == 1:
            candidate, method = next(iter(group_hits)), 'verified_enrollment_and_exact_fio'
        elif len(by_name.get(name, set())) == 1 and len(dates_by_name[name]) == 1:
            candidate, method = next(iter(by_name[name])), 'unique_exact_fio_unambiguous_dob'
        if candidate is None:
            unresolved.append({**item, 'reason': 'ambiguous_dob_for_name' if len(dates_by_name[name]) > 1 else 'no_unique_verified_anchor',
                'candidate_ids': sorted(by_name.get(name, set()))})
            continue
        if norm(profiles[candidate]['full_name']) != name:
            unresolved.append({**item, 'reason': 'anchor_fio_mismatch', 'candidate_ids': [candidate]})
            continue
        matches.append({**item, 'profile_id': candidate, 'method': method})
    grouped = defaultdict(list)
    for row in matches:
        grouped[row['profile_id']].append(row)
    records, conflicts = [], []
    for pid, source_rows in sorted(grouped.items()):
        dates = {r['birth_date'] for r in source_rows}
        p = profiles[pid]
        if len(dates) != 1:
            conflicts.append({'profile_id': pid, 'full_name': p['full_name'],
                'reason': 'multiple_source_dates_for_canonical_profile', 'rows': source_rows})
            continue
        born = next(iter(dates))
        existing = str(p['birth_date']) if p['birth_date'] else None
        if existing is not None and existing != born:
            conflicts.append({'profile_id': pid, 'full_name': p['full_name'],
                'reason': 'existing_dob_differs', 'existing_birth_date': existing, 'rows': source_rows})
            continue
        records.append({'profile_id': pid, 'full_name': p['full_name'], 'birth_date': born,
            'old_birth_date': existing, 'identity_fingerprint': fingerprints[pid],
            'source_rows': sorted(r['row'] for r in source_rows),
            'methods': sorted({r['method'] for r in source_rows})})
    conflict_names = {name for name, dates in dates_by_name.items() if len(dates) > 1}
    collisions = [{'full_name': next(r['full_name'] for r in rows if norm(r['full_name']) == name),
        'source_rows': [{k: r[k] for k in ('row', 'birth_date', 'personal_number', 'group_name')}
            for r in rows if norm(r['full_name']) == name],
        'resolved_profile_ids': sorted({r['profile_id'] for r in records if norm(r['full_name']) == name}),
        'blocked_profile_ids': sorted({r['profile_id'] for r in conflicts if norm(r['full_name']) == name})}
        for name in sorted(conflict_names)]
    plan = {'version': 1, 'kind': 'birthday_dob_import', 'source_sha256': source_sha256,
        'source_name': source_name, 'source_rows': len(rows), 'snapshot_digest': digest(snapshot),
        'records': records, 'conflicts': conflicts, 'unresolved_rows': unresolved,
        'same_name_different_dob': collisions,
        'summary': {'source_rows': len(rows), 'matched_source_rows': sum(len(r['source_rows']) for r in records),
            'matched_canonical_profiles': len(records), 'new_dob_profiles': sum(r['old_birth_date'] is None for r in records),
            'already_same_dob_profiles': sum(r['old_birth_date'] is not None for r in records),
            'conflicting_profiles': len(conflicts), 'unresolved_rows': len(unresolved),
            'created_profiles': 0, 'method_rows': dict(Counter(x['method'] for x in matches)),
            'unresolved_reasons': dict(Counter(x['reason'] for x in unresolved))}}
    plan['plan_digest'] = digest(plan)
    return plan


async def collect_snapshot(session):
    from sqlalchemy import text
    queries = {'profiles': 'select id,full_name,first_name,surname,personal_number,birth_date,study_group_id,is_active,broadcast_education_allowed,broadcast_suppressed from users.profiles order by id',
        'aliases': 'select profile_id,canonical_profile_id from users.profile_aliases order by profile_id',
        'enrollments': 'select e.profile_id,e.study_group_id,g.title group_name,e.source_sha256 from users.broadcast_enrollments e join users.study_groups g on g.id=e.study_group_id order by e.profile_id,e.study_group_id',
        'email_ownership': 'select profile_id,email,proof_sha256 from users.broadcast_email_ownership order by profile_id,email',
        'emails': "select pc.profile_id,c.value email from users.profile_contacts pc join users.contacts c on c.id=pc.contact_id where c.type='email' order by pc.profile_id,c.id"}
    # SQLAlchemy schema translation applies to ORM, not textual SQL in SQLite.
    sqlite = session.get_bind().dialect.name == 'sqlite'
    result = {}
    for key, sql in queries.items():
        result[key] = [dict(x) for x in (await session.execute(text(sql.replace('users.', '') if sqlite else sql))).mappings()]
    return json.loads(json.dumps(result, default=str))


async def apply_plan(session, plan, *, dry_run=False):
    from sqlalchemy import select, text, update
    from src.db.models import Profile, DataImportAudit
    expected_digest = digest({k: v for k, v in plan.items() if k != 'plan_digest'})
    if expected_digest != plan['plan_digest'] or plan.get('kind') != 'birthday_dob_import':
        raise ValueError('Plan checksum/kind mismatch')
    if not dry_run and session.get_bind().dialect.name == 'postgresql':
        await session.execute(text('SELECT pg_advisory_xact_lock(20261022,7409)'))
    ids = [r['profile_id'] for r in plan['records']]
    if ids and not dry_run:
        await session.execute(select(Profile.id).where(Profile.id.in_(ids)).order_by(Profile.id).with_for_update())
    snapshot = await collect_snapshot(session)
    fingerprints = identity_fingerprints(snapshot)
    profiles = {p['id']: p for p in snapshot['profiles']}
    audit = await session.scalar(select(DataImportAudit).where(DataImportAudit.kind == plan['kind'],
        DataImportAudit.source_sha256 == plan['source_sha256']).order_by(DataImportAudit.id.desc()).limit(1))
    changed = []
    for r in plan['records']:
        p = profiles.get(r['profile_id'])
        if p is None or fingerprints[r['profile_id']] != r['identity_fingerprint']:
            raise RuntimeError('Identity changed since reviewed plan: profile%d' % r['profile_id'])
        current = p['birth_date'] or None
        if current == r['birth_date']:
            continue
        if audit is not None or current != r['old_birth_date']:
            raise RuntimeError('Birth date changed since reviewed plan: profile%d' % r['profile_id'])
        if not dry_run:
            await session.execute(update(Profile).where(Profile.id == r['profile_id']).values(birth_date=date.fromisoformat(r['birth_date'])))
        changed.append(r['profile_id'])
    if audit is None and not dry_run:
        session.add(DataImportAudit(kind=plan['kind'], source_sha256=plan['source_sha256'], payload={
            'plan_digest': plan['plan_digest'], 'source_name': plan['source_name'],
            'summary': plan['summary'], 'records': plan['records'], 'changed_profile_ids': changed}))
    elif audit is not None and audit.payload.get('plan_digest') != plan['plan_digest']:
        raise RuntimeError('A different reviewed plan already used this source')
    if not dry_run:
        await session.flush()
    return {'updated_profiles': len(changed), 'matched_profiles': len(ids),
        'audit_created': audit is None and not dry_run, 'would_create_audit': audit is None,
        'idempotent_repeat': audit is not None, 'dry_run': dry_run}
