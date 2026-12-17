"""Reconcile event rows against the single authoritative user directory."""
import logging
from src.db.models import MATCH_MANUAL, MATCH_MATCHED, MATCH_AMBIGUOUS, MATCH_NOT_FOUND
from src.services.users_client import UsersServiceError

logger=logging.getLogger(__name__)

async def reconcile_participants(event,users):
    from src.services.historical_participant_identity import historical_policy
    if historical_policy(event)is not None:
        # Historical source snapshots must never be replaced by current-group
        # directory data. Explicit normal reconcile queues owned source rechecks.
        return {'changed':0,'available':bool(users),'candidates':{},'historical_source_preserved':True}
    if not users or not event.participants:
        return {'changed':0,'available':bool(users),'candidates':{}}
    linked=[p for p in event.participants if p.is_resolved]
    try:
        profiles=[]
        profile_ids=sorted({p.profile_id for p in linked})
        for start in range(0,len(profile_ids),200):
            profiles.extend(await users.scope_profiles(profile_ids[start:start+200]))
        byid={r['profile_id']:r for r in profiles}
        # An existing identity is authoritative even after its name/group changes.
        # Match only rows that have no current profile; manual choices stay manual.
        rows=[p for p in event.participants if p.match_status!=MATCH_MANUAL and p.profile_id not in byid]
        matches=await users.match_participants([{'row_number':p.id,'full_name':p.full_name,'group_title':p.study_group_title} for p in rows]) if rows else []
    except UsersServiceError:
        logger.warning('Participant reconciliation deferred for event %s',event.id)
        return {'changed':0,'available':False,'candidates':{}}
    byrow={r['row_number']:r for r in matches}
    used={p.profile_id for p in linked if p.profile_id in byid or p.match_status==MATCH_MANUAL}
    changed=0
    candidates={}
    for p in sorted(rows,key=lambda p:p.id):
        match=byrow.get(p.id)
        if not match:
            continue
        status=match.get('match_status',MATCH_NOT_FOUND)
        pid=match.get('profile_id') if status==MATCH_MATCHED else None
        if pid in used:
            # Keep the source row in the report without duplicating a resolved identity.
            status,pid=MATCH_AMBIGUOUS,None
        if not pid and match.get('candidates'):
            candidates[str(p.row_number)]=match['candidates']
        before=(p.profile_id,p.match_status,p.full_name,p.study_group_id,p.study_group_title)
        p.profile_id,p.match_status=pid,status
        if pid:
            used.add(pid)
            p.full_name=match.get('full_name') or p.full_name
            p.study_group_id=match.get('study_group_id')
            p.study_group_title=match.get('study_group_title') or ''
        changed+=before!=(p.profile_id,p.match_status,p.full_name,p.study_group_id,p.study_group_title)
    for p in linked:
        canonical=byid.get(p.profile_id)
        if canonical:
            before=(p.full_name,p.study_group_id,p.study_group_title)
            p.full_name=canonical['full_name']
            p.study_group_id=canonical['study_group_id']
            p.study_group_title=canonical['study_group_title']
            changed+=before!=(p.full_name,p.study_group_id,p.study_group_title)
        elif p.match_status==MATCH_MANUAL:
            # A deleted directory profile is no longer a resolved identity.
            # Keep the available source text instead of inventing a replacement.
            p.profile_id=None
            p.match_status=MATCH_NOT_FOUND
            p.study_group_id=None
            changed+=1
    return {'changed':changed,'available':True,'candidates':candidates}
