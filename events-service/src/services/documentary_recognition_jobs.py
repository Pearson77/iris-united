"""Existing outbox jobs for full-page configured AI documentary recognition.

Paid intent is committed before each request. An uncertain request is never
automatically repeated; explicit user retry can resume, retaining all caches.
No event row lock is held while rendering, calling AI or matching names.
"""
from __future__ import annotations
import asyncio
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from sqlalchemy import select
from src.db.models import Event, EventDocument, EventIntegrationJob, DOC_OTHER, DOC_MEMO
from src.repositories.event_repository import EventRepository
from src.services.memo_participants import metadata

KIND = 'documentary_recognition'
KEY = '_documentary_ai_v1'


def scan_preview(recognized,proposal=None):
    """Source-only display facts. Never mix saved/draft/manual participants."""
    if recognized.get('status')!='extracted'or recognized.get('validation_errors'):return None
    from src.services.automatic_document_application import title_matches
    from src.services.document_recognition import normalize_date
    sections=recognized.get('sections')or[]
    titles=list(dict.fromkeys(s['event_title']['value']for s in sections if s.get('event_title')))
    dates=list(dict.fromkeys(s['event_on']['value']for s in sections if s.get('event_on')))
    departments=list(dict.fromkeys(s['author_department']['value']for s in sections if s.get('author_department')))
    rows=[dict(full_name=p['full_name'],group_title=p['group_title'],page=p['page'],quote=p['quote'])
        for s in sections for p in s.get('participants',[])if p['person_role']in {'student_participant','student_winner'}]
    identity=(proposal or{}).get('event_identity')or{};conflicts=[]
    if len(titles)==1 and identity.get('title')and not title_matches(identity['title'],titles[0]):
        conflicts.append({'field':'event_title','scan':titles[0],'card':identity['title']})
    if len(dates)==1 and identity.get('held_on')and normalize_date(dates[0])!=normalize_date(identity['held_on']):
        conflicts.append({'field':'held_on','scan':dates[0],'card':identity['held_on']})
    return {'source':'scan','source_sha256':recognized['source']['original_sha256'],
        'source_pages':recognized['source']['selected_pages'],'event_title':titles[0]if len(titles)==1 else None,
        'held_on':dates[0]if len(dates)==1 else None,
        'held_on_quote':next(((s.get('event_on')or{}).get('quote')for s in sections if s.get('event_on')),None),
        'departments':departments,'student_rows':len(rows),'participants':rows,'identity_conflicts':conflicts,
        'missing_student_appendix':not rows and any(s.get('role')=='signed_memo'for s in sections)}


def cached_scan_preview(document):
    """Read-only display of validated source-bound cached answers; no I/O/AI."""
    import re
    from src.services.documentary_evidence import EvidenceSource,SourcePage,validate_extraction,combine_evidence_batches
    from src.services.document_recognition import RecognitionInputError
    value=metadata(document);state=value.get(KEY)or{}
    digest=value.get('_source_sha256')
    if (not isinstance(state,dict)or state.get('status')in {'queued','processing'}
            or not isinstance(digest,str)or re.fullmatch('[a-f0-9]{64}',digest)is None
            or state.get('source_sha256')!=digest):return None
    cached=state.get('batches')
    if not isinstance(cached,dict)or not cached or len(cached)>1000:return None
    try:
        ranges=[]
        for key,entry in cached.items():
            if not re.fullmatch(r'[1-9]\d*(?:,[1-9]\d*)*',key)or not isinstance(entry,dict):return None
            pages=tuple(map(int,key.split(',')))
            if pages!=tuple(sorted(set(pages)))or len(pages)>12 or max(pages)>1000:return None
            if re.fullmatch('[a-f0-9]{64}',str(entry.get('cache_key')or''))is None:return None
            ranges.append((pages,entry))
        count=max(max(pages)for pages,_ in ranges);batches=[]
        for pages,entry in ranges:
            # Existing image-only cache quotes are validated exactly as in the
            # worker. No native text, OCR repair, draft rows or new facts added.
            source=EvidenceSource(digest,count,pages,tuple(SourcePage(n,'','', '',b'')for n in pages),b'')
            batches.append(validate_extraction(source,entry.get('answer')))
        recognized=combine_evidence_batches(batches)
        preview=scan_preview(recognized)
        if preview:
            preview['preview_origin']='validated_cached_scan';preview['page_coverage_verified']=False
            preview['missing_student_appendix']=False
        return preview
    except (ValueError,TypeError,KeyError,AttributeError,RecognitionInputError):
        return None


def save(document, state, *, status, reasons=(), recognized=None, proposal=None):
    value = metadata(document); value[KEY] = state
    current = dict(value.get('documentary_evidence') or {})
    current.setdefault('roles',[]);current.setdefault('source_pages',[])
    current.update(status=status, reasons=list(reasons), server_ai_verified=bool(state.get('complete_verified')))
    if recognized:
        preview=scan_preview(recognized,proposal)
        if preview is not None:value['scan_preview']=preview
        current.update(roles=sorted({s['role'] for s in recognized['sections']}),
                       source_pages=recognized['source']['selected_pages'])
    if proposal:
        if proposal.get('reported_basis_projection')is not None:
            value['reported_basis_projection']=proposal['reported_basis_projection']
        current.update(participants=len(proposal.get('row_provenance',[])), unresolved=proposal.get('unresolved',0))
        if any(row.get('source_origin')=='excel_fallback'for row in proposal.get('row_provenance',[])):
            current.update(server_ai_verified=False,ai_extraction_verified=bool(state.get('complete_verified')),source_origin='mixed_pdf_excel')
        qc=proposal.get('scan_reconciliation')
        if qc is not None:
            current['reconciliation']={key:qc[key]for key in ('reported_occurrences','scan_occurrences')}
            for key in ('authority','excel_fallback_occurrences','reconciled_occurrences'):
                if key in qc:current['reconciliation'][key]=qc[key]
            current['reconciliation'].update(missing_occurrences=sum(r['count']for r in qc['missing_from_scan']),
                extra_occurrences=sum(r['count']for r in qc['extra_in_scan']))
            if qc['missing_from_scan']or qc['extra_in_scan']:
                current['reasons']=[*current['reasons'],'Состав скана отличается от Excel; полная сверка обязательна перед приёмкой']
    value['documentary_evidence'] = current
    if document.kind==DOC_MEMO:
        value['auto_apply']={'status':'applied'if status=='confirmed'else'needs_review'if status in {'needs_review','error'}else'processing',
                             'reasons':list(reasons)}
    document.recognition_json = json.dumps(value, ensure_ascii=False)
    document.recognition_status = 'failed' if status == 'error' else 'done' if status in {'confirmed','needs_review'} else 'pending'


def queue_documentary_recognition(session, event, document, *, actor='', source_sha256=None, explicit_retry=False):
    value = metadata(document); state = dict(value.get(KEY) or {})
    source_sha256 = source_sha256 or value.get('_source_sha256')
    if not isinstance(source_sha256,str) or len(source_sha256)!=64:
        return False
    from src.services.reported_excel_authority import authority_for
    excel_authority=authority_for(event,source_sha256)is not None
    if state.get('status')in {'queued','processing'}:
        if explicit_retry and excel_authority and state['status']=='queued':
            state['excel_authority_requested']=True
            state['authority_original_error']=state.get('last_error')or'Пользователь разрешил дополнить недостающие сведения из фактического Excel-отчёта без нового платного запроса'
            value[KEY]=state;document.recognition_json=json.dumps(value,ensure_ascii=False)
        return False
    if excel_authority and(explicit_retry or state.get('status')in {'needs_review','error','confirmed'}):
        state['excel_authority_requested']=True
        state['authority_original_error']=state.get('last_error')or'; '.join((value.get('documentary_evidence')or{}).get('ai_errors')or(value.get('documentary_evidence')or{}).get('reasons')or[])
    if explicit_retry and state.get('paid_intent')and not excel_authority:
        state.setdefault('uncertain_request_history',[]).append(state.pop('paid_intent'))
    state.update(status='queued', source_sha256=source_sha256)
    value['_source_sha256']=source_sha256;document.recognition_json=json.dumps(value,ensure_ascii=False)
    save(document,state,status='queued',reasons=['Документ поставлен в очередь распознавания ИИ'])
    session.add(EventIntegrationJob(event_id=event.id,payload_json=json.dumps({
        'kind':KIND,'document_id':document.id,'source_sha256':source_sha256,'actor':actor})))
    return True


async def _load(session, event_id, document_id, *, locked=False):
    query=select(Event).where(Event.id==event_id).execution_options(populate_existing=True)
    if locked:query=query.with_for_update()
    event=await session.scalar(query)
    if event is None:return None,None,None
    repo=EventRepository(session);await repo.load_relations(event)
    document=next((d for d in event.documents if d.id==document_id and d.kind in {DOC_OTHER,DOC_MEMO}),None)
    return event,document,repo


def source_mapping(event, content_sha, recognized):
    from src.services.documentary_evidence_application import policy_for
    policy=policy_for(event)
    if policy is None:return None,None
    if content_sha in policy['source_sha256s']:
        return policy,{'original_sha256':content_sha,'source_pages':recognized['source']['selected_pages']}
    entry=(policy.get('source_documents')or{}).get(content_sha)
    if (not isinstance(entry,dict)or entry.get('original_sha256')not in policy['source_sha256s']
        or not isinstance(entry.get('source_pages'),list)or len(entry['source_pages'])!=recognized['source']['source_pages']
        or any(type(p)is not int or p<1 for p in entry['source_pages'])
        or entry['source_pages']!=sorted(set(entry['source_pages']))):
        raise ValueError('Загруженные байты не связаны с полным проверенным историческим источником')
    return policy,entry


def source_proposal(event, recognized, content_sha, *, verified_order_context=None,reported_basis_context=None):
    from src.services.documentary_evidence import evaluate_attendance,historical_memo_proposal
    if recognized['sections'] and all(s['role']=='signed_memo'for s in recognized['sections']):
        # The genuine SZ carries its own factual date/author/basis. Use the
        # established strict memo checks; no import policy is required.
        from types import SimpleNamespace
        from src.services.document_recognition import normalize_date
        proxy=SimpleNamespace(**{key:getattr(event,key,None)for key in ('id','title','held_on','latest_documents')})
        if event.held_on is None:
            days={normalize_date((s.get('event_on')or{}).get('value'))for s in recognized['sections']}
            if len(days)==1 and None not in days:proxy.held_on=next(iter(days))
        proposal=historical_memo_proposal(proxy,recognized)
        from src.services.automatic_document_application import _memo_checks
        value=dict(proposal.get('memo_recognition')or{})
        value['participants']=[dict(source_name=r['full_name'],source_group=r['group_title'],full_name=r['full_name'],group_title=r['group_title'])for r in proposal.get('rows',[])]
        reasons,_,_,_,_,_=_memo_checks(event,value,require_matching=False)
        if reasons:proposal.update(status='needs_review',reasons=list(dict.fromkeys([*proposal.get('reasons',[]),*reasons])))
        proposal['event_identity']={'event_id':event.id,'title':event.title,'held_on':event.held_on.isoformat()if event.held_on else None}
        return proposal,None
    policy,mapping=source_mapping(event,content_sha,recognized)
    if policy and policy.get('reported_roster_proof'):
        from src.services.reported_roster_evidence import corroborate_reported_roster, verify_reported_roster_coverage
        rows=policy.get('reported_roster_rows')
        if not isinstance(rows,list)or not verify_reported_roster_coverage(policy['reported_roster_proof'],[{'reported_source':r}for r in rows]):
            raise ValueError('Не сохранены все исходные строки фактического Excel-отчёта')
        roster={'status':'verified_reported_roster','event_title':event.title,'rows':rows,'proof':policy['reported_roster_proof']}
        proposal=corroborate_reported_roster(event,roster,recognized,allow_confirmed_appendix_basis=True,scan_authoritative=True,verified_order_context=verified_order_context,
            allow_reported_fallback=policy.get('allow_reported_roster_fallback')is True,reported_basis_context=reported_basis_context)
        # AI still reads the entire actual uploaded PDF. Original page mapping
        # is an explicit trusted import fact, never a model/header guess.
        proposal['source']={'kind':'user_reported_actual_roster_v1',**recognized['source'],
            'original_sha256':mapping['original_sha256'],'derived_sha256':content_sha,
            'selected_pages':mapping['source_pages'],'stored_AI_source':recognized['source']}
        coverage=mapping.get('coverage_subdivision_ids')
        if coverage is None and len(event.unit_ids)==1:coverage=list(event.unit_ids)
        if (not isinstance(coverage,list) or not coverage or any(type(i)is not int or i not in event.unit_ids for i in coverage)):
            proposal.update(status='needs_review',reasons=['Не определены кафедры, подтверждённые этим историческим документом'])
        else:proposal['coverage_subdivision_ids']=sorted(set(coverage))
    else:
        proposal=evaluate_attendance(event,recognized)
    return proposal,policy


async def application_proposal(event, recognized, users, content_sha, *, files=None):
    from src.services.documentary_evidence import match_documentary_attendance
    from src.services.reported_roster_evidence import verified_basis_context
    context=await verified_basis_context(event,recognized,content_sha,files)
    from src.services.reported_basis_evidence import verified_reported_basis_context
    basis_context=await verified_reported_basis_context(event,recognized,content_sha,files)
    proposal,policy=source_proposal(event,recognized,content_sha,verified_order_context=context,reported_basis_context=basis_context)
    groups={}
    if users is not None and callable(getattr(users,'event_student_directory',None)):
        try:
            catalog=await users.event_student_directory('catalog')
            from src.services.automatic_document_application import norm
            by_title={}
            for group in catalog.get('groups',[]):by_title.setdefault(norm(group['title']),set()).add(group['id'])
            groups={name:next(iter(ids))for name,ids in by_title.items()if len(ids)==1}
        except Exception:pass
    matched=await match_documentary_attendance(users,proposal,known_groups=groups)
    if context is not None:matched['_verified_order_context']=context
    if basis_context is not None:matched['_reported_basis_context']=basis_context
    return matched,policy


async def apply_server_proposal(session,event,document,proposal,policy,content,actor,*,repository=None,worker=None,source_verified_full=False):
    from src.services.documentary_evidence_application import apply_documentary_attendance,documentary_ownership
    from src.services.duplicate_source_roster import from_proposal
    if proposal.get('status')!='ready':return {'status':'needs_review','reasons':proposal.get('reasons',[])}
    if event.status=='cancelled' or event.review_status=='accepted':
        return {'status':'needs_review','reasons':['Документ распознан; принятое или отменённое мероприятие автоматически не изменяется']}
    if proposal.get('memo_recognition'):
        if document.confirmed_at is not None:
            return {'status':'preserved','reasons':['Ранее подтверждённая СЗ сохранена']}
        from types import SimpleNamespace
        from src.routers.documents import _save_memo_participants,MemoParticipantsBody
        from src.services.automatic_document_application import _memo_checks,_department_ids
        from src.services.document_recognition import normalize_date
        value=dict(proposal['memo_recognition']);value['participants']=[dict(source_name=r['full_name'],source_group=r['group_title'],full_name=r['full_name'],group_title=r['group_title'])for r in proposal['rows']]
        reasons,units,held,number,day,kind=_memo_checks(event,value,require_matching=False)
        order=event.latest_documents.get('order')
        if order is None or not order.has_requisites or (order.doc_number,order.doc_date,order.order_type)!=(number,day,kind):
            reasons.append('Основание СЗ не совпало с проверенным распоряжением или приказом')
        if reasons:return {'status':'needs_review','reasons':list(dict.fromkeys(reasons))}
        rows=[]
        for raw in proposal['row_provenance']:
            labels=[raw.get('memo_department')]if raw.get('memo_department')else []
            hosts,error=_department_ids(event,labels)if labels else (units,'')
            if error or len(hosts)!=1 or hosts[0]not in units:return {'status':'needs_review','reasons':['Кафедра строки СЗ требует проверки']}
            rows.append({'full_name':raw['full_name'],'group_title':raw['group_title'],'profile_id':raw.get('profile_id'),
                'study_group_id':raw.get('study_group_id'),'match_status':raw['match_status'],'memo_subdivision_id':hosts[0]})
        document.kind=DOC_MEMO
        current=metadata(document);current.update(value);current['_memo_confirmation_required']=True
        current['_source_sha256']=sha256(content).hexdigest();document.recognition_json=json.dumps(current,ensure_ascii=False)
        for p in proposal['participants']:p.source='memo'
        context=SimpleNamespace(display_name=actor,actor_name=actor,actor_id=document.uploaded_by_profile_id)
        await _save_memo_participants(event,repository,document,MemoParticipantsBody(rows=rows,held_on=held,subdivision_ids=units),
            session=session,users_client=worker.users,files_client=worker.files,settings=worker.settings,context=context,
            automatic=True,prepared_participants=proposal['participants'],prepared_source_rows=[dict(r,
                study_group_title=r['group_title'],memo_subdivision_id=row['memo_subdivision_id'])for r,row in zip(proposal['row_provenance'],rows)],
            duplicate_source_proof=from_proposal(
                event,document,proposal,sha256(content).hexdigest(),verified_full=source_verified_full,coverage_subdivision_ids=units,signed=True))
        return {'status':'applied','reasons':[],'reload_relations':True}
    if policy:
        old=documentary_ownership(document)
        if document.confirmed_at is not None:
            # A legacy operator projection is not AI proof. Revalidation is
            # bounded to this same imported document and its exact own rows.
            if (old is None or old.get('event_id')!=event.id or old.get('import_fingerprint')!=policy['fingerprint']
                or old.get('document_sha256')!=sha256(content).hexdigest()
                or metadata(document).get('_confirmation_method')=='manual'):
                return {'status':'needs_review','reasons':['Существующее ручное подтверждение сохранено; требуется проверка расхождений']}
            from src.services.memo_participants import contribution,snapshot
            current={p.id:p for p in event.participants}
            if any(r.get('participant_id')not in current or r.get('snapshot')!=snapshot(current[r['participant_id']])for r in contribution(document)):
                return {'status':'needs_review','reasons':['Участники документа изменены вручную; автоматическая перезапись запрещена']}
            document.confirmed_at=None
        return await apply_documentary_attendance(session,event,document,proposal,stored_content=content,
            coverage_subdivision_ids=proposal['coverage_subdivision_ids'],actor_name=actor,users_client=worker.users,files_client=worker.files,source_verified_full=source_verified_full)
    # Ordinary final attendance/results may add their own source contribution,
    # but cannot replace required signed SZ or change acceptance/held date.
    if document.confirmed_at is not None:return {'status':'preserved','reasons':[]}
    from src.services.memo_participants import apply_memo_participants
    from src.services.duplicate_source_roster import from_proposal
    await apply_memo_participants(session,event,document,proposal['participants'],duplicate_source_proof=
        from_proposal(event,document,proposal,sha256(content).hexdigest(),verified_full=source_verified_full))
    from src.services.documentary_evidence_application import KEY as MARKER_KEY,SCHEMA,_fingerprint
    value=metadata(document);marker={'schema':SCHEMA,'status':'confirmed','document_sha256':sha256(content).hexdigest(),
        'original_sha256':sha256(content).hexdigest(),'event_id':event.id,'row_provenance':proposal['row_provenance'],
        'source_pages':proposal['source']['selected_pages'],'evidence_roles':proposal.get('evidence_roles',[]),'unresolved':proposal.get('unresolved',0)}
    marker['proof_sha256']=_fingerprint(marker);value[MARKER_KEY]=marker;value['_source_sha256']=marker['document_sha256']
    document.recognition_json=json.dumps(value,ensure_ascii=False)
    document.confirmed_at=datetime.now(timezone.utc);document.confirmed_by_name=actor
    return {'status':'applied','reasons':[],'reload_relations':True}


async def process_job(worker,session,job,now):
    """Called only for this existing outbox kind; all paid calls checkpointed."""
    from src.services.documentary_evidence import prepare_evidence_source,recognize_documentary_evidence,combine_evidence_batches,MAX_BATCH_PAGES,MAX_SOURCE_PAGES,MAX_SOURCE_BYTES
    job_id=job.id;event_id=job.event_id
    payload=json.loads(job.payload_json);event,document,repo=await _load(session,event_id,payload['document_id'])
    if document is None:job.done_at=now;return True
    stored_file_id=document.file_id
    state=dict(metadata(document).get(KEY)or{});state.setdefault('batches',{})
    recognized=None;proposal=None
    try:
        # Claim before file/render I/O as well as before the paid request. Two
        # AI loops cannot reclaim a preparation failure during Excel fallback.
        event,document,repo=await _load(session,event_id,payload['document_id'],locked=True)
        if document is None:job.done_at=now;return True
        if document.file_id!=stored_file_id or metadata(document).get('_source_sha256')!=payload['source_sha256']:
            raise ValueError('Документ заменён до обработки очереди')
        state=dict(metadata(document).get(KEY)or{});state.setdefault('batches',{})
        from src.services.reported_excel_authority import authority_for
        if authority_for(event,payload['source_sha256'])is not None and(state.get('batches')or state.get('paid_intent')):
            state['excel_authority_requested']=True
        state['status']='processing';save(document,state,status='processing')
        job.next_attempt_at=datetime.now(timezone.utc)+timedelta(minutes=15)
        await session.commit()
        if state.get('excel_authority_requested'):
            raise ValueError(state.get('authority_original_error')or'Повторный платный запрос не выполнен: применяется разрешённый пользователем фактический Excel-отчёт')
        if state.get('paid_intent'):
            raise ValueError('Предыдущий запрос ИИ имеет неопределённый результат. Повторите распознавание явно; автоматический платный повтор отключён')
        if worker.ai is None:raise ValueError('Распознавание ИИ не настроено')
        response=await worker.files.open_content(document.file_id)
        try:content=await response.aread()
        finally:await response.aclose()
        if not content or len(content)>MAX_SOURCE_BYTES or sha256(content).hexdigest()!=payload['source_sha256']:
            raise ValueError('Байты документа изменились или превышают допустимый размер')
        import pymupdf
        with pymupdf.open(stream=content,filetype='pdf')as pdf:
            count=len(pdf)
            if pdf.is_encrypted or not 0<count<=MAX_SOURCE_PAGES:raise ValueError('PDF защищён или превышает допустимое количество страниц')
        batches=[]
        for start in range(1,count+1,MAX_BATCH_PAGES):
            pages=list(range(start,min(start+MAX_BATCH_PAGES,count+1)));key=','.join(map(str,pages))
            source=await asyncio.to_thread(prepare_evidence_source,content,selected_pages=pages)
            cached=state['batches'].get(key)
            if cached is None:
                event,document,repo=await _load(session,event_id,payload['document_id'],locked=True)
                if document is None:job.done_at=now;await session.commit();return True
                if document.file_id!=stored_file_id or metadata(document).get('_source_sha256')!=payload['source_sha256']:
                    raise ValueError('Документ заменён до запроса ИИ; распознавание отменено')
                state.update(status='processing',paid_intent={'pages':pages,'started_at':datetime.now(timezone.utc).isoformat()})
                save(document,state,status='processing',reasons=[f'ИИ распознаёт страницы {pages[0]}–{pages[-1]} из {count}'])
                job.next_attempt_at=datetime.now(timezone.utc)+timedelta(minutes=15)
                await session.commit()  # Durable BEFORE the sole paid request.
                batch=await recognize_documentary_evidence(worker.ai,source)
                state['batches'][key]={'cache_key':batch['cache_key'],'answer':batch.get('cache_answer')}
                state.pop('paid_intent',None)
                # Reload after a paid call; deletion/concurrent manual edits
                # must never be overwritten by an earlier ORM snapshot.
                event,document,repo=await _load(session,job.event_id,payload['document_id'],locked=True)
                if document is None:job.done_at=now;await session.commit();return True
                if document.file_id!=stored_file_id or metadata(document).get('_source_sha256')!=payload['source_sha256']:
                    raise ValueError('Документ заменён во время распознавания; старый результат не применён')
                save(document,state,status='processing')
                await session.commit()  # Exact response cached before matching/apply.
            else:
                batch=await recognize_documentary_evidence(worker.ai,source,cached=cached)
            batches.append(batch)
            if batch.get('validation_errors'):
                from src.services.reported_excel_authority import authority_for
                if authority_for(event,payload['source_sha256'])is not None:
                    raise ValueError('; '.join(batch['validation_errors'])[:1000])
        recognized=combine_evidence_batches(batches);state['complete_verified']=True
        state['complete_source']=recognized['source'];state['model']=worker.ai.model
        from src.services.reported_basis_evidence import apply_reported_order
        from types import SimpleNamespace
        event,document,repo=await _load(session,event_id,payload['document_id'],locked=True)
        if document is None:job.done_at=now;return True
        if document.file_id!=stored_file_id or metadata(document).get('_source_sha256')!=payload['source_sha256']:
            raise ValueError('Документ заменён до применения реквизитов Excel')
        if await apply_reported_order(event,document,recognized,session=session,repository=repo,
            settings=worker.settings,context=SimpleNamespace(display_name=payload.get('actor',''),actor_name=payload.get('actor',''),actor_id=document.uploaded_by_profile_id),
            files_client=worker.files,users_client=worker.users):
            state['status']='confirmed';save(document,state,status='confirmed',recognized=recognized)
            job.done_at=datetime.now(timezone.utc);job.last_error='';return True
        await session.commit() # No event lock across basis byte read/matching.
        # Canonical matching outside the event lock. Re-evaluate all source
        # facts on the fresh locked event immediately before own-row mutation.
        event,document,repo=await _load(session,job.event_id,payload['document_id'])
        if document is None:job.done_at=now;return True
        if document.file_id!=stored_file_id or metadata(document).get('_source_sha256')!=payload['source_sha256']:
            raise ValueError('Документ заменён во время распознавания; старый результат не применён')
        proposal,policy=await application_proposal(event,recognized,worker.users,payload['source_sha256'],files=worker.files)
        if policy and policy.get('allow_excel_authority_on_AI_failure')is True and any(row.get('source_origin')=='excel_fallback'for row in proposal.get('row_provenance',[])):
            raise ValueError('В распознанном источнике недостаёт данных полного фактического Excel-отчёта')
        event,document,repo=await _load(session,job.event_id,payload['document_id'],locked=True)
        if document is None:job.done_at=now;return True
        if document.file_id!=stored_file_id or metadata(document).get('_source_sha256')!=payload['source_sha256']:
            raise ValueError('Документ заменён во время сопоставления; старый результат не применён')
        # Snapshot facts used for matching may not be substituted after changes.
        expected=proposal.get('event_identity')or{}
        if expected!={'event_id':event.id,'title':event.title,'held_on':event.held_on.isoformat()if event.held_on else None}:
            raise ValueError('Мероприятие изменилось во время распознавания; сохранённый результат требует проверки')
        fresh_proposal,current_policy=source_proposal(event,recognized,payload['source_sha256'],verified_order_context=proposal.get('_verified_order_context'),reported_basis_context=proposal.get('_reported_basis_context'))
        if current_policy!=policy:raise ValueError('Основание импорта изменилось во время распознавания')
        if fresh_proposal.get('status')!='ready_for_matching':
            proposal.update(status='needs_review',reasons=fresh_proposal.get('reasons',[]))
        was_complete=event.is_complete
        if proposal.get('memo_recognition') and document.confirmed_at is None:
            visible=metadata(document);visible.update(proposal['memo_recognition'])
            visible['participants']=[dict(row,source_name=row['full_name'],source_group=row['group_title'],
                full_name=row['full_name'],group_title=row['group_title'])for row in proposal.get('row_provenance',[])]
            document.recognition_json=json.dumps(visible,ensure_ascii=False)
        result=await apply_server_proposal(session,event,document,proposal,policy,content,payload.get('actor',''),repository=repo,worker=worker,source_verified_full=state.get('complete_verified')is True)
        if result['status']=='needs_review':
            from src.services.reported_excel_authority import authority_for
            if authority_for(event,payload['source_sha256'])is not None:
                raise ValueError('; '.join(result.get('reasons',[]))or'Данные ИИ требуют проверки; недостающие факты дополнены из фактического Excel-отчёта')
        state['status']='confirmed'if result['status']in {'applied','preserved'}else'needs_review'
        save(document,state,status=state['status'],reasons=result.get('reasons',[]),recognized=recognized,proposal=proposal)
        from src.services import event_service
        if result.get('reload_relations'):await repo.load_relations(event)
        event_service.recompute_status(event)
        if result['status']=='applied' and document.kind==DOC_OTHER:
            from src.services.integration_jobs import queue_integration
            if worker.settings.cloud_folders_enabled:
                queue_integration(session,event,kind='sync',cleanup_templates=True)
            if not was_complete and event.is_complete and (worker.settings.cloud_folders_enabled or worker.settings.notify_profile_id):
                queue_integration(session,event,kind='ready',actor=payload.get('actor',''))
        job.done_at=datetime.now(timezone.utc);job.last_error=''
    except Exception as exc:
        # No automatic AI retry, including timeout/crash after the paid intent.
        await session.rollback()
        from src.services.duplicate_source_roster import DuplicateSourceIdentityConflict
        if not isinstance(exc, DuplicateSourceIdentityConflict):
            try:
                from src.services.reported_excel_authority import try_apply_excel_authority
                if await try_apply_excel_authority(worker,session,job_id,event_id,payload,exc):return True
            except Exception:
                await session.rollback() # Ordinary/manual ownership protections remain authoritative.
        job=await session.scalar(select(EventIntegrationJob).where(EventIntegrationJob.id==job_id))
        event,document,repo=await _load(session,event_id,payload['document_id'],locked=True)
        if document is not None and document.file_id==stored_file_id and metadata(document).get('_source_sha256')==payload['source_sha256']:
            state['status']='needs_review';save(document,state,status='needs_review',reasons=[str(exc)[:1000]],recognized=recognized,proposal=proposal)
        if job is not None:
            job.done_at=datetime.now(timezone.utc);job.last_error=str(exc)[:1000]
    return True
