"""Explicit human attestation of a PDF and an existing actual participant roster.

This only supplies the reporting-document stage. It never creates attendance,
changes document kinds/AI facts, or supplies missing order requisites.
"""
from __future__ import annotations
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from src.db.models import DOC_OTHER, DOC_MEMO, DOC_ORDER, STATUS_CANCELLED
from src.services.memo_participants import metadata, snapshot

KEY = 'reporting_evidence_confirmations_v1'
SCHEMA = 'manual-reporting-evidence-v1'
ROLES = {'program', 'theses', 'participant_appendix', 'report', 'signed_memo', 'other_report'}


def auto_evidence_role(document):
    value=metadata(document)
    roles=set((value.get('documentary_evidence')or{}).get('roles')or[])
    roles.update((value.get('_documentary_evidence_v1')or{}).get('evidence_roles')or[])
    mapping={'signed_memo':'signed_memo','participation_report':'report','participant_results':'participant_appendix','conference_abstract':'theses','order_appendix':'participant_appendix','program':'program'}
    for role in mapping:
        if role in roles:return mapping[role]
    return 'other_report'  # A storage slot or filename is not proof of document type.


def fingerprint(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def event_metadata(event):
    try:
        value = json.loads(event.templates_json or '{}')
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _roster(event):
    return sorted(({'participant_id': p.id, **snapshot(p)} for p in event.participants), key=lambda p: p['participant_id'])


def _event_binding(event):
    order = event.latest_documents.get(DOC_ORDER)
    return {'event_id': event.id, 'event_title': event.title, 'academic_year': event.academic_year,
            'held_on': event.held_on.isoformat() if event.held_on else None,
            'subdivision_ids': sorted(set(event.unit_ids)),
            'order': {'document_id': order.id, 'file_id': order.file_id, 'number': order.doc_number,
                      'date': order.doc_date.isoformat() if order.doc_date else None,
                      'kind': order.order_type} if order is not None else None}


def _document_binding(document):
    return {'document_id': document.id, 'file_id': document.file_id, 'kind': document.kind,
            'document_sha256': metadata(document).get('_source_sha256'), 'size_bytes': document.size_bytes}


def _historical_order_roster_valid(event, document):
    """A retained whole-order import may carry the complete actual Excel roster.

    This deliberately does not call documentary_roster_complete: reporting
    coverage itself uses this predicate. Ordinary orders remain ineligible.
    """
    from collections import Counter
    from src.services.documentary_evidence_application import policy_for, documentary_ownership
    from src.services.native_document_roles import retained_excel_order_ownership
    from src.services.reported_excel_authority import KEY as EXCEL_KEY, valid_marker
    from src.services.reported_roster_evidence import verify_reported_roster_coverage
    from src.services.reported_basis_evidence import canonical_reported_basis
    from src.services.memo_participants import contribution
    policy = policy_for(event)
    order = event.latest_documents.get(DOC_ORDER)
    if (document.kind != DOC_ORDER or policy is None
            or policy.get('allow_excel_authority_on_AI_failure') is not True
            or order is None or order.id != document.id
            or not retained_excel_order_ownership(document)):
        return False
    value = metadata(document)
    basis = canonical_reported_basis(event)
    if (basis is None or document.doc_number != basis['order_number'] or document.doc_date is None
            or document.doc_date.isoformat() != basis['order_date']
            or value['_native_order_role_promotion_v1'].get('basis_proof_sha256') != basis['proof_sha256']):
        return False
    marker, excel = documentary_ownership(document), value.get(EXCEL_KEY)
    if (marker is None or not valid_marker(event, document, excel)
            or marker.get('excel_authority_proof') != excel
            or marker.get('event_id') != event.id or marker.get('event_title') != event.title
            or marker.get('import_fingerprint') != policy['fingerprint']
            or marker.get('original_sha256') not in policy['source_sha256s']
            or marker.get('manual_collision_participant_ids')):
        return False
    required = set(event.unit_ids)
    ids = marker.get('coverage_subdivision_ids')
    if (not isinstance(ids, list) or not ids
            or any(type(i) is not int or i not in required for i in ids) or ids != sorted(set(ids)) or not required <= set(ids)
            or not verify_reported_roster_coverage(policy.get('reported_roster_proof'), marker.get('reported_roster_occurrences', []))):
        return False
    rows = policy.get('reported_roster_rows')
    provenance = marker.get('row_provenance')
    if (not isinstance(rows, list) or not rows or any(not isinstance(row, dict) or not isinstance(row.get('source_name'), str) for row in rows)
            or not isinstance(provenance, list) or any(not isinstance(row, dict) or not isinstance(row.get('full_name'), str) for row in provenance)):
        return False
    expected = Counter(row['source_name'] for row in rows)
    current = {p.id:p for p in event.participants}
    entries = contribution(document)
    return (Counter(p.full_name for p in event.participants) == expected
            and Counter(row['full_name'] for row in provenance) == expected
            and len(entries) == len(event.participants) == sum(expected.values())
            and all(type(entry.get('participant_id')) is int for entry in entries)
            and {entry.get('participant_id') for entry in entries} == set(current)
            and all(entry.get('snapshot') == snapshot(current[entry['participant_id']]) for entry in entries))


def _base_valid(event, document):
    value = metadata(document)
    source_digest = value.get('_source_sha256')
    state = value.get('_documentary_ai_v1')
    if (getattr(document, 'recognition_status', '') == 'pending'
            or (isinstance(state,dict) and state.get('status') in {'queued','processing'})):
        return False
    if (event.status == STATUS_CANCELLED or event.held_on is None or not event.participants
            or document.event_id != event.id or document.kind not in {DOC_OTHER, DOC_MEMO, DOC_ORDER}
            or not document.file_id or not isinstance(source_digest,str) or re.fullmatch('[0-9a-f]{64}',source_digest) is None
            or not set(event.unit_ids)):
        return False
    order = event.latest_documents.get(DOC_ORDER)
    return (order is not None and order.has_requisites
            and (document.kind != DOC_ORDER or _historical_order_roster_valid(event, document)))


def preview(event, document):
    if not _base_valid(event, document):
        raise ValueError('Нужны фактическая дата, список участников, PDF и распорядительный документ с подтверждёнными номером и датой')
    return {'evidence_role':auto_evidence_role(document),'source':'actual_roster','event_id': event.id, 'document_id': document.id,
            'expected_event_fingerprint': fingerprint(_event_binding(event)),
            'expected_roster_fingerprint': fingerprint(_roster(event)),
            'expected_document_sha256': metadata(document)['_source_sha256'],
            'participants': len(event.participants), 'unresolved': sum(p.profile_id is None for p in event.participants),
            'subdivision_ids': sorted(set(event.unit_ids))}


def _entries(event):
    value = event_metadata(event).get(KEY)
    return value.get('documents', {}) if isinstance(value, dict) and value.get('schema') == SCHEMA and isinstance(value.get('documents'), dict) else {}


def valid_markers(event, *, entries=None):
    """Return only confirmations still bound to current facts, roster and files."""
    entries = _entries(event) if entries is None else entries
    if not entries:
        return []
    output = []
    current_binding = _event_binding(event)
    current_roster_fingerprint = fingerprint(_roster(event))
    for document in event.documents:
        entry = entries.get(str(document.id))
        if not isinstance(entry, dict) or not _base_valid(event, document):
            continue
        claimed = entry.get('proof_sha256')
        if claimed != fingerprint({k:v for k,v in entry.items() if k != 'proof_sha256'}):
            continue
        ids = entry.get('coverage_subdivision_ids')
        if (entry.get('schema') != SCHEMA or entry.get('event_binding') != current_binding
                or entry.get('roster_fingerprint') != current_roster_fingerprint
                or entry.get('document_binding') != _document_binding(document)
                or entry.get('evidence_role') not in ROLES or entry.get('confirmation_method') != 'manual'
                or type(entry.get('actor_id')) is not int or entry['actor_id'] <= 0
                or entry.get('confirm_document_supports_event') is not True
                or entry.get('confirm_roster_is_actual') is not True
                or not isinstance(entry.get('confirmed_at'), str)
                or not isinstance(ids, list) or not ids or any(type(i) is not int or i not in set(event.unit_ids) for i in ids)
                or ids != sorted(set(ids))):
            continue
        output.append((document, entry))
    return output


def confirmation_summaries(event):
    entries = _entries(event)
    if not entries:
        return {}
    valid = {doc.id:entry for doc,entry in valid_markers(event, entries=entries)}
    summaries = {}
    for document in event.documents:
        if str(document.id) not in entries:
            continue
        entry = valid.get(document.id)
        summaries[document.id] = ({'status':'confirmed','evidence_role':entry['evidence_role'],
            'participants':len(event.participants),'confirmed_at':entry['confirmed_at'],
            'confirmed_by_name':entry.get('actor_name',''),'coverage_subdivision_ids':entry['coverage_subdivision_ids']}
            if entry is not None else {'status':'stale'})
    return summaries


def coverage_documents(event):
    """A valid manual attestation may complement genuine confirmed SZ scans.

    Ordinary events without a manual attestation keep their existing memo gates.
    Supplemental SZ contributions must still match the current actual roster.
    """
    manual = valid_markers(event)
    if not manual:
        return []
    output = list(manual)
    manual_ids = {doc.id for doc, _ in manual}
    current = {p.id:p for p in event.participants}
    required = set(event.unit_ids)
    for document in event.documents:
        if (document.id in manual_ids or document.kind != DOC_MEMO or document.event_id != event.id
                or document.confirmed_at is None or not document.file_id or document.size_bytes <= 0):
            continue
        value = metadata(document)
        state = value.get('_documentary_ai_v1')
        if (getattr(document,'recognition_status','') == 'pending'
                or (isinstance(state,dict) and state.get('status') in {'queued','processing'})):
            continue
        digest = value.get('_source_sha256')
        ids = value.get('_memo_subdivision_ids')
        ownership = value.get('_memo_participants_v1')
        entries = ownership.get('rows') if isinstance(ownership,dict) else None
        if (not isinstance(digest, str) or re.fullmatch('[0-9a-f]{64}', digest) is None
                or not isinstance(ids, list) or not ids or any(type(i) is not int or i not in required for i in ids)
                or ids != sorted(set(ids))
                or not isinstance(entries, list) or not entries
                or any(not isinstance(row,dict) or row.get('participant_id') not in current
                       or row.get('snapshot') != snapshot(current[row['participant_id']]) for row in entries)):
            continue
        confirmed_source = value.get('_memo_confirmed_source_sha256')
        server = value.get('_server_memo_ai_v1')
        if confirmed_source is None and isinstance(server,dict):
            confirmed_source = server.get('source_sha256')
        if confirmed_source is None:
            from src.services.documentary_evidence_application import documentary_marker
            marker = documentary_marker(document)
            if marker is not None:
                confirmed_source = marker.get('document_sha256')
        if confirmed_source != digest:
            continue
        output.append((document, {'document_binding':_document_binding(document),
            'coverage_subdivision_ids':ids, 'confirmation_method':'signed_memo'}))
    return output


def reporting_coverage_complete(event):
    required = set(event.unit_ids)
    covered = {unit for _, entry in coverage_documents(event) for unit in entry['coverage_subdivision_ids']}
    return bool(required) and required <= covered


def confirm(event, document, *, content, expected_event_fingerprint, expected_roster_fingerprint,
            expected_document_sha256, coverage_subdivision_ids, evidence_role, actor_id, actor_name,
            confirm_document_supports_event, confirm_roster_is_actual, note=''):
    """Caller holds the normal event row lock and downloaded current PDF bytes."""
    if event.review_status == 'accepted' or event.status == STATUS_CANCELLED:
        raise ValueError('Принятое или отменённое мероприятие не изменяется')
    if (type(actor_id) is not int or actor_id <= 0 or confirm_document_supports_event is not True
            or confirm_roster_is_actual is not True or evidence_role not in ROLES):
        raise ValueError('Требуется явное подтверждение документа и фактического списка уполномоченным пользователем')
    current = preview(event, document)
    if any(current[key] != value for key,value in [('expected_event_fingerprint',expected_event_fingerprint),
            ('expected_roster_fingerprint',expected_roster_fingerprint), ('expected_document_sha256',expected_document_sha256)]):
        raise ValueError('Карточка, файл или участники изменились: обновите данные перед подтверждением')
    ids = coverage_subdivision_ids
    if not isinstance(ids, list) or not ids or any(type(i) is not int or i not in set(event.unit_ids) for i in ids) or ids != sorted(set(ids)):
        raise ValueError('Укажите кафедры мероприятия, для которых подтверждается документ')
    if not content.startswith(b'%PDF-') or sha256(content).hexdigest() != expected_document_sha256 or len(content) != document.size_bytes:
        raise ValueError('Байты PDF не совпали с загруженным документом')
    import pymupdf
    try:
        with pymupdf.open(stream=content, filetype='pdf') as pdf:
            if pdf.is_encrypted or not 0 < len(pdf) <= 512:
                raise ValueError('PDF защищён, пуст или превышает допустимое число страниц')
    except Exception as exc:
        raise ValueError('Нужен корректный незашифрованный PDF допустимого размера') from exc
    from src.services.documentary_evidence_application import policy_for
    policy = policy_for(event)
    if policy is not None:
        from collections import Counter
        from src.services.automatic_document_application import norm
        expected = Counter(norm(r['source_name']) for r in policy.get('reported_roster_rows', []))
        actual = Counter(norm(p.full_name) for p in event.participants)
        if policy.get('allow_excel_authority_on_AI_failure') is not True or not expected or expected != actual:
            raise ValueError('Исторический список не совпадает с явно разрешённым исходным Excel-отчётом')
    fields = {'schema': SCHEMA, 'event_binding': _event_binding(event),
              'roster_fingerprint': current['expected_roster_fingerprint'], 'document_binding': _document_binding(document),
              'coverage_subdivision_ids': ids, 'evidence_role': evidence_role, 'confirmation_method': 'manual',
              'confirm_document_supports_event': True, 'confirm_roster_is_actual': True, 'ai_verified': False}
    existing = _entries(event).get(str(document.id))
    if isinstance(existing, dict) and all(existing.get(k) == v for k,v in fields.items()) and any(d.id == document.id for d,_ in valid_markers(event)):
        return {'status':'preserved','document_id':document.id,'participants':len(event.participants)}
    entry = {**fields, 'actor_id': actor_id, 'actor_name': actor_name[:255],
             'confirmed_at': datetime.now(timezone.utc).isoformat(), 'note':note.strip()[:1000]}
    entry['proof_sha256'] = fingerprint(entry)
    value = event_metadata(event)
    entries = dict(_entries(event)); entries[str(document.id)] = entry
    value[KEY] = {'schema':SCHEMA,'documents':entries}
    event.templates_json = json.dumps(value, ensure_ascii=False)
    return {'status':'confirmed','document_id':document.id,'participants':len(event.participants),'unresolved':current['unresolved']}
