"""Read-only curator dashboards. Every facet and row starts from server-authorized groups."""
from __future__ import annotations
from datetime import date
import re
from functools import cmp_to_key
from typing import Annotated,Literal
from pydantic import BaseModel,ConfigDict,Field,StrictInt,model_validator
from fastapi import HTTPException
from sqlalchemy import select,func
from src.db.models import SUBDIVISION_DEPARTMENT_TYPES
from src.db.models import (Profile,ProfileRole,Role,ProfileSubdivision,StaffAppointment,
 Subdivision,StudyGroup,Direction,DirectionProfile,AcademicStudentMetric,AcademicGroupReport)
from src.services.policy import RES_GROUPS,RES_PROFILES,ACT_VIEW
from src.repositories.profile_repository import ProfileRepository
from src.services.institute_curator_work import current_academic_year,academic_year_for,educational_work_position
from src.services.event_student_directory import _statement,natural_key
from src.services.event_activity import activity_for_groups
from src.services.academic_statistics import initiative_totals,metric_payload
from src.config import get_settings
PositiveID=Annotated[StrictInt,Field(gt=0)]
CourseID=Annotated[str,Field(pattern=r'^[a-z_]+:[1-9][0-9]?$')]
GLOBAL_ROLES={'director','deputy_director','academic_office','academic_office_head'}
DEPARTMENT_ROLES={'department_head','deputy_department_head','academic_department_head','academic_acting_department_head','educational_work_responsible'}
LEVEL_TITLES={'bachelor':'Бакалавриат','specialist':'Специалитет','master':'Магистратура','postgraduate':'Аспирантура'}
MAX_ROWS=50000

class DashboardQuery(BaseModel):
 model_config=ConfigDict(extra='forbid')
 scope:Literal['curated','all']='curated'
 search:str=Field(default='',max_length=200)
 program_ids:list[PositiveID]|None=Field(default=None,max_length=500)
 courses:list[CourseID]|None=Field(default=None,max_length=100)
 group_ids:list[PositiveID]|None=Field(default=None,max_length=500)
 page:int=Field(default=1,ge=1,le=100000)
 page_size:int=Field(default=50,ge=1,le=100)
class GroupsQuery(DashboardQuery):
 sort:Literal['title']='title'
 order:Literal['asc','desc']='asc'
class StudentQuery(DashboardQuery):
 sort:Literal['full_name','group','attendance_percent','attendance_points','average_brs','initiative_points']='full_name'
 order:Literal['asc','desc']='asc'
class WorkQuery(DashboardQuery):
 academic_year:str=Field(default_factory=current_academic_year,pattern=r'^\d{4}/\d{4}$')
 sort:Literal['date','title','event_type','level_title','group_title','participant_count','confirmation_count']='date'
 order:Literal['asc','desc']='desc'
 @model_validator(mode='after')
 def valid_year(self):
  start,end=map(int,self.academic_year.split('/'))
  if not 1900<=start<2200 or end!=start+1:raise ValueError('Укажите последовательный учебный год')
  return self

def course_key(g):return f"{g['education_level']}:{g['course']}"if g.get('education_level')and g.get('course')else None

def authorized_group_rows(context,groups,roles,staff_departments,head_departments,*,scope):
 """No client department/profile IDs participate in this authorization decision."""
 if not context.is_active or not context.profile_id:raise HTTPException(403,'Войдите в систему')
 privileged=context.is_system_admin or bool(roles&GLOBAL_ROLES)
 department_access=bool(roles&DEPARTMENT_ROLES)or bool(head_departments)
 can_all=(privileged or department_access and bool(staff_departments|head_departments)) and context.scope_for(RES_GROUPS,ACT_VIEW)in {'global','unit'}
 if scope=='all'and not can_all:raise HTTPException(403,'Просмотр всех студентов и групп недоступен')
 output=[]
 for g in groups:
  if not context.allows_group(g['subdivision_id'],g['id'],RES_GROUPS,ACT_VIEW):continue
  if scope=='curated':
   if g['id']not in context.curated_group_ids:continue
  elif not privileged and g['subdivision_id']not in staff_departments|head_departments:continue
  output.append(g)
 global_groups=can_all and privileged and context.is_global(RES_GROUPS,ACT_VIEW)
 profile_scope=context.scope_for(RES_PROFILES,ACT_VIEW)
 global_students=global_groups and profile_scope=='global'
 scoped_students=can_all and profile_scope in {'global','unit'}
 return output,{'can_view_all_students':global_students,'can_view_all_groups':global_groups,
  'can_view_scoped_students':scoped_students and not global_students,'can_view_scoped_groups':can_all and not global_groups,
  'students_scope_label':'Все студенты'if global_students else'Студенты кафедры',
  'groups_scope_label':'Все учебные группы'if global_groups else'Учебные группы кафедры'}

def assigned_departments(roles,memberships,appointments,heads,vacant=()):
 """A duty in one department cannot borrow an unrelated teaching appointment."""
 singleton=set(memberships)if len(memberships)==1 else set()
 education={r.subdivision_id for r in appointments if educational_work_position(r.position)}
 deputy={r.subdivision_id for r in appointments if re.match(r'^(?:заместител[ья]|зам\.)\s+(?:заведующ[а-я]*|зав\.)\s+каф',str(r.position or'').strip().casefold())}
 output=set(heads)
 if 'educational_work_responsible'in roles or education:output|=education or(singleton if 'educational_work_responsible'in roles else set())
 if 'deputy_department_head'in roles:output|=deputy or singleton
 if roles&{'department_head','academic_department_head'}:output|=set(heads)or singleton
 if 'academic_acting_department_head'in roles and len(memberships)==1 and len(vacant)==1:output|=set(vacant)
 return output

async def scoped_groups(session,context,scope):
 if not context.is_active or not context.profile_id:raise HTTPException(403,'Войдите в систему')
 if await session.scalar(select(Profile.is_active).where(Profile.id==context.profile_id))is not True:raise HTTPException(403,'Профиль недоступен')
 roles=set(await session.scalars(select(Role.code).join(ProfileRole,ProfileRole.role_id==Role.id).where(ProfileRole.profile_id==context.profile_id)))
 departments=set(await session.scalars(select(Subdivision.id).join(ProfileSubdivision,ProfileSubdivision.subdivision_id==Subdivision.id).where(ProfileSubdivision.profile_id==context.profile_id,Subdivision.type.in_(SUBDIVISION_DEPARTMENT_TYPES))))
 heads=set(await session.scalars(select(Subdivision.id).where(Subdivision.type.in_(SUBDIVISION_DEPARTMENT_TYPES),Subdivision.head_profile_id==context.profile_id)))
 appointments=(await session.execute(select(StaffAppointment.subdivision_id,StaffAppointment.position).join(Subdivision,Subdivision.id==StaffAppointment.subdivision_id).where(StaffAppointment.profile_id==context.profile_id,Subdivision.type.in_(SUBDIVISION_DEPARTMENT_TYPES)))).all()
 vacant=set()
 if 'academic_acting_department_head'in roles:
  vacant=set(await session.scalars(select(Subdivision.id).where(Subdivision.id.in_(departments),Subdivision.head_profile_id.is_(None))))
 allowed_departments=assigned_departments(roles,departments,appointments,heads,vacant)
 if any(educational_work_position(r.position)for r in appointments):roles.add('educational_work_responsible')
 if 'academic_acting_department_head'in roles and len(departments)==1 and len(vacant)==1:roles.add('department_head')
 departments=allowed_departments
 department=func.coalesce(StudyGroup.subdivision_id,Direction.subdivision_id)
 program=func.coalesce(StudyGroup.profile_id,Direction.catalog_profile_id)
 rows=(await session.execute(select(StudyGroup.id,StudyGroup.title,StudyGroup.course,StudyGroup.education_level,
  department.label('subdivision_id'),program.label('program_id'),Direction.id.label('direction_id'),Direction.code.label('direction_code'),Direction.name.label('direction_name'),
  func.coalesce(DirectionProfile.name,'').label('program_name')).join(Direction,Direction.id==StudyGroup.direction_id).outerjoin(DirectionProfile,DirectionProfile.id==program))).mappings().all()
 return authorized_group_rows(context,[dict(r)for r in rows],roles,departments,heads,scope=scope)

def filtered_groups(groups,body):
 available_ids={g['id']for g in groups};programs={g['program_id']for g in groups if g['program_id']is not None};courses={course_key(g)for g in groups if course_key(g)}
 if body.group_ids is not None and not set(body.group_ids)<=available_ids:raise HTTPException(403,'Учебная группа вне вашей зоны доступа')
 if body.program_ids is not None and not set(body.program_ids)<=programs:raise HTTPException(422,'Программа недоступна в выбранной области')
 if body.courses is not None and not set(body.courses)<=courses:raise HTTPException(422,'Курс недоступен в выбранной области')
 by_program=[g for g in groups if body.program_ids is None or g['program_id']in body.program_ids]
 by_course=[g for g in by_program if body.courses is None or course_key(g)in body.courses]
 selected=[g for g in by_course if body.group_ids is None or g['id']in body.group_ids]
 program_options={g['program_id']:{'id':g['program_id'],'title':' · '.join(x for x in [g.get('direction_code'),g.get('program_name')or g.get('direction_name')]if x)}for g in groups if g['program_id']is not None}
 course_options={course_key(g):{'id':course_key(g),'title':f"{LEVEL_TITLES.get(g['education_level'],g['education_level'])}: {g['course']} курс"}for g in by_program if course_key(g)}
 return selected,{'programs':sorted(program_options.values(),key=lambda r:(r['title'],r['id'])),'courses':sorted(course_options.values(),key=lambda r:natural_key(r['id'])),'groups':[{'id':g['id'],'title':g['title']}for g in sorted(by_course,key=lambda g:(natural_key(g['title']),g['id']))]}

def ordered_rows(rows,key,order,tie):
 def compare(a,b):
  x,y=key(a),key(b)
  if x is None or y is None:
   if x is None and y is not None:return 1
   if y is None and x is not None:return -1
  elif x!=y:return (-1 if x<y else 1)*(-1 if order=='desc'else 1)
  return (tie(a)>tie(b))-(tie(a)<tie(b))
 return sorted(rows,key=cmp_to_key(compare))

def page_result(rows,body,options,capabilities):
 start=(body.page-1)*body.page_size
 return {'items':rows[start:start+body.page_size],'total':len(rows),'page':body.page,'page_size':body.page_size,'options':options,'capabilities':capabilities}

async def groups_query(session,context,body):
 groups,caps=await scoped_groups(session,context,body.scope);groups,options=filtered_groups(groups,body)
 search=body.search.strip().casefold().replace('ё','е')
 rows=[g for g in groups if not search or search in g['title'].casefold().replace('ё','е')]
 rows=ordered_rows(rows,lambda g:natural_key(g['title']),body.order,lambda g:g['id'])
 return page_result(rows,body,options,caps)

async def metrics_for_rows(session,rows):
 if not rows:return {}
 pairs={(r['profile_id'],r['study_group_id'])for r in rows}
 metrics=(await session.execute(select(AcademicStudentMetric,AcademicGroupReport,StudyGroup.title)
  .join(AcademicGroupReport,AcademicGroupReport.study_group_id==AcademicStudentMetric.study_group_id)
  .join(StudyGroup,StudyGroup.id==AcademicStudentMetric.study_group_id)
  .where(AcademicStudentMetric.profile_id.in_({p for p,g in pairs}),AcademicStudentMetric.study_group_id.in_({g for p,g in pairs}),AcademicGroupReport.report_date>=get_settings().academic_reports_not_before))).all()
 return {(m.profile_id,m.study_group_id):metric_payload(m,report,title)for m,report,title in metrics if(m.profile_id,m.study_group_id)in pairs}

async def totals_for_ids(ids):
 result={}
 for start in range(0,len(ids),500):
  values=await initiative_totals(ids[start:start+500])
  if values is None:return None
  result.update(values)
 return result

def student_groups(context,groups):
 scope=context.scope_for(RES_PROFILES,ACT_VIEW)
 if not context.is_active or scope not in {'global','unit','curated'}:raise HTTPException(403,'Просмотр списка студентов недоступен')
 return [g for g in groups if scope!='curated'or g['id']in context.curated_group_ids]

def student_statement(context,ids):
 statement=_statement([]).where(StudyGroup.id.in_(ids))
 if context.scope_for(RES_PROFILES,ACT_VIEW)=='unit':statement=statement.where(ProfileRepository._scope_condition(sorted(context.subdivision_ids)))
 if context.scope_for(RES_PROFILES,ACT_VIEW)=='curated':statement=statement.where(StudyGroup.id.in_(sorted(context.curated_group_ids)))
 return statement

async def students_query(session,context,body):
 student_groups(context,[])  # Deny group-only viewers before any directory query.
 groups,caps=await scoped_groups(session,context,body.scope);groups=student_groups(context,groups)
 if groups and context.scope_for(RES_PROFILES,ACT_VIEW)=='unit':
  # Facets use the SAME profile predicate as the existing directory, including
  # authorized cross-department enrollments; group-view alone never opens FIO.
  visible=set((await session.execute(student_statement(context,[g['id']for g in groups]).with_only_columns(StudyGroup.id.label('study_group_id')).distinct())).scalars().all())
  groups=[g for g in groups if g['id']in visible]
 groups,options=filtered_groups(groups,body);ids=[g['id']for g in groups]
 if not ids:return page_result([],body,options,caps)
 statement=student_statement(context,ids)
 if body.search.strip():
  escaped=body.search.strip().replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
  statement=statement.where(Profile.full_name.ilike('%'+escaped+'%',escape='\\'))
 rows=[dict(r)for r in(await session.execute(statement.limit(MAX_ROWS+1))).mappings().all()]
 if len(rows)>MAX_ROWS:raise HTTPException(422,'Уточните фильтры списка студентов')
 metrics=await metrics_for_rows(session,rows)
 all_totals=await totals_for_ids(sorted({r['profile_id']for r in rows}))if body.sort=='initiative_points'else None
 def key(r):
  if body.sort=='full_name':return r['full_name'].casefold().replace('ё','е')
  if body.sort=='group':return natural_key(r['study_group_title'])
  if body.sort=='initiative_points':return all_totals.get(r['profile_id'])if all_totals is not None else None
  return(metrics.get((r['profile_id'],r['study_group_id']))or{}).get(body.sort)
 rows=ordered_rows(rows,key,body.order,lambda r:(r['full_name'].casefold(),r['profile_id'],r['study_group_id']))
 result=page_result(rows,body,options,caps)
 totals=all_totals if body.sort=='initiative_points'else await totals_for_ids(sorted({r['profile_id']for r in result['items']}))
 result['items']=[{'id':r['profile_id'],'full_name':r['full_name'],'study_group':{'id':r['study_group_id'],'title':r['study_group_title']},
  'academic_statistics':{'metrics':metrics.get((r['profile_id'],r['study_group_id'])),'initiative_points':totals.get(r['profile_id'])if totals is not None else None}}for r in result['items']]
 return result

def work_year_groups(groups,academic_year):
 """Read-only historical class projection; never substitute a present master group."""
 start=int(academic_year[:4]);current=int(current_academic_year()[:4]);out=[]
 for group in groups:
  row=dict(group);match=re.fullmatch(r'.+-[0-9]{2}-([0-9]{2})',group['title'])
  cohort=2000+int(match.group(1))if match and group.get('education_level')in LEVEL_TITLES else None
  if cohort is not None and start<cohort:continue
  if start==current:row['course_basis']='current_group'
  elif cohort is not None and 2000<=cohort<=current and start>=cohort:
   row['course']=start-cohort+1;row['course_basis']='canonical_cohort_title'
  else:row['course']=None;row['course_basis']='unknown_historical_course'
  out.append(row)
 return out

async def work_query(session,context,body):
 groups,caps=await scoped_groups(session,context,body.scope);groups=work_year_groups(groups,body.academic_year);selected,options=filtered_groups(groups,body)
 options['course_basis']='academic_year; canonical cohort title for historical years, current group course for current year'
 lookup={g['id']:g for g in selected}
 # Existing projection/ACL is unchanged; self mode limits own confirmations.
 items=[];ids=sorted(lookup)
 for start in range(0,len(ids),500):
  data=await activity_for_groups(session,ids[start:start+500],curator_id=context.profile_id if body.scope=='curated'else None);items.extend(data['items'])
 all_items=[r for r in items if r.get('group_id')in lookup]
 options['academic_years']=sorted({academic_year_for(date.fromisoformat(r['date']))for r in all_items}|{body.academic_year,current_academic_year()},reverse=True)
 search=body.search.strip().casefold().replace('ё','е');rows=[]
 for r in all_items:
  if academic_year_for(date.fromisoformat(r['date']))!=body.academic_year:continue
  if search and search not in r['title'].casefold().replace('ё','е'):continue
  rows.append(r)
 key=lambda r:natural_key(str(r.get(body.sort)or''))if body.sort in {'title','event_type','level_title','group_title'}else r.get(body.sort)
 rows=ordered_rows(rows,key,body.order,lambda r:(r['event_id'],r['group_id']))
 return page_result(rows,body,options,caps)
