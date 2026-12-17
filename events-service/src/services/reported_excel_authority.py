"""User-authorized missing-only Excel authority after a server OCR failure.

No model requests and no participant/database writes. Literal PDF rows that can
still be independently grounded survive; the rest has explicit Excel origin.
"""
from collections import Counter
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json,re
from src.services.automatic_document_application import norm,title_matches
from src.services.documentary_evidence_application import policy_for
from src.services.reported_roster_evidence import verify_reported_roster_coverage

KEY='_reported_excel_authority_v1'
SCHEMA='reported-excel-authority-v1'
def fingerprint(value):return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def authority_for(event,digest):
 policy=policy_for(event)
 if policy is None or policy.get('allow_excel_authority_on_AI_failure')is not True:return None
 rows=policy.get('reported_roster_rows');proof=policy.get('reported_roster_proof')
 if not isinstance(rows,list)or not rows or len(rows)>5000 or not verify_reported_roster_coverage(proof,[{'reported_source':r}for r in rows]):return None
 if not all(title_matches(event.title,r.get('source_event_title'))for r in rows):return None
 if digest in policy['source_sha256s']:return policy
 mapping=(policy.get('source_documents')or{}).get(digest)
 if not isinstance(mapping,dict)or mapping.get('original_sha256')not in policy['source_sha256s']:return None
 pages=mapping.get('source_pages')
 if not isinstance(pages,list)or not pages or any(type(p)is not int or p<1 for p in pages)or pages!=sorted(set(pages)):return None
 return policy

def _grounded_fact(source,raw,field):
 from src.services.documentary_evidence import Fact,_literal,_order_kind_inflection,grounded_date_range
 try:fact=Fact.model_validate(raw)
 except Exception:return None
 page=next((p for p in source.pages if p.number==fact.page),None)
 if page is None or(page.text.strip()and not _literal(fact.quote,page.text)):return None
 if not _literal(fact.value,fact.quote)and not(field=='order_kind'and _order_kind_inflection(fact.value,fact.quote)):
  if field not in {'event_on','order_date'}:return None
  dates=grounded_date_range(fact.quote)
  from src.services.document_recognition import normalize_date
  if dates is None or normalize_date(fact.value)!=dates[0]or(field=='order_date'and dates[0]!=dates[1]):return None
 return fact.model_dump()

def _grounded_people(source,raw_people):
 from src.services.documentary_evidence import PersonEvidence,_literal,_native_numbered_rows
 if not isinstance(raw_people,list):return[]
 if len(raw_people)>500:raise ValueError('Список кэша превышает ограничение одного диапазона; исходные данные не обрезаны')
 pages={p.number:p for p in source.pages};native=None;people=[]
 for raw in raw_people if isinstance(raw_people,list)else[]:
  try:person=PersonEvidence.model_validate(raw)
  except Exception:continue
  page=pages.get(person.page)
  if page is None or not any(c.isalpha()for c in person.full_name)or norm(person.full_name)in {'фио','неизвестно','нет данных','студент','участник'}:continue
  if not _literal(person.full_name,person.quote)or(page.text.strip()and not _literal(person.quote,page.text)):continue
  if person.group_title and not _literal(person.group_title,person.quote):
   if native is None:native=_native_numbered_rows(source)
   choices=[row for row in native.get(person.page,[])if norm(row['full_name'])==norm(person.full_name)]
   if len(choices)!=1 or norm(choices[0]['group_title'])!=norm(person.group_title):continue
  people.append(person.model_dump())
 return people

def grounded_cached_sections(content,state):
 """Salvage fields/people separately; never claim whole-document validation."""
 from src.services.documentary_evidence import prepare_evidence_source,MAX_BATCH_PAGES
 sections=[];errors=[]
 for key,cache in (state.get('batches')or{}).items():
  try:
   pages=[int(v)for v in key.split(',')]
   if not pages or len(pages)>MAX_BATCH_PAGES or pages!=sorted(set(pages)):raise ValueError('Некорректный диапазон кэша')
   source=prepare_evidence_source(content,selected_pages=pages)
   if not isinstance(cache,dict)or not re.fullmatch('[a-f0-9]{64}',cache.get('cache_key','')):raise ValueError('Нет отпечатка исходного запроса ИИ')
   answer=cache.get('answer');rawsections=answer.get('sections',[])if isinstance(answer,dict)else[]
   sane=sorted(p for s in rawsections if isinstance(s,dict)for p in s.get('pages',[]))==pages
   for index,raw in enumerate(rawsections):
    if not isinstance(raw,dict):continue
    declared=raw.get('pages')or[]
    if not declared or any(type(p)is not int or p not in pages for p in declared):continue
    section=dict(section_id='cached_'+key.replace(',','_')+'_'+str(index),role=raw.get('role','unknown'),pages=declared,
     participants=[person for person in _grounded_people(source,raw.get('participants'))if person['page']in declared],structurally_sane=sane)
    for field in ['document_title','event_title','event_on','actuality','author_department','order_kind','order_number','order_date']:
     fact=_grounded_fact(source,raw.get(field),field);section[field]=fact if fact is not None and fact['page']in declared else None
    sections.append(section)
  except Exception as exc:errors.append(str(exc)[:300])
 return sections,errors

def prepare_failure_proposal(event,document,content,state,error,*,sections=None,verified_order_context=None):
 """Original workbook occurrences plus safe PDF additions; no guessed groups."""
 from src.services.memo_participants import metadata
 from src.services.documentary_evidence import VERSION
 digest=sha256(content).hexdigest();policy=authority_for(event,digest)
 if policy is None:return None
 if state.get('source_sha256')!=digest or metadata(document).get('_source_sha256')!=digest:return None
 import pymupdf
 with pymupdf.open(stream=content,filetype='pdf')as pdf:count=len(pdf)
 if count<1:return None
 mapping=(policy.get('source_documents')or{}).get(digest)
 if digest in policy['source_sha256s']:mapping=dict(original_sha256=digest,source_pages=list(range(1,count+1)))
 if mapping is None or len(mapping['source_pages'])!=count:return None
 sections,cache_errors=grounded_cached_sections(content,state)if sections is None else(sections,[])
 recognized=dict(status='partial_source_grounding',source=dict(original_sha256=digest,source_pages=count,selected_pages=list(range(1,count+1))),sections=sections)
 # Grounded source contradictions remain explicit; missing/ungrounded model
 # values are not substituted into fake OCR facts.
 from src.services.reported_basis_evidence import missing_only_projection
 projection=missing_only_projection(event,recognized,verified_order_context=verified_order_context);conflicts=deepcopy(projection['conflicts'])if projection else[]
 reported=Counter(norm(row['source_name'])for row in policy['reported_roster_rows']);pdfrows=[]
 for section in sections:
  from src.services.reported_roster_evidence import _qualified_section_title
  title=(section.get('event_title')or{}).get('value');identity_ok=not title or _qualified_section_title(event,section,recognized,verified_order_context)
  if not identity_ok:
   conflicts.append(dict(section_id=section['section_id'],field='event_title',PDF_value=title,status='needs_review'));continue
  if projection is None:
   from src.services.document_recognition import normalize_date,normalize_number
   day=(section.get('event_on')or{}).get('value')
   if section['role']in {'signed_memo','participation_report','participant_results'}and day and event.held_on is not None and normalize_date(day)!=event.held_on:
    conflicts.append(dict(section_id=section['section_id'],field='event_on',PDF_value=day,status='needs_review'))
   order=event.latest_documents.get('order')
   if order is not None and order.has_requisites:
    for field,expected,normalize in [('order_number',order.doc_number,normalize_number),('order_date',order.doc_date,normalize_date)]:
     actual=(section.get(field)or{}).get('value')
     if actual and normalize(actual)!=normalize(expected):conflicts.append(dict(section_id=section['section_id'],field=field,PDF_value=actual,status='needs_review'))
  actual_quote=(section.get('actuality')or{}).get('quote','')
  explicit_actual=bool(re.search(r'принял[аио]?\s+участие|участвовал|было организовано участие|победител|приз[её]р|итоги|результат',actual_quote,re.I)
   and not re.search(r'направить|планир|приглаша|предварител|не\s+(?:все\s+)?(?:принял|участв)|не\s+состоял|отмен[её]н',actual_quote,re.I))
  for person in section['participants']:
   role=person['person_role'];name=norm(person['full_name'])
   if role in {'staff','accompanying','unknown'}:continue
   actual=(section['structurally_sane']and bool(title)and explicit_actual and section['role']in {'signed_memo','participation_report','participant_results'}and role in {'student_participant','student_winner'})
   if not actual and name not in reported:continue
   pdfrows.append(dict(person,person_role='student_participant',source_role=section['role'],
    source_origin='ai_scan'if actual else'pdf_row_excel_actuality',source_sha256=digest,
    ai_verified=bool(actual),AI_literal_row_verified=True,section_id=section['section_id']))
 scanned=Counter(norm(row['full_name'])for row in pdfrows);fallback=[];by_name={};used=set()
 for source in policy['reported_roster_rows']:by_name.setdefault(norm(source['source_name']),[]).append(source)
 for row in pdfrows:
  choices=by_name.get(norm(row['full_name']),[])
  source=next((r for r in choices if(r['sheet'],r['name_cell'])not in used),None)
  if source is not None:
   row['reported_source']=deepcopy(source);used.add((source['sheet'],source['name_cell']))
 for source in policy['reported_roster_rows']:
  key=norm(source['source_name'])
  if(source['sheet'],source['name_cell'])in used:continue
  # A group is supplied only by a literal independently grounded PDF row for
  # this same name. No catalog/current enrollment can create historical proof.
  groups={norm(row['group_title']):row['group_title']for row in pdfrows if norm(row['full_name'])==key and row['group_title']}
  group=next(iter(groups.values()))if len(groups)==1 else''
  fallback.append(dict(full_name=source['source_name'],group_title=group,person_role='student_participant',page=None,
   quote=source['source_name'],source_role='user_reported_actual_roster_v1',source_origin='excel_fallback',
   source_sha256=source['source_sha256'],reported_source=deepcopy(source),ai_verified=False))
 rows=[*pdfrows,*fallback];units=mapping.get('coverage_subdivision_ids')
 if units is None and len(event.unit_ids)==1:units=sorted(event.unit_ids)
 if not isinstance(units,list)or not units or any(type(i)is not int or i not in event.unit_ids for i in units):return None
 review=[]
 if conflicts:review.append('Противоречащие поля PDF сохранены; автоматическая замена этих фактов отключена')
 if scanned-reported:review.append('В PDF есть дополнительные участники вне Excel: они сохранены, расхождение требует проверки')
 if event.held_on is None:review.append('В Excel нет дня проведения; участники сохранены без выдуманной даты')
 attempted=bool(state.get('paid_intent')or state.get('batches'))
 proof=dict(schema=SCHEMA,event_id=event.id,document_id=document.id,file_id=document.file_id,document_sha256=digest,
  import_fingerprint=policy['fingerprint'],reported_roster_proof=deepcopy(policy['reported_roster_proof']),
  AI_attempted=attempted,AI_verified=False,AI_failure=str(error)[:1000],AI_state_sha256=fingerprint(state),
  cached_ranges=sorted((state.get('batches')or{})),grounding_errors=cache_errors,source_origin='excel_and_grounded_pdf',
  excel_row_links_sha256=fingerprint([{'reported_source':row.get('reported_source'),'full_name':row['full_name'],'group_title':row['group_title']}for row in rows]),
  conflicts=conflicts,review_reasons=review)
 proof['AI_state_receipt']=dict(source_sha256=state.get('source_sha256'),paid_intent=deepcopy(state.get('paid_intent')),
  cached_answers={key:dict(cache_key=value.get('cache_key'),answer_sha256=fingerprint(value.get('answer')))for key,value in (state.get('batches')or{}).items()if isinstance(value,dict)})
 proof['proof_sha256']=fingerprint(proof)
 final=Counter(norm(row['full_name'])for row in rows)
 return dict(status='ready_for_matching',rows=rows,reasons=[],contract_version=VERSION,
  event_identity=dict(event_id=event.id,title=event.title,held_on=event.held_on.isoformat()if event.held_on else None),
  evidence_roles=['user_reported_actual_roster','grounded_cached_PDF_rows'],coverage_subdivision_ids=sorted(set(units)),
  reported_roster_proof=deepcopy(policy['reported_roster_proof']),reported_roster_occurrences=[{'reported_source':deepcopy(r)}for r in policy['reported_roster_rows']],
  reported_basis_projection=projection,excel_authority_proof=proof,
  scan_reconciliation=dict(authority='user_reported_excel_with_grounded_PDF',reported_occurrences=sum(reported.values()),scan_occurrences=len(pdfrows),
   excel_fallback_occurrences=len(fallback),reconciled_occurrences=len(rows),approved_pdf_excel_union=True,
   missing_from_scan=[dict(full_name=n,count=c)for n,c in (reported-final).items()],extra_in_scan=[dict(full_name=n,count=c)for n,c in (final-reported).items()]),
  source=dict(kind='user_reported_actual_roster_v1',original_sha256=mapping['original_sha256'],derived_sha256=digest,
   selected_pages=mapping['source_pages'],source_rows_count=len(rows)))

def valid_marker(event,document,marker):
 if not isinstance(marker,dict)or marker.get('schema')!=SCHEMA:return False
 fields={k:v for k,v in marker.items()if k!='proof_sha256'}
 policy=authority_for(event,marker.get('document_sha256'))
 from src.services.memo_participants import metadata
 value=metadata(document);state=value.get('_documentary_ai_v1')or{}
 receipt=dict(source_sha256=state.get('source_sha256'),paid_intent=deepcopy(state.get('paid_intent')),
  cached_answers={key:dict(cache_key=item.get('cache_key'),answer_sha256=fingerprint(item.get('answer')))for key,item in (state.get('batches')or{}).items()if isinstance(item,dict)})
 return bool(policy and marker.get('proof_sha256')==fingerprint(fields)and marker.get('event_id')==event.id
  and marker.get('document_id')==document.id and marker.get('file_id')==document.file_id
  and value.get('_source_sha256')==marker.get('document_sha256')and marker.get('AI_state_receipt')==receipt
  and marker.get('import_fingerprint')==policy['fingerprint']and marker.get('reported_roster_proof')==policy['reported_roster_proof'])

async def try_apply_excel_authority(worker,session,job_id,event_id,payload,error):
 """Same server worker/shared ownership handlers, with zero model requests."""
 import asyncio
 from datetime import timezone
 from sqlalchemy import select
 from src.db.models import EventIntegrationJob
 from src.services.memo_participants import metadata
 from src.services.documentary_recognition_jobs import _load,KEY as AI_KEY,apply_server_proposal
 from src.services.documentary_evidence import match_documentary_attendance
 event,document,repo=await _load(session,event_id,payload['document_id'])
 digest=payload['source_sha256']
 if document is None or authority_for(event,digest)is None or event.status=='cancelled'or event.review_status=='accepted':return False
 state=deepcopy(metadata(document).get(AI_KEY)or{})
 if state.get('source_sha256')!=digest:return False
 file_id=document.file_id;policy=deepcopy(policy_for(event));state_sha=fingerprint(state)
 response=await worker.files.open_content(file_id)
 try:content=await response.aread()
 finally:await response.aclose()
 if sha256(content).hexdigest()!=digest:return False
 sections,grounding_errors=await asyncio.to_thread(grounded_cached_sections,content,state)
 import pymupdf
 with pymupdf.open(stream=content,filetype='pdf')as pdf:count=len(pdf)
 partial=dict(source=dict(original_sha256=digest,source_pages=count),sections=sections)
 from src.services.reported_roster_evidence import verified_basis_context
 context=await verified_basis_context(event,partial,digest,worker.files)
 proposal=await asyncio.to_thread(prepare_failure_proposal,event,document,content,state,error,sections=sections,verified_order_context=context)
 if proposal is None:return False
 groups={}
 if worker.users is not None and callable(getattr(worker.users,'event_student_directory',None)):
  try:
   catalog=await worker.users.event_student_directory('catalog');lookup={}
   for group in catalog.get('groups',[]):lookup.setdefault(norm(group['title']),set()).add(group['id'])
   groups={name:next(iter(ids))for name,ids in lookup.items()if len(ids)==1}
  except Exception:pass
 from src.services.historical_participant_identity import historical_policy,link_exact_historical_identities,identity_context_current
 # The explicit literal mode must never run the legacy per-name fuzzy scan
 # before the indexed identity pass. The shared builder still retains every
 # raw row, literal group and verified catalog group ID without a user match.
 matched=await match_documentary_attendance(None if historical_policy(event)is not None else worker.users,proposal,known_groups=groups)
 matched=await link_exact_historical_identities(worker.users,event,document,matched)
 event,document,repo=await _load(session,event_id,payload['document_id'],locked=True)
 if (document is None or document.file_id!=file_id or metadata(document).get('_source_sha256')!=digest
  or fingerprint(metadata(document).get(AI_KEY)or{})!=state_sha or policy_for(event)!=policy
  or not identity_context_current(event,matched)):return False
 fresh=prepare_failure_proposal(event,document,content,state,error,sections=sections,verified_order_context=context)
 if fresh is None or fresh['excel_authority_proof']!=proposal['excel_authority_proof']or fresh['event_identity']!=proposal['event_identity']:return False
 was_complete=event.is_complete
 result=await apply_server_proposal(session,event,document,matched,policy,content,payload.get('actor',''),repository=repo,worker=worker)
 value=metadata(document);proof=matched['excel_authority_proof'];value[KEY]=proof
 # Keep uncertain paid intent and all raw batches. A successful Excel merge is
 # never represented as a successful model extraction.
 state['status']='needs_review';state['last_error']=str(error)[:1000];value[AI_KEY]=state
 value['documentary_evidence']=dict(status='confirmed'if result['status']in {'applied','preserved'}else'needs_review',
  reasons=[*result.get('reasons',[]),'Недостающие данные взяты из пользовательского Excel; результат ИИ и ошибка сохранены'],
  roles=matched['evidence_roles'],source_pages=matched['source']['selected_pages'],participants=len(matched['row_provenance']),
  unresolved=matched['unresolved'],server_ai_verified=False,ai_attempted=proof['AI_attempted'],ai_status='needs_review',
  ai_errors=[str(error)[:1000]],source_origin='excel_fallback',reconciliation=matched['scan_reconciliation'])
 document.recognition_json=json.dumps(value,ensure_ascii=False);document.recognition_status='done'
 if result.get('reload_relations'):await repo.load_relations(event)
 from src.services import event_service
 event_service.recompute_status(event)
 if result['status']=='applied':
  from src.services.integration_jobs import queue_integration
  if worker.settings.cloud_folders_enabled:queue_integration(session,event,kind='sync',cleanup_templates=True)
  if not was_complete and event.is_complete and(worker.settings.cloud_folders_enabled or worker.settings.notify_profile_id):
   queue_integration(session,event,kind='ready',actor=payload.get('actor',''))
 job=await session.scalar(select(EventIntegrationJob).where(EventIntegrationJob.id==job_id))
 job.done_at=datetime.now(timezone.utc);job.last_error='Excel authority: '+str(error)[:900]
 return True
