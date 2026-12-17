"""Explicit historical Excel fallback. Raw PDF/AI facts are never rewritten."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json,re
from src.services.automatic_document_application import norm,title_matches
from src.services.document_recognition import normalize_date,normalize_number,RecognitionInputError

SCHEMA='reported-workbook-basis-v1'
COLS={'event_title':'B','venue':'D','order_number':'E','order_date':'F','document_title':'G','event_year':'H','news_url':'I','source_folder_url':'J'}

def fingerprint(value):return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def require(value,message):
 if not value:raise RecognitionInputError(message)

def read_reported_basis(content,*,authorized_sha256,source_key,reported_rows):
 """Read actual source cells, including their real merged-cell anchors."""
 import openpyxl
 require(sha256(content).hexdigest()==authorized_sha256 and reported_rows,'Не подтверждён исходный Excel')
 require(all(r.get('source_sha256')==authorized_sha256 for r in reported_rows),'Excel-строки другого источника')
 sheet_names={r['sheet']for r in reported_rows};require(len(sheet_names)==1,'Разные листы исходного мероприятия')
 workbook=openpyxl.load_workbook(BytesIO(content),data_only=False)
 try:
  sheet=workbook[next(iter(sheet_names))];first=min(r['excel_row']for r in reported_rows);cells={}
  for field,column in COLS.items():
   requested=f'{column}{first}';cell=sheet[requested]
   for region in sheet.merged_cells.ranges:
    if requested in region:cell=sheet.cell(region.min_row,region.min_col);break
   require(cell.data_type!='f','Формула вместо исходного факта Excel')
   raw=cell.value
   if hasattr(raw,'isoformat'):raw=raw.isoformat()
   require(raw is None or isinstance(raw,(str,int,float))and not isinstance(raw,bool),'Неподдерживаемое значение исходной ячейки')
   cells[field]={'requested_cell':requested,'cell':cell.coordinate,'raw_value':raw,'header_cell':f'{column}4','header':sheet[f'{column}4'].value}
  values={key:cell['raw_value']for key,cell in cells.items()}
  require(title_matches(source_key['title'],values['event_title']),'Название Excel не совпало с исходным ключом')
  require(normalize_number(str(values['order_number']or''))==normalize_number(source_key['order_number']),'Номер Excel не совпал с исходным ключом')
  require(normalize_date(str(values['order_date']or''))==normalize_date(source_key['order_date_raw'])is not None,'Дата Excel не совпала с исходным ключом')
  require(str(values['event_year'])==str(source_key['year']),'Год Excel не совпал с исходным ключом')
  value=dict(schema=SCHEMA,source_sha256=authorized_sha256,source_key=deepcopy(source_key),sheet=sheet.title,cells=cells,
   event_title=values['event_title'],order_number=normalize_number(str(values['order_number']or'')),
   order_date=normalize_date(str(values['order_date']or'')).isoformat(),document_title=values['document_title'],
   event_year=str(values['event_year']or''),order_type=None,order_type_not_present_in_workbook=True,
   held_on=None,held_on_not_present_in_workbook=True)
  value['proof_sha256']=fingerprint(value);return value
 finally:workbook.close()

def verified_reported_basis(event):
 from src.services.documentary_evidence_application import policy_for
 policy=policy_for(event)
 if policy is None or policy.get('allow_reported_basis_fallback')is not True:return None
 value=policy.get('reported_basis')
 if not isinstance(value,dict)or value.get('schema')!=SCHEMA:return None
 fields={k:v for k,v in value.items()if k!='proof_sha256'}
 if value.get('proof_sha256')!=fingerprint(fields):return None
 rawrows=policy.get('reported_roster_rows')or[];proof=policy.get('reported_roster_proof')or{}
 from src.services.reported_roster_evidence import verify_reported_roster_coverage
 if not verify_reported_roster_coverage(proof,[{'reported_source':r}for r in rawrows]):return None
 if (value.get('source_sha256')!=proof.get('source_sha256')or value['source_sha256']not in policy['source_sha256s']
  or not title_matches(event.title,value.get('event_title'))or value.get('held_on')is not None
  or value.get('held_on_not_present_in_workbook')is not True):return None
 if (normalize_number(value.get('order_number'))!=value.get('order_number')
  or normalize_date(value.get('order_date'))is None):return None
 cells=value.get('cells')or{}
 if set(cells)!=set(COLS):return None
 for field,column in COLS.items():
  cell=cells[field]
  if not isinstance(cell,dict)or not re.fullmatch(column+r'[1-9][0-9]*',cell.get('cell',''))or cell.get('header_cell')!=column+'4':return None
 if not any(r.get('sheet')==value.get('sheet')and r.get('event_cell')==cells['event_title']['cell']for r in rawrows):return None
 if (cells['event_title']['raw_value']!=value['event_title']
  or normalize_number(str(cells['order_number']['raw_value']or''))!=value['order_number']
  or normalize_date(str(cells['order_date']['raw_value']or''))!=normalize_date(value['order_date'])):return None
 return deepcopy(value)

def canonical_reported_basis(event):
 """Only an explicit separately recorded human correction may supersede raw."""
 basis=verified_reported_basis(event)
 if basis is None:return None
 from src.services.documentary_evidence_application import policy_for
 policy=policy_for(event);ledger=policy.get('approved_user_basis_corrections')or[]
 corrections=[]
 for correction in ledger:
  if not isinstance(correction,dict)or correction.get('field')!='order_date':return None
  fields={k:v for k,v in correction.items()if k!='proof_sha256'}
  if (correction.get('proof_sha256')!=fingerprint(fields)or correction.get('authorized_by')!='human_user'
   or correction.get('canonical_event_id')!=event.id or correction.get('source_fingerprint')!=policy['fingerprint']
   or correction.get('reported_basis_proof')!=basis['proof_sha256']
   or not re.fullmatch('[0-9a-f]{64}',correction.get('user_statement_sha256',''))
   or not isinstance(correction.get('user_statement'),str)or not correction['user_statement']
   or sha256(correction['user_statement'].encode()).hexdigest()!=correction['user_statement_sha256']
   or correction.get('before')!=basis['order_date']
   or normalize_date(correction.get('after'))is None):return None
  basis['raw_excel_order_date']=basis['order_date'];basis['order_date']=correction['after'];corrections.append(deepcopy(correction))
 basis['approved_user_corrections']=corrections;return basis

def missing_only_projection(event,recognized,*,verified_order_context=None):
 """Separate origin ledger, not fabricated source quotes/pages or AI facts."""
 basis=canonical_reported_basis(event)
 if basis is None:return None
 projections=[];conflicts=[]
 for section in recognized.get('sections',[]):
  if section.get('role')=='unknown':continue
  for field,expected,normalize in [('event_title',basis['event_title'],norm),('order_number',basis['order_number'],normalize_number),('order_date',basis['order_date'],normalize_date)]:
   fact=section.get(field);actual=fact.get('value')if isinstance(fact,dict)else None
   if actual is None or actual=='':
    projections.append(dict(section_id=section['section_id'],field=field,value=expected,source_origin='excel_fallback',
     source_sha256=basis['source_sha256'],sheet=basis['sheet'],cell=basis['cells'][field]['cell'],raw_value=basis['cells'][field]['raw_value']))
   elif (not title_matches(expected,actual)if field=='event_title'else normalize(actual)!=normalize(expected)):
    if field=='event_title'and verified_order_context is not None:
     from src.services.reported_roster_evidence import _qualified_section_title
     if _qualified_section_title(event,section,recognized,verified_order_context):continue
    approved=next((c for c in basis['approved_user_corrections']if c['field']==field and normalize(actual)==normalize(c['before'])and expected==c['after']),None)
    if approved:projections.append(dict(section_id=section['section_id'],field=field,value=expected,source_origin='user_correction',PDF_fact=deepcopy(fact),correction=approved))
    else:conflicts.append(dict(section_id=section['section_id'],field=field,PDF_value=actual,Excel_value=expected,PDF_fact=deepcopy(fact),status='needs_review'))
  confirmed=event.latest_documents.get('order')
  literal_kind=(section.get('order_kind')or{}).get('value')
  if confirmed is not None and confirmed.has_requisites and literal_kind:
   kind={'приказ':'decree','распоряжение':'directive'}.get(norm(literal_kind))
   if kind!=confirmed.order_type:conflicts.append(dict(section_id=section['section_id'],field='order_kind',PDF_value=literal_kind,confirmed_order_type=confirmed.order_type,status='needs_review'))
  actual_day=(section.get('event_on')or{}).get('value')
  if section.get('role')in {'signed_memo','participation_report','participant_results'}and actual_day and event.held_on is not None and normalize_date(actual_day)!=event.held_on:
   conflicts.append(dict(section_id=section['section_id'],field='event_on',PDF_value=actual_day,confirmed_actual_date=event.held_on.isoformat(),status='needs_review'))
  if not(section.get('document_title')or{}).get('value')and basis.get('document_title'):
   projections.append(dict(section_id=section['section_id'],field='document_title',value=basis['document_title'],
    source_origin='excel_fallback',source_sha256=basis['source_sha256'],sheet=basis['sheet'],
    cell=basis['cells']['document_title']['cell'],raw_value=basis['cells']['document_title']['raw_value']))
 return dict(schema='missing-only-workbook-projection-v1',reported_basis_proof=basis['proof_sha256'],
  projections=projections,conflicts=conflicts,held_on_inferred=False,status='needs_review'if conflicts else'verified_missing_only')

def _basis_context_shape(event,recognized,content_sha,order_sha):
 from src.services.documentary_evidence_application import policy_for
 basis=canonical_reported_basis(event);policy=policy_for(event);order=event.latest_documents.get('order')
 if basis is None or order is None or not order.has_requisites:return None
 def known(digest):
  if digest in policy['source_sha256s']:return digest
  mapping=(policy.get('source_documents')or{}).get(digest)
  if not isinstance(mapping,dict)or mapping.get('original_sha256')not in policy['source_sha256s']:return None
  pages=mapping.get('source_pages')
  if not isinstance(pages,list)or not pages or any(type(p)is not int or p<1 for p in pages)or pages!=sorted(set(pages)):return None
  return mapping['original_sha256']
 if not known(order_sha)or not known(content_sha)or recognized.get('source',{}).get('original_sha256')!=content_sha:return None
 if (order.doc_number,order.doc_date.isoformat())!=(basis['order_number'],basis['order_date']):return None
 return dict(schema='verified-reported-basis-context-v1',canonical_event_id=event.id,source_fingerprint=policy['fingerprint'],
  reported_basis_proof=basis['proof_sha256'],order_document_id=order.id,order_file_id=order.file_id,
  order_type=order.order_type,order_number=order.doc_number,order_date=order.doc_date.isoformat(),
  actual_order_bytes_sha256=order_sha,stored_evidence_sha256=content_sha)

async def verified_reported_basis_context(event,recognized,content_sha,files):
 if files is None or canonical_reported_basis(event)is None:return None
 order=event.latest_documents.get('order')
 if order is None or not order.has_requisites:return None
 try:
  response=await files.open_content(order.file_id)
  try:content=await response.aread()
  finally:await response.aclose()
  return _basis_context_shape(event,recognized,content_sha,sha256(content).hexdigest())
 except Exception:return None

def validate_reported_basis_context(event,recognized,context,*,verified_order_context=None):
 if not isinstance(context,dict):return None
 rebuilt=_basis_context_shape(event,recognized,context.get('stored_evidence_sha256'),context.get('actual_order_bytes_sha256'))
 if rebuilt is None or context!=rebuilt:return None
 projection=missing_only_projection(event,recognized,verified_order_context=verified_order_context)
 if projection is None:return None
 return projection

async def apply_reported_order(event,document,recognized,*,session,repository,settings,context,files_client,users_client):
 """Promote only a complete, validated order-only PDF through shared hooks."""
 from src.db.models import DOC_OTHER,DOC_ORDER
 from src.services.memo_participants import metadata
 if document.kind!=DOC_OTHER or document.confirmed_at is not None:return False
 if event.status=='cancelled'or event.review_status=='accepted':return False
 basis=canonical_reported_basis(event);projection=missing_only_projection(event,recognized)
 if basis is None or projection is None or projection['status']!='verified_missing_only':return False
 sections=recognized.get('sections')or[];source=recognized.get('source')or{}
 if not sections or any(s.get('role')!='order'for s in sections):return False
 if sorted(p for s in sections for p in s['pages'])!=list(range(1,source.get('source_pages',0)+1)):return False
 from src.services.documentary_evidence_application import policy_for
 policy=policy_for(event);digest=source.get('original_sha256');mapping=(policy.get('source_documents')or{}).get(digest,{})
 if digest not in policy['source_sha256s']and mapping.get('original_sha256')not in policy['source_sha256s']:return False
 kinds={norm((s.get('order_kind')or{}).get('value'))for s in sections}
 if len(kinds)!=1:return False
 kind={'приказ':'decree','распоряжение':'directive'}.get(next(iter(kinds)))
 if kind is None:return False # Excel has no literal document-kind column.
 other=event.latest_documents.get('order')
 if other is not None and other.id!=document.id and other.has_requisites:
  return False # Never substitute an already confirmed order silently.
 from src.routers.documents import _save_requisites,RequisitesBody
 document.kind=DOC_ORDER;document.order_type=kind
 value=metadata(document);value['reported_basis_projection']=projection
 value['classification_provenance']={'source_origin':'validated_server_ai','roles':['order'],'pages':source['selected_pages'],'source_sha256':digest}
 document.recognition_json=json.dumps(value,ensure_ascii=False)
 printed_titles=[(section.get('document_title')or{}).get('value')for section in sections]
 document_title=next((title for title in printed_titles if title),basis.get('document_title'))
 await _save_requisites(event,repository,document,RequisitesBody(doc_number=basis['order_number'],
  doc_date=normalize_date(basis['order_date']),doc_title=document_title,order_type=kind),
  session=session,settings=settings,context=context,files_client=files_client,users_client=users_client,automatic=True)
 from src.services.integration_jobs import queue_integration
 if settings.cloud_folders_enabled:queue_integration(session,event,kind='sync',cleanup_templates=True)
 return True
