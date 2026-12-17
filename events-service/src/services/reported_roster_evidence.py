"""User-declared actual workbook roster: literal cells, no AI or profile writes.

The authorized immutable import inventory supplies the complete per-event cell
references/count. Supporting planned orders may corroborate source groups and
identity, but never add their extra people to this actual reported roster.
"""
from io import BytesIO
from hashlib import sha256
import json
import re
from zipfile import ZipFile
from src.services.automatic_document_application import norm,title_matches
from src.services.document_recognition import RecognitionInputError

SCOPE='user_reported_actual_roster_v1'
MAX_ROWS=5000


def _fingerprint(rows):
    return sha256(json.dumps(rows,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def read_reported_roster(content,*,authorized_sha256,scope,event_title,references,expected_count):
    """Read all inventory-selected literal cells; never infer preceding headers."""
    import openpyxl
    if (scope!=SCOPE or sha256(content).hexdigest()!=authorized_sha256 or type(expected_count)is not int
            or not 0<expected_count<=MAX_ROWS or not isinstance(references,list)or len(references)!=expected_count):
        raise RecognitionInputError('Не подтверждены пользовательский фактический отчёт и полный ожидаемый состав')
    with ZipFile(BytesIO(content))as archive:
        if sum(i.file_size for i in archive.infolist())>128*1024*1024:
            raise RecognitionInputError('Распакованный Excel превышает безопасный лимит')
    workbook=openpyxl.load_workbook(BytesIO(content),read_only=False,data_only=False)
    rows=[];seen=set()
    try:
        for ref in references:
            if not isinstance(ref,dict)or ref.get('sheet')not in workbook.sheetnames:
                raise RecognitionInputError('Нет исходного листа фактического отчёта')
            sheet=workbook[ref['sheet']];cell=ref.get('name_cell','');header=ref.get('event_cell','')
            if not all(isinstance(v,str)and re.fullmatch(r'[A-Z]{1,3}[1-9][0-9]{0,5}',v)for v in [cell,header]):
                raise RecognitionInputError('Нет явных исходных адресов ячеек')
            name_cell,title_cell=sheet[cell],sheet[header]
            identity=(ref['sheet'],cell)
            if identity in seen or name_cell.data_type=='f'or title_cell.data_type=='f':
                raise RecognitionInputError('Повтор исходной ячейки или формула вместо дословного факта')
            seen.add(identity)
            linked=name_cell.row==title_cell.row or any(header==r.start_cell.coordinate and title_cell.column==r.min_col and r.min_row<=name_cell.row<=r.max_row for r in sheet.merged_cells.ranges)
            if not linked or not isinstance(title_cell.value,str)or not title_matches(event_title,title_cell.value):
                raise RecognitionInputError('Ячейка ФИО не связана с точным исходным мероприятием через строку/явный объединённый диапазон')
            if not isinstance(name_cell.value,str)or not name_cell.value.strip():
                raise RecognitionInputError('В исходной строке нет дословного ФИО')
            rows.append({'source_sha256':authorized_sha256,'sheet':ref['sheet'],'name_cell':cell,'excel_row':name_cell.row,
                'event_cell':header,'source_event_title':title_cell.value,'source_name':name_cell.value})
    finally:workbook.close()
    # Original occurrence coverage includes repeated same-person rows; canonical
    # attendance dedup happens later without dropping source provenance.
    proof={'scope':SCOPE,'source_sha256':authorized_sha256,'source_rows_count':len(rows),'rows_fingerprint':_fingerprint(rows)}
    return {'status':'verified_reported_roster','event_title':event_title,'rows':rows,'proof':proof}


def verify_reported_roster_coverage(expected,rows):
    if not isinstance(expected,dict)or expected.get('scope')!=SCOPE or not isinstance(rows,list):
        return False
    refs=[row.get('reported_source')for row in rows if isinstance(row,dict)]
    if (len(refs)!=expected.get('source_rows_count')or any(not isinstance(r,dict)for r in refs)
            or any(r.get('source_sha256')!=expected.get('source_sha256')for r in refs)):
        return False
    return _fingerprint(refs)==expected.get('rows_fingerprint')


def reported_roster_artifact(roster):
    """Exact event-scoped source extract, not a fabricated signed document."""
    return json.dumps({'schema':SCOPE,'event_title':roster['event_title'],'proof':roster['proof'],
        'actual_reported_rows':roster['rows']},ensure_ascii=False,sort_keys=True,indent=2).encode()

def _source_part(policy,digest):
    value=(policy.get('source_documents')or{}).get(digest)
    if not isinstance(value,dict)or value.get('original_sha256')not in policy['source_sha256s']:return None
    pages=value.get('source_pages')
    if not isinstance(pages,list)or not pages or pages!=sorted(set(pages))or any(type(p)is not int or p<1 for p in pages):return None
    return value

def _verified_basis_shape(event,recognized,content_sha,basis_sha):
    """Rebuilt on the fresh locked event; private context is never AI input."""
    from src.services.documentary_evidence_application import policy_for
    policy=policy_for(event);order=event.latest_documents.get('order')
    if policy is None or order is None or not order.has_requisites:return None
    evidence=_source_part(policy,content_sha);basis=_source_part(policy,basis_sha)
    if (evidence is None or basis is None or evidence['original_sha256']!=basis['original_sha256']
        or set(evidence['source_pages'])&set(basis['source_pages'])
        or recognized.get('source',{}).get('original_sha256')!=content_sha
        or recognized['source'].get('source_pages')!=len(evidence['source_pages'])):return None
    return dict(schema='verified-same-parent-order-context-v1',event_id=event.id,event_title=event.title,
        policy_fingerprint=policy['fingerprint'],order_document_id=order.id,order_file_id=order.file_id,
        order_type=order.order_type,order_number=order.doc_number,order_date=order.doc_date.isoformat(),
        actual_order_bytes_sha256=basis_sha,stored_evidence_sha256=content_sha,
        original_sha256=basis['original_sha256'],order_pages=basis['source_pages'],evidence_pages=evidence['source_pages'])

async def verified_basis_context(event,recognized,content_sha,files):
    """Read actual confirmed basis bytes; old order metadata may have no SHA."""
    from src.services.documentary_evidence_application import policy_for
    if policy_for(event) is None:return None
    order=event.latest_documents.get('order')
    if files is None or order is None or not order.has_requisites or not order.file_id:return None
    try:
        response=await files.open_content(order.file_id)
        try:content=await response.aread()
        finally:await response.aclose()
        return _verified_basis_shape(event,recognized,content_sha,sha256(content).hexdigest())
    except Exception:return None

def _qualified_section_title(event,section,recognized,context):
    title=(section.get('event_title')or{}).get('value')
    if title_matches(event.title,title):return True
    if not isinstance(context,dict)or section.get('role')!='order_appendix':return False
    expected=_verified_basis_shape(event,recognized,context.get('stored_evidence_sha256'),context.get('actual_order_bytes_sha256'))
    if expected is None or context!=expected:return False
    order=event.latest_documents.get('order')
    from src.services.document_recognition import normalize_number,normalize_date
    kind={'распоряжение':'directive','приказ':'decree'}.get(norm((section.get('order_kind')or{}).get('value')))
    if (kind,normalize_number((section.get('order_number')or{}).get('value')),normalize_date((section.get('order_date')or{}).get('value')))!=(order.order_type,order.doc_number,order.doc_date):return False
    short=re.findall(r'[a-zа-яё0-9]+',norm(title));canonical=re.findall(r'[a-zа-яё0-9]+',norm(event.title))
    if not 3<=len(short)<=12 or len(canonical)<=len(short)or canonical[-len(short):]!=short:return False
    years={v for v in short if re.fullmatch(r'20\d{2}',v)}
    if len(years)!=1 or {v for v in canonical if re.fullmatch(r'20\d{2}',v)}!=years or short[-1]not in years:return False
    generic={'мероприятие','конференция','студенты','студентов','соревнование','конкурс','студенческий','всероссийский','международный'}
    distinguishing={v for v in short if len(v)>=3 and not v.isdigit()and v not in generic}
    return len(distinguishing)>=2


def corroborate_reported_roster(event,roster,supporting_recognition,*,allow_confirmed_appendix_basis=False,scan_authoritative=False,verified_order_context=None,allow_reported_fallback=False,reported_basis_context=None):
    """Actuality is user's workbook; planned documentary rows supply groups only."""
    from src.services.documentary_evidence import VERSION,evaluate_order_metadata
    reasons=[]
    if roster.get('status')!='verified_reported_roster'or not title_matches(event.title,roster.get('event_title')):
        reasons.append('Исходный фактический отчёт не совпал с мероприятием')
    order=event.latest_documents.get('order')
    from src.services.reported_basis_evidence import validate_reported_basis_context
    basis_projection=validate_reported_basis_context(event,supporting_recognition,reported_basis_context,verified_order_context=verified_order_context)
    if basis_projection is not None and basis_projection['conflicts']:
        reasons.append('Поля исходного PDF расходятся с проверенным основанием или фактической датой; исходные значения сохранены для проверки')
    order_proposal=evaluate_order_metadata(event,supporting_recognition)
    appendix_basis=False
    if allow_confirmed_appendix_basis and order is not None and order.has_requisites:
        from src.services.document_recognition import normalize_number,normalize_date
        appendix_basis=any(section.get('role')=='order_appendix'
            and _qualified_section_title(event,section,supporting_recognition,verified_order_context)
            and {'распоряжение':'directive','приказ':'decree'}.get(norm((section.get('order_kind')or{}).get('value')))==order.order_type
            and normalize_number((section.get('order_number')or{}).get('value'))==order.doc_number
            and normalize_date((section.get('order_date')or{}).get('value'))==order.doc_date
            for section in supporting_recognition.get('sections',[]))
    if (order_proposal['status']!='ready_order_proposal'and not appendix_basis and basis_projection is None)or order is None or not order.has_requisites:
        reasons.append('Не подтверждено исходное распорядительное основание')
    elif basis_projection is None and any((r['number'],r['date'],r['order_type'])!=(order.doc_number,order.doc_date.isoformat(),order.order_type)for r in order_proposal['orders']):
        reasons.append('Исходные номер, дата или вид основания расходятся')
    if event.held_on is None:
        reasons.append('Нет подтверждённой фактической даты; дата регистрации/план не подставляются молча')
    by_name={};scan_rows=[]
    for section in supporting_recognition.get('sections',[]):
        # A valid order elsewhere in the PDF cannot lend its identity to a
        # foreign/anonymous appendix. Missing proof keeps the source attendee,
        # but never invents a historical group from unrelated pages.
        title=(section.get('event_title')or{}).get('value')
        if section.get('role')=='unknown'or (not title and basis_projection is None)or (title and not _qualified_section_title(event,section,supporting_recognition,verified_order_context)):
            continue
        event_on=(section.get('event_on')or{}).get('value')
        if event_on and (event.held_on is None or event_on!=event.held_on.isoformat()):
            continue
        refs=[(section.get(key)or{}).get('value')for key in ('order_kind','order_number','order_date')]
        if basis_projection is not None:
            for projected in basis_projection['projections']:
                if projected['section_id']==section['section_id']and projected['source_origin']=='user_correction'and projected['field']=='order_date':refs[2]=projected['value']
        if any(refs):
            from src.services.document_recognition import normalize_number,normalize_date
            kind={'распоряжение':'directive','приказ':'decree'}.get(norm(refs[0]))
            if basis_projection is not None:
                kind=kind or(order.order_type if not refs[0]else None)
                refs[1]=refs[1]or order.doc_number;refs[2]=refs[2]or order.doc_date.isoformat()
            if (kind is None or order is None or (kind,normalize_number(refs[1]),normalize_date(refs[2]))!=(order.order_type,order.doc_number,order.doc_date)):
                continue
        for person in section.get('participants',[]):
            if person.get('person_role')in {'staff','accompanying','author'}:continue
            if (scan_authoritative and section.get('role')in {'signed_memo','participation_report','participant_results','order_appendix','order'}
                and person.get('person_role')in {'student_participant','student_winner','planned_participant'}):
                scan_rows.append({'full_name':person['full_name'],'group_title':person.get('group_title')or'',
                    'person_role':'student_participant','page':person['page'],'quote':person['quote'],
                    'source_sha256':supporting_recognition['source']['original_sha256'],'source_role':section['role'],'source_origin':'ai_scan'})
            if person.get('group_title'):
                by_name.setdefault(norm(person['full_name']),[]).append({'group_title':person['group_title'],'page':person['page'],'quote':person['quote'],
                    'source_sha256':supporting_recognition['source']['original_sha256']})
    rows=[]
    for reported in roster.get('rows',[]):
        evidence=by_name.get(norm(reported['source_name']),[]);groups={norm(e['group_title']):e['group_title']for e in evidence}
        group=next(iter(groups.values()))if len(groups)==1 else ''
        rows.append({'full_name':reported['source_name'],'group_title':group,'person_role':'student_participant',
            'reported_source':reported,'supporting_group_evidence':evidence,'group_ambiguity':len(groups)>1})
    artifact=reported_roster_artifact(roster)
    reconciliation=None
    if scan_authoritative:
        from collections import Counter
        reported=Counter(norm(r['source_name'])for r in roster['rows']);scanned=Counter(norm(r['full_name'])for r in scan_rows)
        missing_scan=[{'full_name':name,'count':count}for name,count in (reported-scanned).items()]
        fallback=[]
        if allow_reported_fallback:
            # Explicit user authority is supplied only by the validated server
            # policy caller. The PDF answer stays literal; missing Excel cells
            # are separate source rows, never claimed as AI-extracted people.
            needed=reported-scanned
            for row in rows:
                name=norm(row['full_name'])
                if needed[name]<=0:continue
                needed[name]-=1
                fallback.append(dict(row,source_origin='excel_fallback',source_role=SCOPE,
                    source_sha256=row['reported_source']['source_sha256'],page=None,
                    quote=row['reported_source']['source_name']))
        final_rows=[*scan_rows,*fallback];final=Counter(norm(r['full_name'])for r in final_rows)
        reconciliation={'authority':'server_ai_literal_scan','reported_occurrences':len(rows),'scan_occurrences':len(scan_rows),
            'missing_from_scan':[{'full_name':name,'count':count}for name,count in (reported-final).items()],
            'extra_in_scan':[{'full_name':name,'count':count}for name,count in (final-reported).items()]}
        if allow_reported_fallback:
            reconciliation.update(authority='server_ai_with_authorized_excel_fallback',
                missing_from_AI_scan=missing_scan,excel_fallback_occurrences=len(fallback),reconciled_occurrences=len(final_rows))
        if not final_rows:reasons.append('ИИ не извлёк ни одной подтверждённой исходной строки участников')
        rows=final_rows
    return {'status':'needs_review'if reasons else'ready_for_matching','rows':rows,'reasons':reasons,'contract_version':VERSION,
        'event_identity':{'event_id':event.id,'title':event.title,'held_on':event.held_on.isoformat()if event.held_on else None},
        **({'reported_basis_projection':basis_projection}if basis_projection else{}),
        'evidence_roles':['user_reported_actual_roster'],'reported_roster_proof':roster['proof'],
        **({'reported_roster_occurrences':[{'reported_source':r}for r in roster['rows']],
            'scan_reconciliation':reconciliation}if scan_authoritative else{}),
        'source':{'kind':SCOPE,'original_sha256':roster['proof']['source_sha256'],'derived_sha256':sha256(artifact).hexdigest(),
            'selected_pages':[],'source_rows_count':len(rows),'reported_roster_proof':roster['proof']},'artifact_content':artifact}
