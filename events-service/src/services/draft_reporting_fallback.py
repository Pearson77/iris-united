"""Explicit source-bound attestation of a saved draft; no OCR claims or profile writes."""
import re,json
from datetime import datetime,timezone
from fastapi import HTTPException
from src.db.models import EventParticipant
from src.services.student_selection import selection_payload,event_metadata
from src.services.memo_participants import metadata
from src.services.excel_selection import digest
from src.services.participant_group_override import apply_group,group_version

def preview(event,document):
    selection=selection_payload(event);rows=selection['rows'];value=metadata(document)
    order=event.latest_documents.get('order');state=value.get('_documentary_ai_v1')or{}
    if event.review_status=='accepted'or event.status=='cancelled'or event.participants:
        raise ValueError('Подтверждение проекта доступно только до принятия и при пустом фактическом списке участников')
    if not rows or not event.held_on or order is None or not order.has_requisites:
        raise ValueError('Нужны сохранённый проект СЗ, фактическая дата и подтверждённые номер и дата распоряжения или приказа')
    if (document.event_id!=event.id or document.kind not in {'memo','other'}or not document.file_id
        or document.size_bytes<=0 or not re.fullmatch('[0-9a-f]{64}',str(value.get('_source_sha256')or''))
        or getattr(document,'recognition_status','')=='pending'or state.get('status')in {'queued','processing'}):
        raise ValueError('Нужен загруженный отчётный PDF; дождитесь завершения распознавания')
    if any(not r.get('full_name')or r.get('memo_subdivision_id')not in event.unit_ids for r in rows):
        raise ValueError('Проверьте ФИО и кафедру СЗ в каждой строке проекта')
    hosts=sorted({r['memo_subdivision_id']for r in rows})
    binding={'event_id':event.id,'title':event.title,'held_on':event.held_on.isoformat(),'units':sorted(event.unit_ids),
      'order':[order.id,order.doc_number,order.doc_date.isoformat(),order.requisites_confirmed],
      'document':[document.id,document.file_id,document.size_bytes,value['_source_sha256']],
      'selection_version':selection['version'],'rows':rows}
    from src.services.reporting_evidence_confirmation import auto_evidence_role
    return {'source':'draft','evidence_role':auto_evidence_role(document),'event_id':event.id,'document_id':document.id,'expected_selection_version':selection['version'],
      'expected_draft_fingerprint':digest(binding),'expected_document_sha256':value['_source_sha256'],
      'coverage_subdivision_ids':hosts,'participants':len(rows),'rows':[{'full_name':r['full_name'],'study_group_title':r.get('study_group_title')or'',
          'original_full_name':(r.get('source_excel')or{}).get('original_full_name',r['full_name']),
          'original_group_title':(r.get('source_excel')or{}).get('original_group_title',r.get('study_group_title')or'')}for r in rows]}

async def promote(session,event,document,body,*,actor_id,actor_name,attest):
    snapshot=preview(event,document)
    for key in ['expected_selection_version','expected_draft_fingerprint','expected_document_sha256']:
        if getattr(body,key)!=snapshot[key]:raise ValueError('Проект или документ изменён; обновите подтверждение')
    if body.confirm_document_supports_event is not True or body.confirm_roster_is_actual is not True:
        raise ValueError('Подтвердите отчётный документ и фактическое участие каждого студента')
    if body.coverage_subdivision_ids!=snapshot['coverage_subdivision_ids']:
        raise ValueError('Документ должен подтверждать все указанные кафедры проекта')
    rows=selection_payload(event)['rows']
    canonical=[];known={};source_owned={}
    for row in rows:
        source=row.get('source_excel')or{}
        occurrences=[dict(item,memo_subdivision_id=row['memo_subdivision_id'])for item in (row.get('source_excel_occurrences')or([source]if source else[]))]
        pid=row.get('profile_id')
        source_key=(source.get('sha256'),source.get('row_number'))if (re.fullmatch('[0-9a-f]{64}',str(source.get('sha256')or''))and type(source.get('row_number'))is int and source['row_number']>0)else None
        prior=known.get(pid)if pid is not None else(source_owned.get(source_key)if source_key else None)
        if prior is not None:
            left=(prior['row'].get('study_group_id'),prior['row'].get('study_group_title')or'')
            right=(row.get('study_group_id'),row.get('study_group_title')or'')
            if left!=right or prior['row']['full_name']!=row['full_name']:
                raise ValueError('У одного студента или исходной строки выбраны разные учебные группы либо ФИО; уточните проект перед подтверждением')
            prior['hosts'].add(row['memo_subdivision_id']);prior['occurrences'].extend(occurrences)
            continue
        item={'row':row,'source':source,'hosts':{row['memo_subdivision_id']},'occurrences':occurrences}
        canonical.append(item)
        if pid is not None:known[pid]=item
        elif source_key:source_owned[source_key]=item
    # A failed PDF read/hash/attestation rolls back all inserted rows and overrides.
    async with session.begin_nested():
        created=[]
        for index,item in enumerate(canonical,1):
            row,source=item['row'],item['source']
            person=EventParticipant(event_id=event.id,profile_id=row.get('profile_id'),
                full_name=source.get('original_full_name',row['full_name']),
                study_group_id=None if source else row.get('study_group_id'),
                study_group_title=source.get('original_group_title',row.get('study_group_title')or''),
                match_status='manual'if row.get('profile_id')else'not_found',source='manual',row_number=index)
            event.participants.append(person);session.add(person);created.append((person,row,source,item))
        await session.flush()
        for person,row,source,item in created:
            if source and (person.full_name!=row['full_name']or person.study_group_title!=(row.get('study_group_title')or'')or person.study_group_id!=row.get('study_group_id')):
                apply_group(person,expected_version=group_version(person),group_id=row.get('study_group_id'),group_title=row.get('study_group_title')or'',
                    full_name=row['full_name'],actor_id=actor_id,actor_name=actor_name,asserted_source='excel',
                    source='profile_current'if source.get('group_evidence')=='current_profile_fallback'else'manual_event',
                    source_profile_id=row.get('profile_id')if source.get('group_evidence')=='current_profile_fallback'else None,
                    source_reference=f"Excel SHA256 {source['sha256']}, строка {source['row_number']}",source_note=('Текущая группа профиля выбрана явно; группа на дату исторического мероприятия не подтверждена. 'if source.get('group_evidence')=='current_profile_fallback'else'')+'Данные проверены при подготовке проекта; участие подтверждено пользователем по отчётному PDF')
        await session.flush()
        result=await attest()
        value=event_metadata(event)
        value['draft_reporting_fallback_v1']={'document_id':document.id,'document_sha256':body.expected_document_sha256,
            'selection_version':body.expected_selection_version,'draft_fingerprint':body.expected_draft_fingerprint,
            'actor_id':actor_id,'actor_name':actor_name,'confirmation_method':'manual','ai_verified':False,
            'confirmed_at':datetime.now(timezone.utc).isoformat(),'rows':[{'participant_id':p.id,'source_excel':source,'source_excel_occurrences':item['occurrences'],'memo_subdivision_ids':sorted(item['hosts'])}for p,row,source,item in created]}
        event.templates_json=json.dumps(value,ensure_ascii=False);event.updated_at=datetime.now(timezone.utc)
        await session.flush()
    return result
