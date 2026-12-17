from copy import deepcopy
from datetime import date
import pytest
from sqlalchemy import func,select
from src.db.models import DataImportAudit
from src.repositories.profile_repository import ProfileRepository
from src.services.birthday_import import build_plan,collect_snapshot,apply_plan
from tests.test_email_audience_independent import email_scene


def snapshot(*profiles):
    return {'profiles':[{'id':i,'full_name':name,'personal_number':number,'birth_date':dob,
        'broadcast_education_allowed':True} for i,name,number,dob in profiles],
        'aliases':[],'enrollments':[],'emails':[],'email_ownership':[]}


def row(number='001',dob='2006-10-23',name='Иванов Иван',index=5,group='ИКБО-01-26',email='student@example.org'):
    return {'row':index,'full_name':name,'personal_number':number,'birth_date':dob,'email':email,'group_name':group}


def plan(rows,s):
    return build_plan(rows,s,source_sha256='a'*64,source_name='students.xlsx',today=date(2026,10,22))


def test_strong_number_disambiguates_identical_fio_with_different_dates():
    s=snapshot((1,'Иванов Иван','001',None),(2,'Иванов Иван','002',None))
    p=plan([row(),row('002','2007-01-01',index=6)],s)
    assert [(r['profile_id'],r['birth_date']) for r in p['records']]==[(1,'2006-10-23'),(2,'2007-01-01')]


def test_same_fio_conflicting_dates_never_uses_fio_fallback():
    s=snapshot((1,'Иванов Иван','',None))
    p=plan([row(),row('002','2007-01-01',index=6)],s)
    assert p['records']==[] and len(p['unresolved_rows'])==2


def test_two_different_source_dates_for_one_canonical_profile_are_blocked():
    s=snapshot((1,'Иванов Иван','001',None));s['enrollments']=[{'profile_id':1,'study_group_id':1,'group_name':'ИКБО-01-26','source_sha256':'b'*64}]
    p=plan([row(),row('002','2007-01-01',index=6)],s)
    assert p['records']==[] and p['conflicts'][0]['reason']=='multiple_source_dates_for_canonical_profile'


def test_existing_different_dob_never_overwritten_and_missing_person_never_created():
    p=plan([row(),row('999',name='Unknown Person',index=6)],snapshot((1,'Иванов Иван','001','2000-01-01')))
    assert not p['records'] and p['conflicts'][0]['reason']=='existing_dob_differs'
    assert p['summary']['created_profiles']==0 and p['summary']['unresolved_rows']==1


def test_verified_email_resolves_duplicate_personal_number_without_changing_names():
    s=snapshot((1,'Иванов Иван','001',None),(2,'Старое другое имя','001',None))
    s['email_ownership']=[{'profile_id':1,'email':'student@example.org','proof_sha256':'b'*64}]
    p=plan([row()],s)
    assert p['records'][0]['profile_id']==1
    assert s['profiles'][1]['full_name']=='Старое другое имя'


def test_conflicting_verified_anchor_is_not_silently_preferred():
    s=snapshot((1,'Иванов Иван','001',None),(2,'Иванов Иван','002',None))
    s['email_ownership']=[{'profile_id':2,'email':'student@example.org','proof_sha256':'b'*64}]
    assert plan([row()],s)['unresolved_rows'][0]['reason']=='contradictory_verified_anchors'


def test_canonical_alias_prevents_import_into_historic_card():
    s=snapshot((1,'Иванов Иван','001',None),(2,'Иванов Иван','',None));s['aliases']=[{'profile_id':1,'canonical_profile_id':2}]
    assert plan([row()],s)['records'][0]['profile_id']==2


@pytest.mark.asyncio
async def test_apply_is_dob_only_optout_preserved_audit_idempotent(email_scene):
    s=email_scene['db'];p=email_scene['recipient'];p.personal_number='001';p.birth_date=None;p.birthday_greetings_enabled=False
    await s.commit();snap=await collect_snapshot(s)
    reviewed=plan([row(name=p.full_name)],snap)
    before=(p.max_user_id,p.telegram_user_id,p.study_group_id,p.is_active,p.broadcast_education_allowed,p.birthday_greetings_enabled)
    dry=await apply_plan(s,reviewed,dry_run=True)
    assert dry['updated_profiles']==1 and await s.scalar(select(func.count()).select_from(DataImportAudit))==0
    assert p.birth_date is None
    first=await apply_plan(s,reviewed);await s.commit()
    second=await apply_plan(s,reviewed);await s.commit()
    s.expire_all();fresh=await ProfileRepository(s).get_by_id(200)
    assert fresh.birth_date==date(2006,10,23)
    assert before==(fresh.max_user_id,fresh.telegram_user_id,fresh.study_group_id,fresh.is_active,fresh.broadcast_education_allowed,fresh.birthday_greetings_enabled)
    assert first['updated_profiles']==1 and second['updated_profiles']==0
    assert await s.scalar(select(func.count()).select_from(DataImportAudit))==1


@pytest.mark.asyncio
async def test_changed_identity_aborts_reviewed_plan(email_scene):
    s=email_scene['db'];p=email_scene['recipient'];p.personal_number='001';await s.commit()
    reviewed=plan([row(name=p.full_name)],await collect_snapshot(s))
    p.full_name='Different Person';await s.commit()
    with pytest.raises(RuntimeError,match='Identity changed'):
        await apply_plan(s,reviewed)


@pytest.mark.asyncio
async def test_tampered_plan_checksum_is_rejected(email_scene):
    reviewed=plan([],await collect_snapshot(email_scene['db']));reviewed['source_sha256']='b'*64
    with pytest.raises(ValueError,match='checksum'):
        await apply_plan(email_scene['db'],reviewed)
