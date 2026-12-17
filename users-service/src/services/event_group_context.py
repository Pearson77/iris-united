"""Minimal group/curator facts, shared by activity views and report background jobs."""
from __future__ import annotations
import re
from sqlalchemy import select,func,exists
from src.db.models import SUBDIVISION_DEPARTMENT_TYPES
from src.db.models import StudyGroup,StudyGroupCloudFolder,Profile,ProfileAlias,CuratorGroup,ProfileRole,Role
from src.services.event_student_directory import _statement
from src.services.staff_appointments import appointment_refs


def folder_matches_curator(path: str, full_name: str) -> bool:
    parts=str(path or '').strip('/').split('/')
    names=str(full_name or '').split()
    if len(parts)<3 or len(names)<2:return False
    normalize=lambda value:re.sub(r'[^а-яa-z]', '',value.casefold().replace('ё','е'))
    folder=normalize(parts[-2]);expected=normalize(names[0]+''.join(x[0]for x in names[1:]))
    return folder==expected or folder==normalize(full_name)


async def group_context(session, group_ids):
    ids=sorted({int(x)for x in group_ids if int(x)>0})
    if not ids:return {'items':[]}
    groups=(await session.execute(select(StudyGroup.id,StudyGroup.title).where(StudyGroup.id.in_(ids)))).all()
    base=_statement([]).subquery()
    totals=dict((await session.execute(select(base.c.study_group_id,func.count(func.distinct(base.c.profile_id)))
        .where(base.c.study_group_id.in_(ids)).group_by(base.c.study_group_id))).all())
    folders={f.study_group_id:f for f in await session.scalars(select(StudyGroupCloudFolder).where(StudyGroupCloudFolder.study_group_id.in_(ids)))}
    is_teacher=exists(select(ProfileRole.profile_id).join(Role,Role.id==ProfileRole.role_id)
        .where(ProfileRole.profile_id==Profile.id,Role.code=='curator'))
    rows=(await session.execute(select(CuratorGroup.study_group_id,Profile.id,Profile.full_name,Profile.personal_folder_url)
        .join(Profile,Profile.id==CuratorGroup.profile_id).where(CuratorGroup.study_group_id.in_(ids),Profile.is_active.is_(True),is_teacher,
            ~exists(select(ProfileAlias.profile_id).where(ProfileAlias.profile_id==Profile.id)))
        .order_by(Profile.full_name,Profile.id))).all()
    appointments=await appointment_refs(session,[r.id for r in rows])
    priority=['И. о. заведующего кафедрой','Заведующий кафедрой','Профессор','Доцент','Старший преподаватель','Преподаватель','Ассистент']
    result={g.id:{'group_id':g.id,'title':g.title,'total':totals.get(g.id,0),'curators':[]}for g in groups}
    for row in rows:
        folder=folders.get(row.study_group_id)
        matched=bool(folder and folder_matches_curator(folder.cloud_path,row.full_name))
        jobs=[a for a in appointments.get(row.id,[])if a['subdivision_type'] in SUBDIVISION_DEPARTMENT_TYPES]
        job=min(jobs,key=lambda a:(priority.index(a['position'])if a['position']in priority else len(priority),a['subdivision_name']))if jobs else None
        result[row.study_group_id]['curators'].append({'profile_id':row.id,'full_name':row.full_name,
            'position':job['position']if job else 'Куратор учебной группы',
            'subdivision_name':job['subdivision_name']if job else '',
            'personal_folder_url':row.personal_folder_url or '',
            'group_cloud_path':folder.cloud_path if matched else '',
            'group_folder_url':folder.cloud_folder_url if matched else ''})
    for group in result.values():
        # Equal surname/initials are insufficient to choose between two teachers.
        destinations={c['group_folder_url']for c in group['curators']if c['group_folder_url']}
        for destination in destinations:
            matches=[c for c in group['curators']if c['group_folder_url']==destination]
            if len(matches)>1:
                for curator in matches:curator['group_folder_url']='';curator['group_cloud_path']=''
    return {'items':list(result.values())}
