from types import SimpleNamespace as NS
import pytest,httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy import event as sa_event
from src.core.database import make_engine
from src.db.models import Base,Profile,Role,ProfileRole,ProfileSubdivision,Subdivision,Direction,StudyGroup,StaffAppointment
from src.services import curator_dashboard as svc
from src.services.policy import AuthorizationContext,RES_GROUPS,RES_PROFILES
from src.permissions.catalog import PERMISSION_BY_CODE
from src.api.routers import profiles as api

def ctx(scope='global',groups=(1,)):
 codes={c for c,d in PERMISSION_BY_CODE.items()if d.resource in {RES_GROUPS,RES_PROFILES}and d.action=='view'and d.scope==scope}
 return AuthorizationContext(profile_id=185,is_active=True,permissions=frozenset(codes),curated_group_ids=frozenset(groups),subdivision_ids=frozenset({10,20}))
@pytest.mark.parametrize('body,status,expected',[({'scope':'all'},200,[1,3]),({'scope':'curated'},200,[1]),({'scope':'curated','group_ids':[1,2]},403,None),({'scope':'all','group_ids':[1,2]},403,None),({'scope':'all','group_ids':[]},200,[]),({'scope':'all','courses':['master:1']},200,[3])])
@pytest.mark.asyncio
async def test_real_http_sql_duty_scope_foreign_filter_and_empty_none(body,status,expected):
 engine=make_engine('sqlite+aiosqlite:///:memory:');factory=async_sessionmaker(engine,expire_on_commit=False)
 try:
  async with engine.begin()as c:await c.run_sync(Base.metadata.create_all)
  async with factory()as s:
   s.add_all([Profile(id=185,full_name='Проверяющий Иван Иванович',is_active=True),Role(id=1,code='educational_work_responsible'),Subdivision(id=10,name='НЭ',slug='ne',type='department'),Subdivision(id=20,name='КД',slug='kd',type='department')]);await s.flush()
   s.add_all([ProfileRole(profile_id=185,role_id=1),ProfileSubdivision(profile_id=185,subdivision_id=10),ProfileSubdivision(profile_id=185,subdivision_id=20),StaffAppointment(profile_id=185,subdivision_id=10,position='Ответственный по воспитательной работе',source_sha256='a'*64),StaffAppointment(profile_id=185,subdivision_id=20,position='Доцент',source_sha256='b'*64),Direction(id=100,name='НЭ направление',slug='dir-ne',subdivision_id=10),Direction(id=200,name='КД направление',slug='dir-kd',subdivision_id=20)]);await s.flush()
   s.add_all([StudyGroup(id=1,title='ЭНБО-01-26',slug='g1',direction_id=100,subdivision_id=10,course=1,education_level='bachelor'),StudyGroup(id=2,title='ТКБО-01-26',slug='g2',direction_id=100,subdivision_id=20,course=1,education_level='bachelor'),StudyGroup(id=3,title='ЭНМО-01-26',slug='g3',direction_id=200,subdivision_id=10,course=1,education_level='master')]);await s.commit()
  mutations=[]
  @sa_event.listens_for(engine.sync_engine,'before_cursor_execute')
  def observe(conn,cursor,statement,params,context,many):
   if statement.lstrip().split()[0].upper()in {'INSERT','UPDATE','DELETE'}:mutations.append(statement)
  async def db():
   async with factory()as s:yield s
  app=FastAPI();app.include_router(api.router);app.dependency_overrides[api.get_db_session]=db;app.dependency_overrides[api.get_authorization_context]=lambda:ctx()
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://test')as client:
   r=await client.post('/profiles/curator/groups/query',json=body)
   assert r.status_code==status,r.text
   if expected is not None:assert [g['id']for g in r.json()['items']]==expected
  assert not mutations
 finally:await engine.dispose()

def test_role_and_permission_union_never_turns_ambiguous_acting_membership_into_all():
 assert svc.assigned_departments({'academic_acting_department_head'},{10,20},[],set(),{20})==set()
 assert svc.assigned_departments({'educational_work_responsible'},{10,20},[NS(subdivision_id=10,position='Ответственный по воспитательной работе'),NS(subdivision_id=20,position='Доцент')],set())=={10}

def test_known_course_and_program_incompatible_do_not_broaden_even_with_group_filter():
 groups=[dict(id=1,title='A',subdivision_id=10,program_id=1,program_name='A',course=1,education_level='bachelor'),dict(id=2,title='B',subdivision_id=10,program_id=2,program_name='B',course=1,education_level='master')]
 got,_=svc.filtered_groups(groups,svc.StudentQuery(program_ids=[1],courses=['master:1'],group_ids=[1,2]));assert got==[]

@pytest.mark.asyncio
async def test_zero_initiative_is_numeric_zero_not_missing(monkeypatch):
 async def upstream(ids):return {i:0 for i in ids}
 monkeypatch.setattr(svc,'initiative_totals',upstream);assert await svc.totals_for_ids([1,2])=={1:0,2:0}

@pytest.mark.parametrize('profile_scope,expected_status',[('none',403),('unit',200)])
@pytest.mark.asyncio
async def test_real_http_student_profile_acl_intersection(profile_scope,expected_status,monkeypatch):
 engine=make_engine('sqlite+aiosqlite:///:memory:');factory=async_sessionmaker(engine,expire_on_commit=False)
 try:
  async with engine.begin()as c:await c.run_sync(Base.metadata.create_all)
  async with factory()as s:
   s.add_all([Profile(id=185,full_name='Проверяющий Иван Иванович',is_active=True),Role(id=1,code='director'),Role(id=2,code='student'),Subdivision(id=10,name='НЭ',slug='ne',type='department'),Subdivision(id=20,name='КД',slug='kd',type='department')]);await s.flush()
   s.add_all([ProfileRole(profile_id=185,role_id=1),Direction(id=100,name='НЭ направление',slug='dir-ne',subdivision_id=10),Direction(id=200,name='КД направление',slug='dir-kd',subdivision_id=20)]);await s.flush()
   s.add_all([StudyGroup(id=1,title='ЭНБО-01-26',slug='g1',direction_id=100,subdivision_id=10,course=1,education_level='bachelor'),StudyGroup(id=2,title='ТКБО-01-26',slug='g2',direction_id=200,subdivision_id=20,course=1,education_level='bachelor')]);await s.flush()
   s.add_all([Profile(id=1001,full_name='Студент НЭ Иванович',is_active=True,study_group_id=1),Profile(id=1002,full_name='Студент КД Иванович',is_active=True,study_group_id=2)]);await s.flush();s.add_all([ProfileRole(profile_id=1001,role_id=2),ProfileRole(profile_id=1002,role_id=2)]);await s.commit()
  codes={c for c,d in PERMISSION_BY_CODE.items()if d.resource==RES_GROUPS and d.action=='view'and d.scope=='global'}
  if profile_scope!='none':codes|={c for c,d in PERMISSION_BY_CODE.items()if d.resource==RES_PROFILES and d.action=='view'and d.scope==profile_scope}
  actor=AuthorizationContext(profile_id=185,is_active=True,permissions=frozenset(codes),subdivision_ids=frozenset({10}),curated_group_ids=frozenset({1,2}))
  async def db():
   async with factory()as s:yield s
  async def totals(ids):return{i:0 for i in ids}
  monkeypatch.setattr(svc,'totals_for_ids',totals)
  app=FastAPI();app.include_router(api.router);app.dependency_overrides[api.get_db_session]=db;app.dependency_overrides[api.get_authorization_context]=lambda:actor
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://test')as client:
   r=await client.post('/profiles/curator/students/query',json={'scope':'all'});assert r.status_code==expected_status,r.text
   if expected_status==200:
    data=r.json();assert [row['id']for row in data['items']]==[1001]
    assert {g['id']for g in data['options']['groups']}<={1}
    assert data['items'][0]['academic_statistics']['initiative_points']==0
 finally:await engine.dispose()

def test_group_only_privileged_role_has_no_student_capability():
 codes={c for c,d in PERMISSION_BY_CODE.items()if d.resource==RES_GROUPS and d.action=='view'and d.scope=='global'}
 actor=AuthorizationContext(profile_id=185,is_active=True,permissions=frozenset(codes))
 rows,caps=svc.authorized_group_rows(actor,[dict(id=1,subdivision_id=10)],{'director'},set(),set(),scope='all')
 assert rows and caps['can_view_all_groups']
 assert not caps['can_view_all_students']and not caps['can_view_scoped_students']

def test_denied_group_view_has_no_dashboard_all_buttons():
 codes={c for c,d in PERMISSION_BY_CODE.items()if d.resource==RES_PROFILES and d.action=='view'and d.scope=='global'}
 actor=AuthorizationContext(profile_id=185,is_active=True,permissions=frozenset(codes))
 from fastapi import HTTPException
 with pytest.raises(HTTPException)as error:svc.authorized_group_rows(actor,[dict(id=1,subdivision_id=10)],{'director'},set(),set(),scope='all')
 assert error.value.status_code==403

def test_historical_course_projection_cannot_move_future_master_group_to_old_year(monkeypatch):
 from copy import deepcopy
 monkeypatch.setattr(svc,'current_academic_year',lambda:'2026/2027')
 groups=[dict(id=1,title='ЭНБО-01-25',course=2,education_level='bachelor'),dict(id=2,title='ЭНМО-01-26',course=1,education_level='master'),dict(id=3,title='Архивная группа',course=5,education_level='bachelor')];before=deepcopy(groups)
 projected=svc.work_year_groups(groups,'2025/2026');assert [g['id']for g in projected]==[1,3]
 assert projected[0]['course']==1 and projected[1]['course']is None and groups==before

def test_current_year_projection_retains_verified_current_course(monkeypatch):
 monkeypatch.setattr(svc,'current_academic_year',lambda:'2026/2027')
 assert svc.work_year_groups([dict(id=1,title='ЭНБО-01-24',course=2,education_level='bachelor')],'2026/2027')[0]['course']==2
