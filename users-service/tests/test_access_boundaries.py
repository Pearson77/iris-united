from types import SimpleNamespace as N
import pytest
from fastapi import HTTPException
from sqlalchemy import select,event
from src.services.access_boundaries import bounded_permissions
from src.services.policy import AuthorizationContext,load_context
from src.services.authorization_snapshot import authorization_snapshot
from src.permissions.catalog import closure,PERMISSION_BY_CODE
from src.db.models import Profile,Role,ProfileRole,Subdivision,ProfileSubdivision,StaffAppointment,Account

BROAD={'admission.view','profiles.view.global','profiles.update.global','accounts.manage.global','proactive.reports.view.global','proactive.achievements.review.global','structure.groups.manage.global','science.publications.search.global'}
@pytest.mark.parametrize('role',['employee','teacher','curator','student','student_curator','educational_work_responsible'])
def test_admission_not_inherited(role):assert 'admission.view'not in bounded_permissions(BROAD,{role})
@pytest.mark.parametrize('role',['department_head','deputy_department_head','admission_consultant','director','deputy_director'])
def test_admission_real_qualifying_role(role):assert 'admission.view'in bounded_permissions(BROAD,{role})
@pytest.mark.parametrize('role',['teacher','curator','educational_work_responsible','department_head'])
def test_global_student_reports_removed(role):
 c=closure(bounded_permissions(BROAD,{role}));assert 'proactive.reports.view.global'not in c and 'profiles.view.global'not in c
@pytest.mark.parametrize('role',['department_head','deputy_department_head','educational_work_responsible'])
def test_unit_reports_and_ovr_section(role):
 c=bounded_permissions(BROAD,{role});assert 'proactive.reports.view.unit'in c and 'events.manage.unit'in c and 'science.publications.manage.own'in c
@pytest.mark.parametrize('role',['academic_office','educational_work_responsible','curator','teacher'])
def test_science_search_only_director(role):assert 'science.publications.search.global'not in bounded_permissions(BROAD,{role})
def test_admin_preserved():assert bounded_permissions(BROAD|{'system.admin'},{'admin'})==BROAD|{'system.admin'}
def test_catalog_new_codes():
 for c in ['proactive.reports.view.unit','science.publications.search.global','profiles.view.curated']:assert c in PERMISSION_BY_CODE

def test_curator_direct_card_only_own_group():
 c=AuthorizationContext(profile_id=1,permissions=frozenset({'profiles.view.curated'}),curated_group_ids=frozenset({10}),is_active=True)
 assert c.can_view_profile(N(id=2,study_group_id=10,broadcast_education_allowed=False))
 assert not c.can_view_profile(N(id=3,study_group_id=11,broadcast_education_allowed=False))

@pytest.mark.asyncio
async def test_snapshot_ovr_exact_duty_not_secondary_teaching(db_session):
 p=Profile(full_name='ОВР',direct_permissions=list(BROAD));r=Role(code='educational_work_responsible',name='ОВР',level=35);db_session.add_all([p,r]);await db_session.flush()
 a=Subdivision(name='НЭ',short_name='НЭ',slug='ne',type='department');b=Subdivision(name='КД',short_name='КД',slug='kd',type='department');db_session.add_all([a,b]);await db_session.flush()
 db_session.add_all([ProfileRole(profile_id=p.id,role_id=r.id),ProfileSubdivision(profile_id=p.id,subdivision_id=a.id),ProfileSubdivision(profile_id=p.id,subdivision_id=b.id),StaffAppointment(profile_id=p.id,subdivision_id=a.id,position='Ответственный за воспитательную работу',source_sha256='a'*64),StaffAppointment(profile_id=p.id,subdivision_id=b.id,position='Доцент',source_sha256='a'*64)])
 await db_session.flush();value=await authorization_snapshot(db_session,p.id)
 assert value['managed_subdivision_ids']==[a.id];assert value['science_confirm_subdivision_ids']==[]
 assert value['proactive_view_subdivision_ids']==[a.id];assert value['science_view_subdivision_ids']==[a.id]
 assert 'admission.view'not in value['permissions'];assert 'events.manage.unit'in value['permissions']
 c=await load_context(db_session,p.id);assert c.subdivision_ids==frozenset({a.id})

@pytest.mark.asyncio
async def test_snapshot_inactive_account_fails_closed(db_session):
 p=Profile(full_name='Неактивный',direct_permissions=['system.admin']);db_session.add(p);await db_session.flush()
 db_session.add(Account(profile_id=p.id,username='off',password_hash='x',is_active=False));await db_session.flush()
 result=await authorization_snapshot(db_session,p.id);assert result['found']and not result['is_active']and not result['permissions']

@pytest.mark.asyncio
async def test_missing_profile_fails_closed(db_session):
 result=await authorization_snapshot(db_session,999999);assert not result['found']and not result['is_active']and result['managed_subdivision_ids']==[]


def test_ovr_department_folder_primary_curator_preserved():
 from src.services.staff_work_folders import primary_work_folder
 profile=N(personal_folder_url='https://cloud/curator')
 rows=[N(role_code='curator',folder_url='https://cloud/curator'),N(role_code='educational_work_responsible',folder_url='https://cloud/department')]
 assert primary_work_folder(profile,rows)['primary_work_folder_url']=='https://cloud/department'
 assert profile.personal_folder_url=='https://cloud/curator'
 assert primary_work_folder(profile,[])['primary_work_folder_role']=='curator'

@pytest.mark.parametrize('role',['teacher','curator','department_head','deputy_department_head','educational_work_responsible'])
def test_legacy_global_event_group_science_grants_clamped(role):
 broad=BROAD|{'events.manage.global','events.review.global','events.reports.view.global','structure.groups.view.global','science.publications.manage.global','science.publications.manage.unit'}
 c=closure(bounded_permissions(broad,{role}))
 assert not any(x.endswith('.global')and x.startswith(('events.','structure.groups.','science.'))for x in c)
 if role in {'teacher','curator'}:assert 'science.publications.manage.unit'not in c
 else:assert 'science.publications.view.unit'in c and 'science.publications.manage.unit'not in c


def test_fresh_ordinary_curator_dashboard_own_students_only():
 from src.services.curator_dashboard import student_groups,student_statement
 codes=closure(bounded_permissions({'profiles.view.unit','structure.groups.view.unit'},{'curator'},curator=True))
 c=AuthorizationContext(profile_id=1,permissions=frozenset(codes),curated_group_ids=frozenset({10}),is_active=True)
 assert student_groups(c,[{'id':10},{'id':11}])==[{'id':10}]
 assert 'study_groups.id IN'in str(student_statement(c,[10,11]).compile(compile_kwargs={'literal_binds':True}))
 with pytest.raises(HTTPException):
  from src.services.curator_dashboard import authorized_group_rows
  authorized_group_rows(c,[],{'curator'},{1},set(),scope='all')

def test_student_curator_keeps_group_only_boundary():
 c=bounded_permissions({'structure.groups.view.curated'},{'student_curator'},curator=True)
 assert 'profiles.view.curated'not in c

def test_academic_office_cannot_borrow_direction_acceptance():
 c=bounded_permissions({'events.manage.global','events.review.global','events.plan.manage.global','events.view.global','events.reports.view.global'},{'academic_office'})
 assert c=={'events.view.global','events.reports.view.global'}


def test_academic_head_manual_singleton_scope_matches_confirmation():
 from src.services.curator_dashboard import assigned_departments
 assert assigned_departments({'academic_department_head'},{10},[],set(),{10})=={10}
