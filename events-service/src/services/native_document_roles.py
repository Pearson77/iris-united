"""Deterministic order classification; no AI requests or attendee mutations.

An existing stored PDF keeps its file ID, cloud URL and all source evidence.
Only complete native order bodies can be promoted; mixed/scanned sources need
their separately reviewed page plan instead of guessing from a filename.
"""
from copy import deepcopy
from hashlib import sha256
from datetime import date
import json,re
KEY='_native_order_role_promotion_v1'
SCHEMA='native-order-role-promotion-v1'
def fingerprint(value):return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def require(value,message):
 if not value:raise ValueError(message)
def _operative_text(text):
 # Printed letter spacing is typography, not a different document role.
 for word in ('приказываю','обязываю','предписываю'):
  text=re.sub(r'(?<![А-Яа-яЁё])'+r'\s*'.join(word)+r'(?![А-Яа-яЁё])',word,text,flags=re.I)
 return text

def _role(text):
 text=_operative_text(text)
 head=text[:1800]
 if re.search(r'^Приложени[ея]\s*(?:№?\s*\d+)?\s*$',head,re.M|re.I)and re.search(r'к\s+(?:приказу|распоряжению)',head,re.I):return'appendix'
 if re.search(r'^\s*(?:СЛУЖЕБНАЯ\s+ЗАПИСКА|ПРОГРАММА)\b',head,re.M|re.I):return'other'
 if re.search(r'^\s*(?:ПРИКАЗ|РАСПОРЯЖЕНИЕ)\s*$',head,re.M)and re.search(r'\b(?:ПРИКАЗЫВАЮ|ОБЯЗЫВАЮ|ПРЕДПИСЫВАЮ|провести|организовать|утвердить)\b',text,re.I):return'order'
 return None
def native_order_proof(content):
 require(isinstance(content,bytes)and 0<len(content)<=32*1024*1024 and content.startswith(b'%PDF-'),'Не подтверждены непустые байты исходного PDF')
 import pymupdf
 with pymupdf.open(stream=content,filetype='pdf')as pdf:
  require(1<=len(pdf)<=200,'Число страниц PDF вне допустимого диапазона')
  raw_pages=[p.get_text('text')for p in pdf];pages=[p.get_text('text',sort=True)for p in pdf]
  # Separate drawing spans can be concatenated as «КуджРектор» by the text
  # extractor. Read an exact title span rather than accepting a substring
  # such as «проректор» in the closing clause.
  signature_spans=[[s['text'].strip()for b in p.get_text('dict')['blocks']for l in b.get('lines',[])for s in l.get('spans',[])
   if re.fullmatch(r'\s*(?:Ректор|Директор)\s*',s['text'],re.I)]for p in pdf]
  # A numbered blank tail is preserved, never discarded from the source.
  trailing_number_only=bool(len(pages)>1 and re.fullmatch(r'\s*'+str(len(pages))+r'\s*',pages[-1])
   and not pdf[-1].get_images() and not pdf[-1].get_drawings())
  # PDF content streams can paint the letterhead LAST (actual source6).
  # Read registration only below the visually located standalone kind and
  # above the subject/body, never the first №/date in stream order.
  first=pdf[0];lines=[(' '.join(s['text']for s in line.get('spans',[])).strip(),line['bbox'])for block in first.get_text('dict')['blocks']for line in block.get('lines',[])]
  headers=[(text,bbox)for text,bbox in lines if text in {'ПРИКАЗ','РАСПОРЯЖЕНИЕ'}]
  require(len(headers)==1 and headers[0][1][1]<first.rect.height*.65,'Не найден однозначный визуальный заголовок основания')
  kind,kind_bbox=headers[0];bottom=kind_bbox[3]
  body=[bbox[1]for text,bbox in lines if bbox[1]>bottom+1 and re.match(r'^(?:(?:О|Об|ОБ)\s|В\s+соответствии\b|ПРИКАЗЫВАЮ\b|ОБЯЗЫВАЮ\b)',text)]
  stop=min([bottom+min(90,first.rect.height*.18),*body])
  clip=pymupdf.Rect(first.rect.x0,bottom-1,first.rect.x1,stop-1)
  registration=first.get_text('text',clip=clip,sort=True)
  header_geometry=dict(page=1,kind_bbox_points=list(kind_bbox),registration_bbox_points=list(clip),reading_order='geometric_top_to_bottom',literal_text=registration)
 require(all(p.strip()for p in pages),'Страницы скана требуют отдельной проверки ролей; native-текст отсутствует')
 require(_role(pages[0])=='order'and all(_role(p)is None for p in pages[1:]),'PDF содержит приложение/другой документ или не является цельным приказом')
 joined='\n'.join(pages)
 require(len(re.findall(r'^\s*(?:ПРИКАЗ|РАСПОРЯЖЕНИЕ)\s*$',joined,re.M))==1,'В PDF несколько распорядительных документов')
 require(not any(re.search(r'^\s*(?:Приложени[ея]|ПРОГРАММА|СЛУЖЕБНАЯ\s+ЗАПИСКА)\b',p,re.M|re.I)for p in pages),'Смешанный PDF нельзя целиком перенести в приказ')
 effective=pages[:-1]if trailing_number_only else pages
 control=r'Контроль\s+за\s+исполнением\s+(?:настоящего|данного)\s+(?:приказа|распоряжения)'
 # Some real orders put the signature alone on the last page, or a numbered
 # blank after it. Check the closing clause across that exact final boundary.
 tail='\n'.join(effective[-2:])
 signature=bool(re.search(r'\b(?:Ректор|Директор)\b',effective[-1],re.I)or signature_spans[len(effective)-1])
 require(len(effective)==1 or(re.search(control,tail,re.I)and signature),'Продолжение приказа не подтверждено заключительной страницей')
 numbers=list(re.finditer(r'№\s*([0-9]+(?:\s*[/–-]\s*[0-9]+){0,5})',registration))
 require(len(numbers)<=1,'В визуальном регистрационном заголовке несколько номеров')
 number=numbers[0]if numbers else None
 # Registration columns can paint number/date in either order. The clipped
 # visual header excludes scheduled dates and appendix references in the body.
 prefix=registration
 months='января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split()
 word_pattern=r'[«"]?\s*(\d{1,2})\s*[»"]?\s*('+ '|'.join(months)+r')\s+(20\d{2})'
 words=list(re.finditer(word_pattern,prefix,re.I))
 stamps=list(re.finditer(r'(?<!\d)(\d{1,2})[.](\d{1,2})[.](20\d{2})(?!\d)',prefix))
 require(len(stamps)<=1,'В визуальном регистрационном заголовке несколько дат')
 require(len(words)<=1,'В визуальном регистрационном заголовке несколько дат')
 dates={date(int(s[3]),int(s[2]),int(s[1])).isoformat()for s in stamps}
 dates.update(date(int(s[3]),months.index(s[2].lower())+1,int(s[1])).isoformat()for s in words)
 require(len(dates)<=1,'Числовая и словесная даты визуального заголовка противоречат друг другу')
 stamp=stamps[-1]if stamps else None;issued=None
 if stamp:
  try:issued=date(int(stamp[3]),int(stamp[2]),int(stamp[1])).isoformat()
  except ValueError:raise ValueError('Неверная напечатанная дата основания')
 if stamp is None:
  stamps=words
  require(len(stamps)<=1,'В визуальном регистрационном заголовке несколько дат')
  stamp=stamps[-1]if stamps else None
  if stamp:
   try:issued=date(int(stamp[3]),months.index(stamp[2].lower())+1,int(stamp[1])).isoformat()
   except ValueError:raise ValueError('Неверная напечатанная дата основания')
 return dict(schema='native-complete-order-proof-v1',stored_sha256=sha256(content).hexdigest(),bytes=len(content),pages=list(range(1,len(pages)+1)),
  role='order',order_type='decree'if kind=='ПРИКАЗ'else'directive',literal_kind=kind,
  literal_order_number=re.sub(r'\s+','',number[1])if number else None,literal_order_date=issued,
  header_number_quote=number[0]if number else None,header_date_quote=stamp[0]if stamp else None,
  terminal_number_only_page=len(pages)if trailing_number_only else None,page_native_text_sha256=[sha256(p.encode()).hexdigest()for p in raw_pages],page_reading_order_sha256=[sha256(p.encode()).hexdigest()for p in pages],registration_header=header_geometry,AI_calls=0)

def retained_excel_order_ownership(document):
 """Structural guard; full event/Excel proof is checked again by coverage."""
 from src.services.memo_participants import metadata
 value=metadata(document);proof=value.get(KEY);excel=value.get('_reported_excel_authority_v1');attendance=value.get('_documentary_evidence_v1')
 if document.kind!='order'or not document.requisites_confirmed or not isinstance(proof,dict)or proof.get('schema')!=SCHEMA:return False
 fields={k:v for k,v in proof.items()if k!='proof_sha256'};native=proof.get('native_proof')or{}
 return bool(proof.get('proof_sha256')==fingerprint(fields)and proof.get('event_id')==document.event_id and proof.get('document_id')==document.id
  and proof.get('file_id')==document.file_id and proof.get('stored_sha256')==value.get('_source_sha256')
  and isinstance(excel,dict)and isinstance(attendance,dict)
  and native.get('schema')=='native-complete-order-proof-v1'and native.get('stored_sha256')==proof.get('stored_sha256')
  and native.get('order_type')==document.order_type and native.get('role')=='order'
  and proof.get('import_fingerprint')==attendance.get('import_fingerprint')==excel.get('import_fingerprint')
  and proof.get('preserved_excel_authority_proof_sha256')==excel.get('proof_sha256')
  and proof.get('preserved_attendance_marker_sha256')==attendance.get('proof_sha256'))

async def promote_native_order(session,event,document,content,*,repository,settings,context,files_client,users_client):
 """Caller owns event lock; delegates confirmation/history/outbox to site hooks."""
 from src.services.documentary_evidence_application import policy_for,documentary_ownership
 from src.services.reported_excel_authority import valid_marker
 from src.services.reported_basis_evidence import canonical_reported_basis
 from src.services.memo_participants import metadata
 require(event.review_status!='accepted'and event.status!='cancelled','Принятое/отменённое мероприятие защищено')
 require(document.event_id==event.id and document.kind in {'other','order'}and not document.requisites_confirmed and document.file_id,'Документ не является неподтверждённым исходным PDF этой карточки')
 proof=native_order_proof(content);digest=proof['stored_sha256'];policy=policy_for(event);value=metadata(document)
 require(policy is not None and value.get('_source_sha256')==digest,'Источник PDF не связан с нулевой политикой мероприятия')
 mapping=(policy.get('source_documents')or{}).get(digest)
 require(digest in policy['source_sha256s']or(isinstance(mapping,dict)and mapping.get('original_sha256')in policy['source_sha256s']and len(mapping.get('source_pages')or[])==len(proof['pages'])),'PDF не связан с проверенным оригиналом/полным диапазоном')
 excel=value.get('_reported_excel_authority_v1');attendance=documentary_ownership(document)
 if policy.get('allow_excel_authority_on_AI_failure')is True and document.kind=='other':
  require(valid_marker(event,document,excel)and attendance is not None and attendance.get('excel_authority_proof')==excel,'Сначала требуется серверное сохранение фактического Excel-вклада этого документа')
 if document.confirmed_at is not None:
  require(valid_marker(event,document,excel)and attendance is not None and attendance.get('excel_authority_proof')==excel,'Подтверждённый ручной документ сохраняется без переклассификации')
 # Existing confirmed basis must never be silently replaced by another PDF.
 other=event.latest_documents.get('order')
 require(other is None or other.id==document.id or not other.has_requisites,'Другое подтверждённое основание уже существует')
 basis=canonical_reported_basis(event);require(basis is not None,'Проверенное фактическое основание Excel отсутствует')
 require(proof['literal_order_number']in {None,basis['order_number']},'Номер PDF противоречит Excel; требуется отдельная проверка')
 require(proof['literal_order_date']in {None,basis['order_date']},'Дата PDF противоречит Excel; требуется отдельная проверка')
 if attendance is not None:
  require(valid_marker(event,document,excel)and attendance.get('excel_authority_proof')==excel,'Перенос не должен терять чужое происхождение участников')
 from src.routers.documents import _save_requisites,RequisitesBody
 marker=dict(schema=SCHEMA,event_id=event.id,document_id=document.id,file_id=document.file_id,stored_sha256=digest,import_fingerprint=policy['fingerprint'],native_proof=proof,
  basis_proof_sha256=basis['proof_sha256'],field_origins={**{k:'literal_native_PDF'if proof['literal_'+k]is not None else'excel_fallback'for k in ['order_number','order_date']},'document_title':'excel_fallback'},
  preserved_excel_authority_proof_sha256=excel.get('proof_sha256')if isinstance(excel,dict)else None,
  preserved_attendance_marker_sha256=attendance.get('proof_sha256')if attendance else None,participant_writes=0,AI_calls=0)
 marker['proof_sha256']=fingerprint(marker);value[KEY]=marker
 value['classification_provenance']=dict(source_origin='native_source_and_verified_Excel_basis',roles=['order'],pages=proof['pages'],source_sha256=digest,role_promotion_proof_sha256=marker['proof_sha256'])
 document.kind='order';document.order_type=proof['order_type'];document.recognition_json=json.dumps(value,ensure_ascii=False)
 await _save_requisites(event,repository,document,RequisitesBody(doc_number=basis['order_number'],doc_date=date.fromisoformat(basis['order_date']),doc_title=basis.get('document_title'),order_type=proof['order_type']),
  session=session,settings=settings,context=context,files_client=files_client,users_client=users_client,automatic=True)
 from src.services.integration_jobs import queue_integration
 if settings.cloud_folders_enabled:queue_integration(session,event,kind='sync',cleanup_templates=True)
 return marker
