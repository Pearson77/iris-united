"""Literal canonical identity only; historical group is deliberately separate."""
from collections import defaultdict
from sqlalchemy import select,exists,or_,func
from src.db.models import Profile,ProfileAlias,ProfileRole,Role,BroadcastEnrollment

VERSION='literal-active-student-profile-v1'

async def match_historical_identities(session,rows):
    if len(rows)>2000:raise ValueError('Historical identity request exceeds2000')
    names={r.full_name for r in rows if isinstance(r.full_name,str)and r.full_name.strip()and len(r.full_name.split())>=2}
    student_role=exists(select(ProfileRole.profile_id).join(Role,Role.id==ProfileRole.role_id).where(
        ProfileRole.profile_id==Profile.id,Role.code.in_(['student','student_curator'])))
    verified_enrollment=exists(select(BroadcastEnrollment.profile_id).where(
        BroadcastEnrollment.profile_id==Profile.id,func.length(BroadcastEnrollment.source_sha256)==64))
    student=or_(Profile.study_group_id.is_not(None),student_role,verified_enrollment)
    canonical=~exists(select(ProfileAlias.profile_id).where(ProfileAlias.profile_id==Profile.id))
    # Include ineligible canonical names in the uniqueness check: an inactive
    # namesake or a staff-only namesake must not disappear from disambiguation.
    found=(await session.execute(select(Profile.id,Profile.full_name,Profile.is_active,
        student.label('student_evidence')).where(canonical,Profile.full_name.in_(names)).order_by(Profile.id))).mappings().all()if names else[]
    index=defaultdict(list)
    for p in found:index[p['full_name']].append(p)
    result=[]
    for row in rows:
        choices=index.get(row.full_name,[]);eligible=choices[0]if len(choices)==1 else None
        matched=bool(eligible and eligible['is_active']and eligible['student_evidence'])
        status='matched'if matched else'ambiguous'if len(choices)>1 else'not_found'
        result.append({'row_number':row.row_number,'full_name':row.full_name,'group_title':row.group_title,
            'match_status':status,'profile_id':eligible['id']if matched else None,
            'study_group_id':None,'study_group_title':'','candidates':[],
            'literal_full_name_verified':matched,'active_student_profile_verified':matched,
            'identity_mode':VERSION,'historical_group_verified':False,
            'eligibility_reason':'literal_unique_active_student'if matched else'canonical_namesakes'if len(choices)>1 else
                'inactive_profile'if eligible and not eligible['is_active']else'no_student_evidence'if eligible else'no_literal_profile'})
    return {'historical_identity_mode':VERSION,'items':result}
