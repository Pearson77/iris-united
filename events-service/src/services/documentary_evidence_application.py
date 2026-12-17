"""Explicit historical-import documentary attendance, never a fake signed memo.

Dormant for ordinary events. Only the authorized import operator can establish
policy after canonical reservation, byte verification and durable zero preseed.
Every participant mutation still uses the shared event row lock and ownership.
"""
from __future__ import annotations
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from src.db.models import DOC_OTHER, DOC_MEMO, STATUS_CANCELLED
from src.services.memo_participants import metadata, contribution, snapshot

KEY = '_documentary_evidence_v1'
POLICY_KEY = 'historical_evidence_import_v1'
SCHEMA = 'documentary-actual-v1'


def _sha(value):
    return isinstance(value,str) and re.fullmatch('[0-9a-f]{64}',value) is not None


def _fingerprint(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def policy_for(event):
    raw = event.templates_json
    if isinstance(raw,str):
        try:raw=json.loads(raw or '{}')
        except (ValueError,TypeError):return None
    value = raw.get(POLICY_KEY) if isinstance(raw,dict) else None
    if not isinstance(value,dict) or value.get('schema')!=SCHEMA or value.get('documentary_closure')is not True:
        return None
    proof = value.get('zero_tariff_preseed')
    if (not _sha(value.get('fingerprint')) or type(value.get('canonical_event_id'))is not int or value['canonical_event_id']!=event.id
            or not isinstance(value.get('source_sha256s'),list) or not value['source_sha256s'] or not all(_sha(v)for v in value['source_sha256s'])
            or not isinstance(proof,dict) or type(proof.get('event_id'))is not int or proof['event_id']!=event.id
            or type(proof.get('points'))is not int or proof['points']!=0 or proof.get('source_fingerprint')!=value['fingerprint']
            or proof.get('status')not in {'prepared','preserved'}):
        return None
    return value


def documentary_ownership(document):
    if document.kind not in {DOC_OTHER,DOC_MEMO}:
        from src.services.native_document_roles import retained_excel_order_ownership
        if not retained_excel_order_ownership(document):
            return None
    value=metadata(document);marker=value.get(KEY)
    if not isinstance(marker,dict)or marker.get('schema')!=SCHEMA or marker.get('status')not in {'confirmed','needs_review'}:
        return None
    claimed=marker.get('proof_sha256');fields={k:v for k,v in marker.items()if k!='proof_sha256'}
    if not _sha(claimed)or claimed!=_fingerprint(fields)or not _sha(marker.get('document_sha256'))or value.get('_source_sha256')!=marker['document_sha256']:
        return None
    return marker


def documentary_marker(document):
    marker=documentary_ownership(document)
    return marker if marker is not None and marker['status']=='confirmed'and document.confirmed_at is not None else None


def documentary_roster_complete(event):
    """Hide draft selection after a complete source-owned roster, not accept it.

    Date/basis review can remain pending. Ordinary unsigned drafts and partial
    host coverage never activate this import-specific UI guard.
    """
    from src.services.reporting_evidence_confirmation import reporting_coverage_complete
    if reporting_coverage_complete(event):
        return True
    policy=policy_for(event)
    if policy is None or event.status==STATUS_CANCELLED:
        return False
    if documentary_coverage_complete(event):
        return True
    from collections import Counter
    from src.services.automatic_document_application import norm
    from src.services.reported_excel_authority import KEY as EXCEL_KEY,valid_marker
    from src.services.reported_roster_evidence import verify_reported_roster_coverage
    required=set(event.unit_ids);covered=set();current={p.id:p for p in event.participants}
    expected=Counter(norm(r['source_name'])for r in policy.get('reported_roster_rows',[]))
    if not required or not expected:
        return False
    for document in event.documents:
        marker=documentary_ownership(document);excel=metadata(document).get(EXCEL_KEY)
        if (marker is None or marker.get('event_id')!=event.id or marker.get('import_fingerprint')!=policy['fingerprint']
                or marker.get('event_title')!=event.title or marker.get('manual_collision_participant_ids')
                or not valid_marker(event,document,excel) or marker.get('excel_authority_proof')!=excel):
            continue
        ids=marker.get('coverage_subdivision_ids')
        if not isinstance(ids,list)or not ids or any(type(i)is not int or i not in required for i in ids):
            continue
        if not verify_reported_roster_coverage(policy['reported_roster_proof'],marker.get('reported_roster_occurrences',[])):
            continue
        rows=marker.get('row_provenance')or[];entries=contribution(document)
        if (Counter(norm(r['full_name'])for r in rows)!=expected or len(entries)!=sum(expected.values())
                or any(e.get('participant_id')not in current or e.get('snapshot')!=snapshot(current[e['participant_id']])for e in entries)):
            continue
        covered.update(ids)
    return required<=covered


def documentary_coverage_complete(event):
    """Only explicit new import policy may substitute verified evidence for SZ."""
    policy=policy_for(event)
    if policy is None or event.status==STATUS_CANCELLED or event.held_on is None:
        return False
    required=set(event.unit_ids);covered=set();scan_rows=[];scan_sources=[];has_scan_qc=False
    if not required:
        return False
    current={p.id:p for p in event.participants}
    if any((m:=documentary_ownership(doc))is not None and m.get('event_id')==event.id and m.get('import_fingerprint')==policy['fingerprint']and m.get('status')=='needs_review'for doc in event.documents):
        return False
    for document in event.documents:
        marker=documentary_marker(document)
        if marker is None:
            continue
        ids=marker.get('coverage_subdivision_ids')
        if (marker.get('event_id')!=event.id or marker.get('import_fingerprint')!=policy['fingerprint']
                or marker.get('original_sha256')not in policy['source_sha256s']
                or marker.get('held_on')!=event.held_on.isoformat()or marker.get('event_title')!=event.title
                or not isinstance(ids,list)or not ids or any(type(i)is not int or i not in required for i in ids)):
            continue
        from src.services.reported_excel_authority import KEY as EXCEL_KEY,valid_marker
        excel=metadata(document).get(EXCEL_KEY)
        excel_verified=valid_marker(event,document,excel)and marker.get('excel_authority_proof')==excel
        ai=metadata(document).get('_documentary_ai_v1')
        if isinstance(ai,dict)and (ai.get('status')!='confirmed'or ai.get('complete_verified')is not True)and not excel_verified:
            return False
        from src.services.reported_roster_evidence import verify_reported_roster_coverage
        if policy.get('reported_roster_proof')is not None and not verify_reported_roster_coverage(policy['reported_roster_proof'],marker.get('reported_roster_occurrences',marker.get('row_provenance'))):
            continue
        entries=contribution(document)
        if not entries or any(e.get('participant_id')not in current or e.get('snapshot')!=snapshot(current[e['participant_id']])for e in entries):
            continue
        covered.update(ids)
        if marker.get('scan_reconciliation')is not None:
            has_scan_qc=True;scan_rows.extend(marker.get('row_provenance',[]));scan_sources.append(marker.get('row_provenance',[]))
    if has_scan_qc:
        from collections import Counter
        from src.services.automatic_document_application import norm
        expected=Counter(norm(r['source_name'])for r in policy.get('reported_roster_rows',[]))
        actual=Counter(norm(r['full_name'])for r in scan_rows)
        if policy.get('allow_excel_authority_on_AI_failure')is True:
            actual=Counter()
            for rows in scan_sources:actual|=Counter(norm(row['full_name'])for row in rows)
            if not expected or expected!=actual:return False
        elif not expected or expected!=actual:return False
    return required<=covered


async def apply_documentary_attendance(session,event,document,proposal,*,stored_content,coverage_subdivision_ids,actor_name='',_genuine_memo=False,users_client=None,files_client=None,source_verified_full=False):
    """Caller holds event row lock and verified files metadata/readback checksum.

    This does not accept/close/recompute the event or create profiles/awards. The
    normal canonical roster sync happens only after the caller commits factual
    event changes; import policy requires an already committed zero preseed.
    """
    policy=policy_for(event)
    from src.services.reported_excel_authority import KEY as EXCEL_KEY,valid_marker
    excel=proposal.get('excel_authority_proof');excel_verified=valid_marker(event,document,excel)
    kind_allowed=document.kind==(DOC_MEMO if _genuine_memo else DOC_OTHER)or(excel_verified and document.kind in {DOC_OTHER,DOC_MEMO})
    if policy is None or not kind_allowed or document.event_id!=event.id:
        raise ValueError('Не подтверждены явная политика импорта, нулевой тариф или владелец документа')
    if proposal.get('status')!='ready' or not proposal.get('participants')or proposal.get('contract_version')!='documentary-evidence-v1':
        raise ValueError('Документальные факты ещё не готовы к сохранению')
    expected_identity={'event_id':event.id,'title':event.title,'held_on':event.held_on.isoformat() if event.held_on else None}
    if proposal.get('event_identity')!=expected_identity:
        raise ValueError('Предложение распознавания относится к другому мероприятию или дате')
    source=proposal.get('source')or{}
    from src.services.reported_roster_evidence import verify_reported_roster_coverage,SCOPE
    authority=policy.get('reported_roster_proof')
    if source.get('kind')==SCOPE or authority is not None:
        if authority!=proposal.get('reported_roster_proof')or not verify_reported_roster_coverage(authority,proposal.get('reported_roster_occurrences',proposal.get('row_provenance'))):
            raise ValueError('Полный состав исходного фактического отчёта не покрыт: количество/адреса/ФИО исходных строк расходятся')
    elif source.get('complete_original_classification')is not True:
        raise ValueError('Оригинал ещё не классифицирован полностью; нельзя молча пропустить страницы')
    original=source.get('original_sha256');stored_hash=sha256(stored_content).hexdigest()
    if original not in policy['source_sha256s']or stored_hash not in {original,source.get('derived_sha256')}:
        raise ValueError('Байты документа не совпали с проверенным оригиналом/диапазоном')
    ids=coverage_subdivision_ids
    if not isinstance(ids,list)or not ids or ids!=sorted(set(ids))or any(type(i)is not int or i not in set(event.unit_ids)for i in ids):
        raise ValueError('Кафедры покрытия должны быть явным проверенным подмножеством кафедр мероприятия')
    rows=proposal.get('row_provenance')
    if not isinstance(rows,list)or not rows or any(not isinstance(r,dict)for r in rows):
        raise ValueError('Нет построчной исходной доказательной базы')
    from src.services.memo_participants import identity
    protected={identity(row):row for row in event.participants if row.profile_id is None and row.source not in {'memo','documentary'}}
    collisions=sorted({protected[identity(row)].id for row in proposal['participants']if row.profile_id is None and identity(row)in protected})
    reasons=['Совпадение с ручной несопоставленной записью: источник и ФИО сохранены, подсчёт/покрытие требуют проверки']if collisions else []
    if excel_verified:reasons.extend(excel.get('review_reasons',[]))
    marker={'schema':SCHEMA,'status':'needs_review'if reasons else'confirmed','event_id':event.id,'import_fingerprint':policy['fingerprint'],
        'original_sha256':original,'document_sha256':stored_hash,'source_pages':source.get('selected_pages'),
        'event_title':event.title,'held_on':event.held_on.isoformat()if event.held_on else '',
        'coverage_subdivision_ids':ids,'row_provenance':rows,'evidence_roles':proposal.get('evidence_roles',[]),
        'unresolved':proposal.get('unresolved',0),'manual_collision_participant_ids':collisions,'reasons':reasons}
    if proposal.get('scan_reconciliation') is not None:
        marker['reported_roster_occurrences']=proposal['reported_roster_occurrences']
        marker['scan_reconciliation']=proposal['scan_reconciliation']
    if excel_verified:marker.update(excel_authority_proof=excel,ai_verified=False,source_origin='excel_fallback')
    marker['proof_sha256']=_fingerprint(marker)
    old=documentary_marker(document)
    if document.confirmed_at is not None:
        if old is not None and old['proof_sha256']==marker['proof_sha256']:
            return {'status':'preserved','document_id':document.id}
        raise ValueError('Подтверждённый документ изменился; автоматическая перезапись отключена')
    if event.status==STATUS_CANCELLED or event.review_status=='accepted' or(event.held_on is None and not excel_verified):
        raise ValueError('Нельзя автоматически менять отменённое/принятое событие или угадывать фактическую дату')
    from src.services.roster_completeness import omissions
    if omissions(event,document,[{'full_name':p.full_name}for p in proposal['participants']],set(coverage_subdivision_ids)):
        raise ValueError('Неполное распознавание или расхождение с сохранённым списком; фактические участники не изменены')
    if excel_verified:
        from src.services.source_occurrence_groups import enrich_owned_source_groups
        await enrich_owned_source_groups(session,event,document,proposal,policy,users_client=users_client,files_client=files_client)
    from src.services.memo_participants import apply_memo_participants
    from src.services.duplicate_source_roster import from_proposal
    duplicate_proof=from_proposal(event,document,proposal,stored_hash,verified_full=source_verified_full,
        coverage_subdivision_ids=coverage_subdivision_ids,signed=_genuine_memo)
    await apply_memo_participants(session,event,document,proposal['participants'],duplicate_source_proof=duplicate_proof)
    value=metadata(document);value['_source_sha256']=stored_hash;value[KEY]=marker
    if excel_verified:value[EXCEL_KEY]=excel
    document.recognition_json=json.dumps(value,ensure_ascii=False)
    document.confirmed_at=None if reasons else datetime.now(timezone.utc);document.confirmed_by_name=actor_name
    await session.flush()
    return {'status':'needs_review'if reasons else'applied','document_id':document.id,'unresolved':proposal.get('unresolved',0),'reasons':reasons,'reload_relations':True}


def evidence_summary(document):
    pending=metadata(document).get('documentary_evidence')
    if document.kind in {DOC_OTHER,DOC_MEMO} and isinstance(pending,dict) and '_documentary_ai_v1' in metadata(document):
        return {key:pending[key]for key in ('status','reasons','roles','source_pages','participants','unresolved','server_ai_verified','reconciliation','ai_attempted','ai_status','ai_errors','source_origin')if key in pending}
    memo_ai=metadata(document).get('_server_memo_ai_v1')
    if document.kind==DOC_MEMO and isinstance(memo_ai,dict):
        value=metadata(document)
        return {'status':'confirmed'if document.confirmed_at is not None else'needs_review','roles':['signed_memo'],
                'server_ai_verified':memo_ai.get('complete_verified')is True,'source_pages':memo_ai.get('source_pages',[]),
                'participants':len(value.get('participants')or[]),'reasons':(value.get('auto_apply')or{}).get('reasons',[])}
    marker=documentary_ownership(document)
    if marker is not None:
        return {'status':marker['status'],'reasons':marker.get('reasons',[]),'roles':marker.get('evidence_roles',[]),
                'source_sha256':marker['original_sha256'],'document_sha256':marker['document_sha256'],
                'source_pages':marker.get('source_pages',[]),'subdivision_ids':marker.get('coverage_subdivision_ids',[]),
                'participants':len(marker.get('row_provenance',[])),'unresolved':marker.get('unresolved',0)}
    pending=metadata(document).get('documentary_evidence')
    if document.kind==DOC_OTHER and isinstance(pending,dict):
        return {'status':'needs_review','roles':pending.get('roles',[]),'reasons':pending.get('reasons',[]),
                'source_pages':(pending.get('source')or{}).get('selected_pages',[])}
    return None


async def apply_historical_memo_attendance(session,event,document,proposal,*,stored_content,actor_name='',users_client=None):
    """Explicit zero-import exception for genuine source SZ, unmatched retained.

    All legacy source/event/author/basis checks still run. Only exact canonical
    matching is optional by the user's historical-source instruction; no guessed
    profile/group is substituted and normal public memo auto-apply stays strict.
    """
    from src.services.automatic_document_application import _memo_checks, _department_ids
    if document.kind!=DOC_MEMO or not isinstance(proposal.get('memo_recognition'),dict):
        raise ValueError('Источник не является подтверждаемой служебной запиской')
    value=dict(proposal['memo_recognition'])
    value['participants']=[dict(source_name=r['full_name'],source_group=r['group_title'],full_name=r['full_name'],group_title=r['group_title'])for r in proposal['rows']]
    reasons,units,held,number,day,kind=_memo_checks(event,value,require_matching=False)
    order=event.latest_documents.get('order')
    if order is None or not order.has_requisites or (order.doc_number,order.doc_date,order.order_type)!=(number,day,kind):
        reasons.append('Номер, дата и вид основания СЗ не совпали с подтверждённым документом')
    if reasons:
        raise ValueError('; '.join(dict.fromkeys(reasons)))
    for participant in proposal['participants']:participant.source='memo'
    result=await apply_documentary_attendance(session,event,document,proposal,stored_content=stored_content,
        coverage_subdivision_ids=units,actor_name=actor_name,_genuine_memo=True,users_client=users_client,files_client=files_client)
    if result['status']=='preserved':
        return result
    stored=metadata(document)
    stored.update(value);stored['_memo_confirmation_required']=True;stored['_memo_subdivision_ids']=units
    document.recognition_json=json.dumps(stored,ensure_ascii=False)
    if users_client is not None:
        from src.services.accompanying_staff import apply_recognized_companions
        await apply_recognized_companions(event,document,users_client)
    await session.flush()
    return result
