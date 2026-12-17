from types import SimpleNamespace
from datetime import date
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from src.services import curator_dashboard as svc
from src.services.policy import AuthorizationContext,RES_GROUPS,RES_PROFILES
from src.permissions.catalog import PERMISSION_BY_CODE

def context(scope='curated',ids=(1,),deps=(10,),active=True):
 codes={c for c,d in PERMISSION_BY_CODE.items()if d.resource in {RES_GROUPS,RES_PROFILES}and d.action=='view'and d.scope==scope}
 return AuthorizationContext(profile_id=185,permissions=frozenset(codes),curated_group_ids=frozenset(ids),subdivision_ids=frozenset(deps),is_active=active)

def groups():
 return [dict(id=1,title='ЭНБО-01-26',subdivision_id=10,program_id=11,program_name='Программа НЭ',direction_name='Направление',direction_code='11.03.04',course=1,education_level='bachelor'),
 dict(id=2,title='ЭНМО-01-26',subdivision_id=10,program_id=12,program_name='Магистратура',direction_name='Другое',direction_code='11.04.04',course=1,education_level='master'),
 dict(id=3,title='ТКБО-01-26',subdivision_id=20,program_id=13,program_name='Чужое',direction_name='Дизайн',direction_code='54.03.01',course=2,education_level='bachelor')]

@pytest.mark.parametrize('scope',['curated','all'])
def test_inactive_denied(scope):
 with pytest.raises(HTTPException)as e:svc.authorized_group_rows(context(active=False),groups(),set(),set(),set(),scope=scope)
 assert e.value.status_code==403

def test_curator_cannot_switch_to_all_or_enumerate_other_groups():
 rows,caps=svc.authorized_group_rows(context(),groups(),{'curator'},{20},set(),scope='curated')
 assert [r['id']for r in rows]==[1] and not caps['can_view_all_students']and not caps['can_view_scoped_students']
 with pytest.raises(HTTPException):svc.authorized_group_rows(context(),groups(),{'curator'},{20},set(),scope='all')

def test_department_role_with_global_policy_still_limited_to_actual_department():
 rows,caps=svc.authorized_group_rows(context('global'),groups(),{'educational_work_responsible'},{10},set(),scope='all')
 assert [r['id']for r in rows]==[1,2]and caps['can_view_scoped_students']and not caps['can_view_all_students']
 assert caps['students_scope_label']=='Студенты кафедры'

def test_global_administration_retains_existing_global_policy():
 rows,caps=svc.authorized_group_rows(context('global'),groups(),{'director'},set(),set(),scope='all')
 assert len(rows)==3 and caps['can_view_all_students']and caps['can_view_all_groups']
 assert caps['students_scope_label']=='Все студенты'

def test_global_role_cannot_bypass_actual_group_view_acl():
 rows,caps=svc.authorized_group_rows(context('unit'),groups(),{'director'},set(),set(),scope='all')
 assert [g['id']for g in rows]==[1,2]and not caps['can_view_all_groups']

@pytest.mark.parametrize('field,value,status',[('group_ids',[3],403),('program_ids',[13],422),('courses',['bachelor:2'],422)])
def test_hostile_foreign_selectors_rejected_before_data_fetch(field,value,status):
 with pytest.raises(HTTPException)as e:svc.filtered_groups(groups()[:2],svc.StudentQuery(**{field:value}))
 assert e.value.status_code==status

@pytest.mark.parametrize('field',['group_ids','program_ids','courses'])
def test_explicit_empty_is_none_not_all(field):
 selected,options=svc.filtered_groups(groups(),svc.StudentQuery(**{field:[]}));assert selected==[]

def test_cascade_program_course_and_group_no_cross_program_widening():
 selected,options=svc.filtered_groups(groups(),svc.StudentQuery(program_ids=[11],courses=['master:1']))
 assert selected==[]and options['groups']==[]
 assert options['courses']==[{'id':'bachelor:1','title':'Бакалавриат: 1 курс'}]

@pytest.mark.parametrize('field',['profile_id','allowed_department_ids','curated'])
def test_client_cannot_inject_scope_or_principal(field):
 with pytest.raises(ValidationError):svc.StudentQuery(**{field:185})

@pytest.mark.parametrize('year',['2025/2027','2025-2026','1899/1900'])
def test_invalid_academic_year_rejected(year):
 with pytest.raises(ValidationError):svc.WorkQuery(academic_year=year)

@pytest.mark.parametrize('order',['asc','desc'])
def test_numeric_sort_nulls_last_and_stable_ties(order):
 rows=[{'id':3,'v':None},{'id':2,'v':9},{'id':4,'v':2},{'id':1,'v':9}]
 got=svc.ordered_rows(rows,lambda r:r['v'],order,lambda r:r['id'])
 assert got[-1]['id']==3 and [r['id']for r in got if r['v']==9]==[1,2]
 assert [r['v']for r in got[:-1]]==([2,9,9]if order=='asc'else[9,9,2])

class Result:
 def __init__(self,rows):self.rows=rows
 def scalars(self):return SimpleNamespace(all=lambda:list({r['study_group_id']for r in self.rows}))
 def mappings(self):return self
 def all(self):return self.rows
class Session:
 def __init__(self,rows):self.rows=rows;self.statements=[]
 async def execute(self,statement):self.statements.append(str(statement));return Result(self.rows)

async def scoped(*args):return groups()[:2],{'can_view_all_students':False}
@pytest.mark.asyncio
async def test_attendance_numeric_sort_all_matching_before_page_and_page_only_initiative(monkeypatch):
 rows=[dict(profile_id=i,full_name=f'Студент {i:03}',study_group_id=1,study_group_title='ЭНБО-01-26')for i in range(1,152)]
 session=Session(rows);calls=[]
 async def metrics(*args):return {(i,1):{'attendance_percent':i}for i in range(1,152)}
 async def totals(ids):calls.append(ids);return{i:0 for i in ids}
 monkeypatch.setattr(svc,'scoped_groups',scoped);monkeypatch.setattr(svc,'metrics_for_rows',metrics);monkeypatch.setattr(svc,'totals_for_ids',totals)
 result=await svc.students_query(session,context('unit'),svc.StudentQuery(sort='attendance_percent',order='desc',page=2,page_size=25))
 assert result['total']==151 and result['items'][0]['id']==126 and len(result['items'])==25
 assert calls==[list(range(102,127))]
 assert 'study_groups.id IN'in session.statements[0]
 assert set(result['items'][0])=={'id','full_name','study_group','academic_statistics'}

@pytest.mark.asyncio
async def test_initiative_sort_uses_all_matching_profiles_before_pagination(monkeypatch):
 rows=[dict(profile_id=i,full_name=f'Студент {i:03}',study_group_id=1,study_group_title='ЭНБО-01-26')for i in range(1,152)]
 async def metrics(*args):return{}
 async def totals(ids):return{i:i for i in ids}
 monkeypatch.setattr(svc,'scoped_groups',scoped);monkeypatch.setattr(svc,'metrics_for_rows',metrics);monkeypatch.setattr(svc,'totals_for_ids',totals)
 result=await svc.students_query(Session(rows),context('unit'),svc.StudentQuery(sort='initiative_points',order='desc',page_size=10))
 assert [r['id']for r in result['items']]==list(range(151,141,-1))

@pytest.mark.asyncio
async def test_empty_selection_no_student_stats_or_activity_requests(monkeypatch):
 async def fail(*args,**kw):raise AssertionError('No broadening/upstream fetch')
 monkeypatch.setattr(svc,'scoped_groups',scoped);monkeypatch.setattr(svc,'metrics_for_rows',fail);monkeypatch.setattr(svc,'activity_for_groups',fail)
 assert(await svc.students_query(Session([]),context('unit'),svc.StudentQuery(group_ids=[])))['total']==0
 assert(await svc.work_query(None,context(),svc.WorkQuery(group_ids=[])))['total']==0

@pytest.mark.asyncio
async def test_work_academic_boundary_foreign_upstream_rows_and_fullsort(monkeypatch):
 async def activity(session,ids,**kw):
  assert ids==[1]and kw['curator_id']==185
  return {'items':[dict(event_id=1,group_id=1,title='Б',date='2025-08-31'),dict(event_id=2,group_id=1,title='В',date='2025-09-01'),dict(event_id=3,group_id=1,title='А',date='2026-08-31'),dict(event_id=4,group_id=1,title='Г',date='2026-09-01'),dict(event_id=5,group_id=999,title='Чужой',date='2026-01-01')]}
 async def work_scoped(*args):
  rows=groups();rows[0]['title']='ЭНБО-01-25';return rows[:2],{}
 monkeypatch.setattr(svc,'scoped_groups',work_scoped);monkeypatch.setattr(svc,'activity_for_groups',activity)
 result=await svc.work_query(None,context(),svc.WorkQuery(academic_year='2025/2026',sort='title',order='asc',page_size=1))
 assert result['total']==2 and result['items'][0]['event_id']==3 and '2024/2025'in result['options']['academic_years']

@pytest.mark.asyncio
async def test_groups_sort_before_pagination(monkeypatch):
 monkeypatch.setattr(svc,'scoped_groups',scoped)
 got=await svc.groups_query(None,context(),svc.GroupsQuery(order='desc',page_size=1))
 assert got['total']==2 and got['items'][0]['id']==2


def test_education_duty_cannot_borrow_other_teaching_department():
 appointments=[SimpleNamespace(subdivision_id=10,position='Ответственный по воспитательной работе'),SimpleNamespace(subdivision_id=20,position='Доцент')]
 allowed=svc.assigned_departments({'educational_work_responsible'},{10,20},appointments,set())
 assert allowed=={10}
 rows,caps=svc.authorized_group_rows(context('global'),groups(),{'educational_work_responsible'},allowed,set(),scope='all')
 assert [r['id']for r in rows]==[1,2]
 assert svc.assigned_departments({'educational_work_responsible'},{10,20},appointments,{20})=={10,20}


def test_ambiguous_memberships_without_duty_proof_do_not_widen():
 assert svc.assigned_departments({'educational_work_responsible'},{10,20},[],set())==set()
 assert svc.assigned_departments({'deputy_department_head'},{10},[],set())=={10}
 assert svc.assigned_departments({'deputy_department_head'},{10,20},[],set())==set()


def test_acting_head_one_vacancy_among_multiple_memberships_is_not_duty_proof():
 assert svc.assigned_departments({'academic_acting_department_head'},{10,20},[],set(),{20})==set()
 assert svc.assigned_departments({'academic_acting_department_head'},{20},[],set(),{20})=={20}


def test_profile_scope_filters_student_facets_to_authorized_department():
 assert svc.student_groups(context('unit'),groups())==groups()  # Actual profile predicate is applied in SQL, not a new group-department rule.
 denied=context();denied.permissions=frozenset(c for c in denied.permissions if PERMISSION_BY_CODE[c].resource!=RES_PROFILES)
 with pytest.raises(HTTPException)as e:svc.student_groups(denied,groups())
 assert e.value.status_code==403

@pytest.mark.asyncio
async def test_actual_asgi_group_only_student_curator_cannot_read_student_directory(monkeypatch):
 from fastapi import FastAPI
 from httpx import AsyncClient,ASGITransport
 from src.api.routers import profiles
 app=FastAPI();app.include_router(profiles.router)
 ctx=context();ctx.permissions=frozenset(c for c in ctx.permissions if PERMISSION_BY_CODE[c].resource!=RES_PROFILES)
 async def auth():return ctx
 async def session():yield None
 async def forbidden(*args):raise AssertionError('Profile-view denial must precede catalog/metrics')
 app.dependency_overrides[profiles.get_authorization_context]=auth
 app.dependency_overrides[profiles.get_db_session]=session
 monkeypatch.setattr(svc,'scoped_groups',forbidden)
 async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test')as client:
  response=await client.post('/profiles/curator/students/query',json={})
 assert response.status_code==403


def test_group_global_director_without_profile_view_has_no_student_buttons():
 ctx=context('global');ctx.permissions=frozenset(c for c in ctx.permissions if PERMISSION_BY_CODE[c].resource!=RES_PROFILES)
 rows,caps=svc.authorized_group_rows(ctx,groups(),{'director'},set(),set(),scope='all')
 assert len(rows)==3 and caps['can_view_all_groups']
 assert not caps['can_view_all_students']and not caps['can_view_scoped_students']


def test_historical_work_course_uses_canonical_cohort_not_current_master_group():
 rows=groups();rows[0].update(title='ЭНБО-01-25',course=2);rows[1].update(title='ЭНМО-01-26',course=1)
 projected=svc.work_year_groups(rows[:2],'2025/2026')
 assert len(projected)==1 and projected[0]['course']==1 and projected[0]['course_basis']=='canonical_cohort_title'
 assert rows[0]['course']==2 and rows[1]['course']==1
 unknown=dict(rows[0],title='Нестандартная группа')
 assert svc.work_year_groups([unknown],'2025/2026')[0]['course']is None


def test_privileged_role_without_existing_group_acl_has_no_group_buttons():
 ctx=context('unit');ctx.permissions=frozenset(c for c in ctx.permissions if PERMISSION_BY_CODE[c].resource!=RES_GROUPS)
 rows,caps=svc.authorized_group_rows(ctx,groups(),{'department_head'},{10},set(),scope='curated')
 assert rows==[]and not caps['can_view_all_groups']and not caps['can_view_scoped_groups']
 with pytest.raises(HTTPException)as e:svc.authorized_group_rows(ctx,groups(),{'department_head'},{10},set(),scope='all')
 assert e.value.status_code==403
