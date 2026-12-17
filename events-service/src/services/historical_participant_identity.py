"""Explicit historical identities; never infer a group from current education."""
from copy import deepcopy
from hashlib import sha256
import json
from src.db.models import MATCH_MATCHED,MATCH_MANUAL
from src.services.memo_participants import metadata,snapshot,contribution
import asyncio

FLAG='allow_exact_historical_profile_identity'
VERSION='literal-active-student-profile-v1'
CONTEXT='_historical_identity_context_v1'
RESTORATIONS='_historical_group_snapshot_restorations_v1'

def fingerprint(value):return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def historical_policy(event):
    from src.services.documentary_evidence_application import policy_for
    from src.services.reported_roster_evidence import verify_reported_roster_coverage
    policy=policy_for(event)
    if policy is None or policy.get(FLAG)is not True or policy.get('allow_excel_authority_on_AI_failure')is not True:return None
    rows=policy.get('reported_roster_rows')
    if not isinstance(rows,list)or not rows or not verify_reported_roster_coverage(policy.get('reported_roster_proof'),[{'reported_source':r}for r in rows]):return None
    return policy

def _protected(event):
    return [p for p in event.participants if p.match_status==MATCH_MANUAL or p.source not in{'memo','documentary'}]

def _manual_state(event):
    return fingerprint([dict(id=p.id,**snapshot(p))for p in sorted(_protected(event),key=lambda p:p.id or 0)])

def _verified(match,row):
    return bool(isinstance(match,dict)and match.get('identity_mode')==VERSION and match.get('match_status')=='matched'
        and type(match.get('profile_id'))is int and match['profile_id']>0 and match.get('full_name')==row['full_name']
        and match.get('literal_full_name_verified')is True and match.get('active_student_profile_verified')is True
        and match.get('study_group_id')is None and match.get('study_group_title')==''and not match.get('candidates'))

async def link_exact_historical_identities(users,event,document,proposal):
    policy=historical_policy(event)
    from src.services.reported_excel_authority import valid_marker
    if policy is None or not valid_marker(event,document,proposal.get('excel_authority_proof')):return proposal
    method=getattr(users,'match_historical_identities',None)
    if not callable(method):return proposal
    sources={(r.get('sheet'),r.get('name_cell')):r for r in policy['reported_roster_rows']}
    if len(sources)!=len(policy['reported_roster_rows']):return proposal
    protected=_protected(event);manual_before=_manual_state(event);candidates={};provenance={r['row_number']:r for r in proposal['row_provenance']}
    for p in proposal['participants']:
        row=provenance.get(p.row_number);source=(row or{}).get('reported_source')or{}
        if (p.profile_id is not None or p.match_status==MATCH_MANUAL or not row or row.get('full_name')!=p.full_name
            or sources.get((source.get('sheet'),source.get('name_cell')))!=source or source.get('source_name')!=p.full_name
            or any(m.full_name==p.full_name for m in protected)):continue
        candidates[p.row_number]=(p,row)
    requests=[dict(row_number=n,full_name=p.full_name,group_title='')for n,(p,row)in candidates.items()]
    found=[]
    try:
        for start in range(0,len(requests),200):found.extend(await method(requests[start:start+200]))
    except Exception:
        return proposal # Preserve every raw row; directory failure never guesses.
    byrow={};duplicate=set()
    for match in found:
        if not isinstance(match,dict)or type(match.get('row_number'))is not int:continue
        n=match['row_number']
        if n in byrow:duplicate.add(n)
        byrow[n]=match
    used={p.profile_id for p in proposal['participants']if p.profile_id is not None}
    for n,(p,row)in candidates.items():
        match=byrow.get(n)
        if n in duplicate or not _verified(match,row):continue
        pid=match['profile_id']
        if pid in used or any(m.profile_id==pid for m in protected):continue
        proof=dict(schema='historical-literal-profile-identity-v1',profile_id=pid,literal_name=p.full_name,
            canonical_event_id=event.id,document_id=document.id,import_fingerprint=policy['fingerprint'],
            reported_source=deepcopy(row['reported_source']),historical_group_inferred=False,
            previous_match_status=p.match_status,previous_candidates_sha256=fingerprint(row.get('candidates')or[]))
        proof['proof_sha256']=fingerprint(proof)
        p.profile_id=pid;p.match_status=MATCH_MATCHED
        # Existing literal source group/GID is retained. Blank source means NULL,
        # even if the canonical student currently studies in a future-year group.
        if not p.study_group_title:p.study_group_id=None
        row.update(profile_id=pid,match_status=MATCH_MATCHED,study_group_id=p.study_group_id,historical_identity_proof=proof)
        used.add(pid)
    proposal['unresolved']=sum(p.profile_id is None for p in proposal['participants'])
    proposal[CONTEXT]=dict(manual_state_sha256=manual_before,import_fingerprint=policy['fingerprint'])
    return proposal

def identity_context_current(event,proposal):
    context=proposal.get(CONTEXT)
    if context is None:return True
    policy=historical_policy(event)
    return bool(policy and context==dict(manual_state_sha256=_manual_state(event),import_fingerprint=policy['fingerprint']))

def queue_historical_identity_reconciliation(session,event,*,actor=''):
    if historical_policy(event)is None or event.status=='cancelled'or event.review_status=='accepted':return 0
    from src.services.documentary_recognition_jobs import queue_documentary_recognition,KEY
    from src.services.reported_excel_authority import authority_for
    queued=0
    for document in event.documents:
        value=metadata(document);state=value.get(KEY)or{};digest=value.get('_source_sha256')
        if (document.kind not in{'memo','other'}or value.get('_confirmation_method')=='manual'
            or authority_for(event,digest)is None or state.get('source_sha256')!=digest
            or not(state.get('batches')or state.get('paid_intent')or value.get('_reported_excel_authority_v1'))):continue
        queued+=bool(queue_documentary_recognition(session,event,document,actor=actor,source_sha256=digest,explicit_retry=True))
    return queued

def _native_rows(content):
    """Read actual native table cells without rendering or model requests."""
    from types import SimpleNamespace
    from src.services.documentary_evidence import _native_numbered_rows
    import pymupdf
    with pymupdf.open(stream=content,filetype='pdf')as pdf:
        if not 0<len(pdf)<=120:return []
        pages=tuple(SimpleNamespace(number=i+1,text=p.get_text())for i,p in enumerate(pdf))
    source=SimpleNamespace(pdf=content,pages=pages)
    return [dict(row,page=page)for page,rows in _native_numbered_rows(source).items()for row in rows]

async def restore_owned_literal_groups(event,users,files):
    """Undo current-directory clobber only from an exact owned PDF row.

    Profile IDs are retained, never reassigned; source bytes and raw AI stay
    immutable. Ambiguous owners, manual rows, or missing native proof are skipped.
    """
    if historical_policy(event)is None or users is None or files is None:return 0
    if event.review_status=='accepted'or event.status=='cancelled':return 0
    from src.services.documentary_evidence_application import documentary_ownership,KEY as MARKER_KEY
    from src.services.reported_excel_authority import authority_for
    # Request-scoped indexes only. A document can own 971 rows; reparsing and
    # hashing that full JSON once per participant would be quadratic.
    candidates=[];documents={};owners={};markers={};row_indexes={};authorities={}
    for document in event.documents:
        value=metadata(document);documents[document.id]=value
        rows=(value.get('_memo_participants_v1')or{}).get('rows')or[]
        for entry in rows:
            if isinstance(entry,dict)and entry.get('managed')is True:owners.setdefault(entry.get('participant_id'),[]).append((document,entry))
    for p in event.participants:
        if p.profile_id is None or p.match_status!=MATCH_MATCHED or p.source not in{'memo','documentary'}:continue
        owned=owners.get(p.id,[])
        if len(owned)!=1:continue
        d,entry=owned[0];saved=entry.get('snapshot')or{};value=documents[d.id]
        if (value.get('_confirmation_method')=='manual'or not saved.get('study_group_title')
            or (p.study_group_id,p.study_group_title)==(saved.get('study_group_id'),saved['study_group_title'])
            or saved.get('source')!=p.source or saved.get('full_name')!=p.full_name):continue
        if d.id not in markers:
            markers[d.id]=documentary_ownership(d);row_indexes[d.id]={}
            for row in(markers[d.id]or{}).get('row_provenance',[]):row_indexes[d.id].setdefault((row.get('full_name'),row.get('group_title')),[]).append(row)
            authorities[d.id]=authority_for(event,value.get('_source_sha256'))
        rows=row_indexes[d.id].get((saved['full_name'],saved['study_group_title']),[])
        if markers[d.id]is None or len(rows)!=1 or authorities[d.id]is None:continue
        candidates.append((p,d,entry,rows[0]))
    if not candidates:return 0
    scoped=await users.scope_profiles(sorted({p.profile_id for p,d,e,r in candidates}));byid={r['profile_id']:r for r in scoped}
    exact=await users.match_historical_identities([dict(row_number=p.id,full_name=p.full_name,group_title='')for p,d,e,r in candidates]);identities={r['row_number']:r for r in exact}
    changed=0;native={}
    for p,d,entry,row in candidates:
        current=byid.get(p.profile_id);identity=identities.get(p.id)
        if (not current or current.get('full_name')!=p.full_name
            or(current.get('study_group_id'),current.get('study_group_title'))!=(p.study_group_id,p.study_group_title)
            or not _verified(identity,dict(full_name=p.full_name))or identity['profile_id']!=p.profile_id):continue
        saved=entry['snapshot'];digest=documents[d.id]['_source_sha256']
        if d.id not in native:
            response=await files.open_content(d.file_id)
            try:content=await response.aread()
            finally:await response.aclose()
            if not content or len(content)>32*1024*1024 or sha256(content).hexdigest()!=digest:continue
            native[d.id]=await asyncio.to_thread(_native_rows,content)
        matches=[r for r in native[d.id]if r['full_name']==p.full_name and r['group_title']==saved['study_group_title']]
        if len(matches)!=1:continue
        before=snapshot(p);p.study_group_id=saved.get('study_group_id');p.study_group_title=saved['study_group_title']
        value=documents[d.id];target=entry
        previous=deepcopy(target['snapshot']);target['snapshot']=snapshot(p)
        proof=dict(schema='owned-literal-historical-group-restoration-v1',participant_id=p.id,profile_id=p.profile_id,
            before=before,after=snapshot(p),previous_owned_snapshot=previous,source_document_id=d.id,
            source_file_id=d.file_id,source_sha256=digest,native_row=matches[0],profile_reassigned=False)
        proof['proof_sha256']=fingerprint(proof);value.setdefault(RESTORATIONS,[]).append(proof)
        document_marker=value[MARKER_KEY];document_marker.setdefault('historical_group_restoration_proofs',[]).append(proof['proof_sha256'])
        document_marker['proof_sha256']=fingerprint({k:v for k,v in document_marker.items()if k!='proof_sha256'})
        d.recognition_json=json.dumps(value,ensure_ascii=False);changed+=1
    return changed
