"""Verified historical group provenance for birthdays only; never an enrollment."""
from __future__ import annotations
from datetime import date
from hashlib import sha256
import json,re,unicodedata
from sqlalchemy import select
from src.db.models import DataImportAudit,Profile,ProfileAlias,StudyGroup
from src.services.broadcast_policy import STUDENT_ROLES

KIND='birthday_historical_groups_v1'
_SHA=re.compile(r'[0-9a-f]{64}')

def digest(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def _norm(value):
    return ' '.join(unicodedata.normalize('NFC',value).split()).casefold().replace('ё','е')

def _positive(value):return type(value)is int and 0<value<=2**31-1

def verified_records(audit,on):
    """An incomplete, stale-schema or tampered batch contributes no eligibility."""
    p=audit.payload
    if not isinstance(p,dict)or set(p)!={'version','purpose','source_sha256','source_files','records','records_sha256','plan_digest'}:return []
    if type(p['version'])is not int or p['version']!=1 or p['purpose']!=KIND:return []
    if not isinstance(audit.source_sha256,str)or not _SHA.fullmatch(audit.source_sha256)or p['source_sha256']!=audit.source_sha256:return []
    if not isinstance(p['records'],list)or not 1<=len(p['records'])<=1000:return []
    if not isinstance(p['source_files'],list)or not p['source_files']:return []
    if any(not isinstance(v,str)or not _SHA.fullmatch(v)for v in p['source_files']):return []
    if len(set(p['source_files']))!=len(p['source_files']):return []
    try:
        if p['records_sha256']!=digest(p['records'])or p['plan_digest']!=digest({k:v for k,v in p.items()if k!='plan_digest'}):return []
        seen=set()
        for r in p['records']:
            if not isinstance(r,dict)or set(r)!={'profile_id','expected_full_name','expected_birth_date','historical_group_id','historical_group_title','source_evidence'}:return []
            if not _positive(r['profile_id'])or not _positive(r['historical_group_id']):return []
            if not isinstance(r['expected_full_name'],str)or not r['expected_full_name'].strip():return []
            if not isinstance(r['historical_group_title'],str):return []
            born=date.fromisoformat(r['expected_birth_date'])
            if born.isoformat()!=r['expected_birth_date']or born>on:return []
            cohort=re.fullmatch(r'[А-ЯЁ]+-[0-9]{2}-([0-9]{2})',r['historical_group_title'])
            if cohort is None:return []
            key=(r['profile_id'],r['historical_group_id'])
            if key in seen:return []
            seen.add(key)
            if not isinstance(r['source_evidence'],list)or not r['source_evidence']:return []
            for e in r['source_evidence']:
                if not isinstance(e,dict)or set(e)!={'source_sha256','sheet','row','snapshot_year','full_name','birth_date','group_title'}:return []
                if e['source_sha256']not in p['source_files']or not isinstance(e['sheet'],str)or not e['sheet'].strip()or not _positive(e['row']):return []
                if not _positive(e['snapshot_year'])or not 2000+int(cohort.group(1))<=e['snapshot_year']<=on.year:return []
                if(e['full_name'],e['birth_date'],e['group_title'])!=(r['expected_full_name'],r['expected_birth_date'],r['historical_group_title']):return []
    except (TypeError,ValueError,OverflowError):return []
    return p['records']

def _canonical(pid,aliases):
    seen=set()
    while pid in aliases:
        if pid in seen:return None
        seen.add(pid);pid=aliases[pid]
    return pid

async def historical_birthday_groups(session,profiles,on,*,group_is_graduated):
    """Only the birthday candidate query consumes this purpose-specific ledger."""
    eligible={p.id:p for p in profiles if p.birth_date is not None and p.birthday_greetings_enabled
        and not p.broadcast_suppressed and set(p.role_codes)&STUDENT_ROLES}
    if not eligible:return {}
    audits=(await session.scalars(select(DataImportAudit).where(DataImportAudit.kind==KIND).order_by(DataImportAudit.id))).all()
    records=[r for audit in audits for r in verified_records(audit,on)if r['profile_id']in eligible]
    if not records:return {}
    signatures={}
    for r in records:signatures.setdefault((r['profile_id'],r['historical_group_id']),set()).add((r['expected_full_name'],r['expected_birth_date'],r['historical_group_title']))
    records=[r for r in records if len(signatures[(r['profile_id'],r['historical_group_id'])])==1]
    if not records:return {}
    aliases=dict((await session.execute(select(ProfileAlias.profile_id,ProfileAlias.canonical_profile_id))).all())
    names=(await session.execute(select(Profile.id,Profile.full_name))).all()
    owners={}
    for pid,name in names:owners.setdefault(_norm(name or''),set()).add(_canonical(pid,aliases))
    groups={g.id:g for g in (await session.scalars(select(StudyGroup).where(StudyGroup.id.in_({r['historical_group_id']for r in records})))).all()}
    result={}
    for r in records:
        pid=r['profile_id'];p=eligible[pid];group=groups.get(r['historical_group_id'])
        if _canonical(pid,aliases)!=pid or owners.get(_norm(r['expected_full_name']))!={pid}:continue
        if p.full_name!=r['expected_full_name']or p.birth_date.isoformat()!=r['expected_birth_date']:continue
        if group is None or group.title!=r['historical_group_title']or not group_is_graduated(group,on):continue
        result.setdefault(pid,{})[group.id]=group
    return {pid:list(groups.values())for pid,groups in result.items()}
