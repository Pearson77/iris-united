"""Consolidate one immutable Excel occurrence with source-backed literal group.

Caller holds the event lock and validates incoming authority/source bytes.
Indexes are request-local; raw PDF/AI/Excel readings remain unchanged.
"""
from collections import Counter,defaultdict
from copy import deepcopy
from hashlib import sha256
import asyncio,json
from src.services.memo_participants import metadata,snapshot,KEY as OWNED
LEDGER='_source_group_enrichment_v1'
def norm(v):return' '.join((v or'').casefold().replace('ё','е').split())
def cell(row):return tuple(row.get(k)for k in ('source_sha256','sheet','name_cell','excel_row','event_cell','source_event_title','source_name'))
def native_rows(content):
 from types import SimpleNamespace as NS
 from src.services.documentary_evidence import _native_numbered_rows
 import pymupdf
 with pymupdf.open(stream=content,filetype='pdf')as pdf:
  if not 0<len(pdf)<=120:return[]
  pages=tuple(NS(number=i+1,text=p.get_text())for i,p in enumerate(pdf));rows=_native_numbered_rows(NS(pdf=content,pages=pages));result=[]
  for page,values in rows.items():
   geometry={}
   for table in pdf[page-1].find_tables().tables:
    for i,cells in enumerate(table.extract()):
     for row in values:
      if norm(row['full_name'])in {norm(c)for c in cells}and norm(row['group_title'])in {norm(c)for c in cells}:
       geometry[(norm(row['full_name']),norm(row['group_title']))]=dict(bbox_points=list(table.rows[i].bbox),raw_cells=cells)
   for row in values:result.append(dict(row,page=page,page_text_sha256=sha256(pages[page-1].text.encode()).hexdigest(),**geometry.get((norm(row['full_name']),norm(row['group_title'])),{})))
 return result
def identity_verified(answer,name,pid):
 return bool(isinstance(answer,dict)and answer.get('identity_mode')=='literal-active-student-profile-v1'
  and answer.get('match_status')=='matched'and type(answer.get('profile_id'))is int and answer['profile_id']>0 and answer['profile_id']==pid and answer.get('full_name')==name
  and answer.get('literal_full_name_verified')is True and answer.get('active_student_profile_verified')is True
  and answer.get('study_group_id')is None and answer.get('study_group_title')==''and not answer.get('candidates'))

async def enrich_owned_source_groups(session,event,document,proposal,policy,*,users_client=None,files_client=None):
 from src.services.documentary_evidence_application import documentary_ownership
 from src.services.reported_excel_authority import KEY,valid_marker
 from src.services.reported_roster_evidence import verify_reported_roster_coverage
 raw=policy.get('reported_roster_rows',[]);counts=Counter(norm(r.get('source_name'))for r in raw)
 sources={cell(r):r for r in raw};records=defaultdict(list);owner_cells=Counter();owners=defaultdict(list);documents={};legacy={};by_name=defaultdict(list);incoming=defaultdict(list)
 for p in event.participants:by_name[norm(p.full_name)].append(p)
 for p in proposal['participants']:incoming[norm(p.full_name)].append(p)
 for doc in event.documents:
  meta=metadata(doc);marker=documentary_ownership(doc);documents[doc.id]=(doc,meta)
  for entry in(meta.get(OWNED)or{}).get('rows',[]):
   if isinstance(entry,dict):owners[entry.get('participant_id')].append((doc,entry))
  if (marker is None or marker.get('event_id')!=event.id or marker.get('import_fingerprint')!=policy['fingerprint']
      or meta.get('_confirmation_method')=='manual'):continue
  rows=marker.get('row_provenance',[]);verified=valid_marker(event,doc,meta.get(KEY))
  if not verified:
   digest=meta.get('_source_sha256');mapping=(policy.get('source_documents')or{}).get(digest)or{}
   if (not files_client or marker.get('original_sha256')not in policy['source_sha256s']
       or not(digest in policy['source_sha256s']or mapping.get('original_sha256')==marker.get('original_sha256'))
       or not verify_reported_roster_coverage(policy.get('reported_roster_proof'),rows)):continue
   response=await files_client.open_content(doc.file_id)
   try:content=await response.aread()
   finally:await response.aclose()
   if not content or len(content)>32*1024*1024 or sha256(content).hexdigest()!=digest:continue
   native=await asyncio.to_thread(native_rows,content)
   legacy[doc.id]={(norm(r['full_name']),norm(r['group_title'])):dict(document_id=doc.id,file_id=doc.file_id,source_sha256=digest,native_row=r)for r in native}
  for row in rows:
   source=row.get('reported_source')or{}
   if sources.get(cell(source))==source:
    records[(norm(row.get('full_name')),cell(source))].append((doc,row));owner_cells[(doc.id,norm(row.get('full_name')),cell(source))]+=1
 for row in proposal['row_provenance']:
  source=row.get('reported_source')or{}
  if sources.get(cell(source))==source:records[(norm(row.get('full_name')),cell(source))].append((document,row))
 candidates=[]
 for source in raw:
  name=norm(source.get('source_name'));people=by_name.get(name,[]);proposed=incoming.get(name,[])
  if not name or counts[name]!=1 or not proposed:continue
  evidence=records.get((name,cell(source)),[]);groups={}
  for doc,row in evidence:
   group=row.get('group_title');literal=(row.get('AI_literal_row_verified')is True and row.get('source_origin')in {'pdf_row_excel_actuality','ai_scan'}
    and type(row.get('page'))is int and norm(group)in norm(row.get('quote'))and name in norm(row.get('quote')))
   if group and(literal or(name,norm(group))in legacy.get(doc.id,set())):groups[norm(group)]=group
  if len(groups)!=1:continue
  group_key,group=next(iter(groups.items()))
  if any(p.source not in {'memo','documentary'}or p.match_status=='manual'or norm(p.study_group_title)not in {'',group_key}for p in people+proposed):continue
  pids={p.profile_id for p in people+proposed if p.profile_id is not None}
  gids={p.study_group_id for p in people+proposed if norm(p.study_group_title)==group_key and p.study_group_id is not None}
  if len(pids)>1 or len(gids)>1:continue
  refs=[];safe=True
  for p in people:
   refs.extend(owners.get(p.id,[]))
   if not owners.get(p.id):safe=False
   for doc,entry in owners.get(p.id,[]):
    if entry.get('managed')is not True or entry.get('snapshot')!=snapshot(p)or owner_cells[(doc.id,name,cell(source))]!=1:safe=False
  if safe:candidates.append((source,name,people,proposed,evidence,group,next(iter(gids),None),next(iter(pids),None),refs))
 requests=[dict(row_number=i,full_name=source['source_name'],group_title='')for i,(source,name,people,proposed,evidence,group,gid,pid,refs)in enumerate(candidates)if pid is not None]
 identities={}
 if requests and users_client and callable(getattr(users_client,'match_historical_identities',None)):
  answers=[]
  try:
   for start in range(0,len(requests),200):answers.extend(await users_client.match_historical_identities(requests[start:start+200]))
  except Exception:answers=[]
  seen=Counter(r.get('row_number')for r in answers if isinstance(r,dict))
  identities={r['row_number']:r for r in answers if isinstance(r,dict)and seen[r.get('row_number')]==1}
 for i,(source,name,people,proposed,evidence,group,gid,pid,refs)in enumerate(candidates):
  if pid is not None and not identity_verified(identities.get(i),source['source_name'],pid):continue
  for p in proposed:
   p.profile_id=pid;p.match_status='matched'if pid is not None else p.match_status
   if not p.study_group_title:p.study_group_title=group;p.study_group_id=gid
  if not people:continue
  survivor=min(people,key=lambda p:p.id);before=[dict(id=p.id,**snapshot(p))for p in people]
  if len(people)==1 and survivor.study_group_title and survivor.profile_id==pid:continue
  survivor.profile_id=pid;survivor.match_status='matched'if pid is not None else survivor.match_status
  survivor.study_group_title=group;survivor.study_group_id=gid;deleted={p.id for p in people if p is not survivor};ids={p.id for p in people}
  proof=dict(schema='source-group-enrichment-v1',event_id=event.id,import_fingerprint=policy['fingerprint'],reported_source=deepcopy(source),before=before,
   after=dict(id=survivor.id,**snapshot(survivor)),identity_verification=deepcopy(identities.get(i)),literal_group_evidence=[dict(document_id=d.id,row=deepcopy(r),native_readback=deepcopy(legacy.get(d.id,{}).get((name,norm(group)))))for d,r in evidence if norm(r.get('group_title'))==norm(group)])
  for doc in {d.id:d for d,_ in refs}.values():
   meta=documents[doc.id][1];seen=set();updated=[]
   for entry in meta[OWNED]['rows']:
    if entry.get('participant_id')in ids:entry=dict(entry,participant_id=survivor.id,snapshot=snapshot(survivor))
    if entry.get('participant_id')not in seen:updated.append(entry);seen.add(entry.get('participant_id'))
   meta[OWNED]['rows']=updated;meta.setdefault(LEDGER,[]).append(deepcopy(proof));doc.recognition_json=json.dumps(meta,ensure_ascii=False)
  for p in list(event.participants):
   if p.id in deleted:event.participants.remove(p);await session.delete(p)
 proposal['unresolved']=sum(p.profile_id is None for p in proposal['participants'])
 await session.flush()
