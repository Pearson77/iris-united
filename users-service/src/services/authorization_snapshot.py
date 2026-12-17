"""Fresh scalar authorization snapshot: no Profile selectin relationship graph, no cache."""
from sqlalchemy import select,func
from src.db.models import (Profile,Account,Role,ProfileRole,RolePermission,Permission,ProfileSubdivision,CuratorGroup,StaffAppointment,Subdivision,StudyGroup,Direction,BroadcastEnrollment,SUBDIVISION_DEPARTMENT_TYPES)
from src.permissions.catalog import resolve_permissions,closure
from src.services.access_boundaries import bounded_permissions,DEPARTMENT_ROLES,GLOBAL_ROLES

async def authorization_snapshot(session,profile_id):
 row=(await session.execute(select(Profile.id,Profile.full_name,Profile.is_active,Profile.direct_permissions,Profile.denied_permissions,Profile.study_group_id,Profile.broadcast_education_allowed,Account.is_active.label('account_active')).outerjoin(Account,Account.profile_id==Profile.id).where(Profile.id==profile_id))).mappings().first()
 empty={'profile_id':profile_id,'found':False,'is_active':False,'permissions':[],'subdivision_ids':[],'curated_group_ids':[],'role_codes':[],'managed_subdivision_ids':[],'proactive_view_subdivision_ids':[],'science_view_subdivision_ids':[],'science_confirm_subdivision_ids':[],'role_level':0,'dialog_student_only':True,'dialog_subdivision_ids':[]}
 if row is None:return empty
 roles=(await session.execute(select(Role.id,Role.code,Role.level).join(ProfileRole,ProfileRole.role_id==Role.id).where(ProfileRole.profile_id==profile_id))).all()
 role_codes={r.code for r in roles};role_ids=[r.id for r in roles]
 grants=set(row['direct_permissions']or[])
 if role_ids:grants.update(await session.scalars(select(Permission.code).join(RolePermission,RolePermission.permission_id==Permission.id).where(RolePermission.role_id.in_(role_ids))))
 memberships=set(await session.scalars(select(ProfileSubdivision.subdivision_id).where(ProfileSubdivision.profile_id==profile_id)))
 curated=set(await session.scalars(select(CuratorGroup.study_group_id).where(CuratorGroup.profile_id==profile_id)))
 departments=(await session.execute(select(Subdivision.id,Subdivision.head_profile_id).where(Subdivision.type.in_(SUBDIVISION_DEPARTMENT_TYPES)))).all()
 department_ids={r.id for r in departments};heads={r.id for r in departments if r.head_profile_id==profile_id};vacant={r.id for r in departments if r.id in memberships and r.head_profile_id is None}
 appointments=(await session.execute(select(StaffAppointment.subdivision_id,StaffAppointment.position).where(StaffAppointment.profile_id==profile_id,StaffAppointment.subdivision_id.in_(department_ids)))).all()
 from src.services.curator_dashboard import assigned_departments
 managed=assigned_departments(role_codes,memberships&department_ids,appointments,heads,vacant)
 confirms=set(heads)
 if role_codes&{'academic_acting_department_head','academic_department_head','department_head'}and len(memberships&department_ids)==1 and len(vacant)==1:confirms|=vacant
 # Preserve educational affiliations used by legacy internal consumers.
 group_ids=set(await session.scalars(select(BroadcastEnrollment.study_group_id).where(BroadcastEnrollment.profile_id==profile_id)))if row['broadcast_education_allowed']else({row['study_group_id']}if row['study_group_id']else set())
 if group_ids:memberships.update(x for x in await session.scalars(select(func.coalesce(StudyGroup.subdivision_id,Direction.subdivision_id)).outerjoin(Direction,Direction.id==StudyGroup.direction_id).where(StudyGroup.id.in_(group_ids)))if x is not None)
 codes=bounded_permissions(grants,role_codes,curator=bool(curated));codes=resolve_permissions(codes,set(row['denied_permissions']or[]))
 active=bool(row['is_active']and row['account_active']is not False)
 study_department_id = None
 if active and row["study_group_id"]:
  study_department_id = await session.scalar(
   select(func.coalesce(StudyGroup.subdivision_id, Direction.subdivision_id))
   .outerjoin(Direction, Direction.id == StudyGroup.direction_id)
   .where(StudyGroup.id == row["study_group_id"])
  )
 return {**empty,"study_department_id":study_department_id,'found':True,'is_active':active,'full_name':row['full_name'],'permissions':sorted(codes)if active else[],'subdivision_ids':sorted(memberships),'curated_group_ids':sorted(curated),'role_codes':sorted(role_codes),'managed_subdivision_ids':sorted(managed),'proactive_view_subdivision_ids':sorted(managed),'science_view_subdivision_ids':sorted(managed),'science_confirm_subdivision_ids':sorted(confirms),'role_level':max((r.level for r in roles),default=0),'dialog_student_only':not(bool(role_codes&GLOBAL_ROLES)or'system.admin'in codes),'dialog_subdivision_ids':sorted(managed)if role_codes&DEPARTMENT_ROLES else[]}
