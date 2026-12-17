"""Narrow duplicate-report reuse. It preserves canonical rows, never guesses IDs.

A whole verified roster must match a source-owned current contribution exactly
by literal historical name/group multiset and same original or signed context.
"""
from collections import Counter, defaultdict
from hashlib import sha256
import json,re,unicodedata

KEY='_memo_verified_source_roster_v1'
REUSE_KEY='_memo_duplicate_source_reuse_v1'
SCHEMA='verified-source-roster-v1'


class DuplicateSourceIdentityConflict(ValueError):
    pass


def fingerprint(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def literal(value):
    return ' '.join(unicodedata.normalize('NFC',str(value or'')).split())


def pair(row):
    if isinstance(row,dict):return literal(row.get('full_name')),literal(row.get('group_title',row.get('study_group_title','')))
    return literal(row.full_name),literal(row.study_group_title)


def checked(proof):
    if not isinstance(proof,dict)or proof.get('schema')!=SCHEMA:return False
    raw={k:v for k,v in proof.items()if k!='proof_sha256'}
    rows=proof.get('rows');pages=proof.get('source_pages');context=proof.get('signed_context')
    if (not isinstance(rows,list)or not rows or any(not isinstance(row,dict)or not isinstance(row.get('full_name'),str)
            or not row['full_name'].strip()or not isinstance(row.get('group_title'),str)for row in rows)
            or not isinstance(pages,list)or any(type(page)is not int or page<1 for page in pages)or pages!=sorted(set(pages))):
        return False
    if context is not None:
        from datetime import date
        if not isinstance(context,dict):return False
        units=context.get('author_subdivision_ids')
        if (context.get('event_id')!=proof.get('event_id')or context.get('held_on')!=proof.get('held_on')
                or not isinstance(context.get('order_number'),str)or not context['order_number'].strip()
                or context.get('order_type')not in {'directive','decree'}or not isinstance(units,list)or not units
                or any(type(unit)is not int or unit<1 for unit in units)or units!=sorted(set(units))):return False
        try:date.fromisoformat(context['held_on']);date.fromisoformat(context['order_date'])
        except (KeyError,TypeError,ValueError):return False
    return (proof.get('proof_sha256')==fingerprint(raw)and type(proof.get('event_id'))is int
        and all(isinstance(proof.get(key),str)and re.fullmatch('[0-9a-f]{64}',proof[key])is not None
            for key in ['original_sha256','source_sha256']))


def build_proof(event,document,rows,*,source_sha256,original_sha256=None,source_pages=None,verified_full=False,signed_context=None):
    if not rows or not isinstance(source_sha256,str)or re.fullmatch('[0-9a-f]{64}',source_sha256)is None:return None
    proof={'schema':SCHEMA,'event_id':event.id,'event_title':event.title,
        'held_on':event.held_on.isoformat()if event.held_on else None,'document_id':document.id,'file_id':document.file_id,
        'source_sha256':source_sha256,'original_sha256':original_sha256 or source_sha256,
        'source_pages':source_pages or[],'verified_full':verified_full is True,
        'signed_context':signed_context,'rows':[{'full_name':pair(row)[0],'group_title':pair(row)[1]}for row in rows]}
    proof['proof_sha256']=fingerprint(proof)
    return proof if checked(proof)else None


def from_proposal(event,document,proposal,source_sha256,*,verified_full=False,coverage_subdivision_ids=(),signed=False):
    from src.services.documentary_evidence_application import policy_for
    source=proposal.get('source')or{};original=source.get('original_sha256')or source_sha256;pages=source.get('selected_pages')or[]
    policy=policy_for(event);mapping=(policy.get('source_documents')or{}).get(source_sha256)if policy else None
    if isinstance(mapping,dict):original=mapping.get('original_sha256');pages=mapping.get('source_pages')or[]
    order=event.latest_documents.get('order');context=None
    if signed and order is not None and order.has_requisites and event.held_on and coverage_subdivision_ids:
        context={'event_id':event.id,'held_on':event.held_on.isoformat(),'order_number':order.doc_number,
            'order_date':order.doc_date.isoformat(),'order_type':order.order_type,'author_subdivision_ids':sorted(coverage_subdivision_ids)}
    return build_proof(event,document,proposal.get('row_provenance')or[],source_sha256=source_sha256,
        original_sha256=original,source_pages=pages,verified_full=verified_full,signed_context=context)


def memo_proof(event,document,rows,coverage):
    from src.services.memo_participants import metadata
    from src.services.automatic_document_application import _memo_checks
    value=metadata(document);server=value.get('_server_memo_ai_v1')or{};state=value.get('_documentary_ai_v1')or{}
    digest=value.get('_source_sha256');full=server.get('complete_verified')is True or state.get('complete_verified')is True
    if not full:return None
    if server.get('complete_verified')is True and server.get('source_sha256')!=digest:return None
    reasons,units,held,number,day,kind=_memo_checks(event,value,require_matching=False)
    order=event.latest_documents.get('order')
    if reasons or sorted(units)!=sorted(coverage)or order is None or not order.has_requisites or (order.doc_number,order.doc_date,order.order_type)!=(number,day,kind):return None
    raw=[{'full_name':r.get('source_name')or r.get('full_name'),'group_title':r.get('source_group')if r.get('source_group')is not None else r.get('group_title','')}for r in value.get('participants',[])if isinstance(r,dict)]
    if Counter(pair(r)for r in raw)!=Counter(pair(r)for r in rows):return None
    proposal={'row_provenance':raw,'source':{'selected_pages':server.get('source_pages')or(state.get('complete_source')or{}).get('selected_pages')or[]}}
    return from_proposal(event,document,proposal,digest,verified_full=True,coverage_subdivision_ids=coverage,signed=True)


def source_proof(event,document,current):
    """Read source identity separately from editable canonical snapshots."""
    from src.services.memo_participants import metadata,contribution
    value=metadata(document);proof=value.get(KEY)
    if not checked(proof):
        from src.services.documentary_evidence_application import documentary_ownership
        marker=documentary_ownership(document)
        if marker is not None and marker.get('event_id')==event.id:
            proof=build_proof(event,document,marker.get('row_provenance')or[],source_sha256=marker.get('document_sha256'),
                original_sha256=marker.get('original_sha256'),source_pages=marker.get('source_pages'),
                verified_full=(value.get('_documentary_ai_v1')or{}).get('complete_verified')is True)
        elif document.kind=='memo'and document.confirmed_at is not None:
            raw=[{'full_name':r.get('source_name')or r.get('full_name'),
                'group_title':r.get('source_group')if r.get('source_group')is not None else r.get('group_title','')}
                for r in value.get('participants',[])if isinstance(r,dict)]
            proof=memo_proof(event,document,raw,value.get('_memo_subdivision_ids')or[])
    if (not checked(proof)or proof.get('event_id')!=event.id or proof.get('document_id')!=document.id
            or proof.get('file_id')!=document.file_id or proof.get('source_sha256')!=value.get('_source_sha256')):
        return None
    return proof


def previous_proof(event,document,current):
    from src.services.memo_participants import metadata,contribution,snapshot
    value=metadata(document);refs=contribution(document)
    if not refs or any(r.get('participant_id')not in current or r.get('snapshot')!=snapshot(current[r['participant_id']])for r in refs):return None
    proof=source_proof(event,document,current)
    if proof is None:return None
    rows=[current[r['participant_id']]for r in refs]
    if Counter(pair(r)for r in rows)!=Counter(pair(r)for r in proof['rows']):
        # Several source sections can name the same already-known person.
        # Preserve those literal occurrences while reusing their one canonical
        # ID only through a prior recorded link or a prior exact known PID.
        expanded=[];audit=value.get(REUSE_KEY)or{}
        links=audit.get('rows')if audit.get('source_proof_sha256')==proof['proof_sha256']else None
        if isinstance(links,list)and len(links)==len(proof['rows'])and [r.get('proposed_index')for r in links]==list(range(len(links))):
            for index,link in enumerate(links):
                row=current.get(link.get('participant_id'))
                if row is None or link.get('preserved_snapshot')!=snapshot(row)or pair(row)!=pair(proof['rows'][index]):
                    expanded=[];break
                expanded.append(row)
        if not expanded:
            marker=value.get('_documentary_evidence_v1')or{}
            raw=marker.get('row_provenance')or value.get('participants')or[]
            source_rows=[{'full_name':r.get('source_name')or r.get('full_name'),
                'group_title':r.get('source_group')if r.get('source_group')is not None else r.get('group_title',''),
                'profile_id':r.get('profile_id')}for r in raw if isinstance(r,dict)]
            if Counter(pair(r)for r in source_rows)!=Counter(pair(r)for r in proof['rows']):return None
            for source_row in source_rows:
                matches=[row for row in rows if source_row.get('profile_id')is not None
                    and row.profile_id==source_row['profile_id']and pair(row)==pair(source_row)]
                if len(matches)!=1:return None
                expanded.append(matches[0])
        if Counter(pair(r)for r in expanded)!=Counter(pair(r)for r in proof['rows']):return None
        rows=expanded
    return proof,rows


def reuse_rows(event,document,incoming,proof):
    """Return proposed-index -> existing row only for a whole duplicate source."""
    from src.services.memo_participants import snapshot,metadata
    if not checked(proof):return {},None
    if proof.get('document_id')!=document.id or proof.get('file_id')!=document.file_id or proof.get('source_sha256')!=metadata(document).get('_source_sha256'):return {},None
    if proof.get('event_id')!=event.id or proof.get('event_title')!=event.title or proof.get('held_on')!=(event.held_on.isoformat()if event.held_on else None):return {},None
    if Counter(pair(p)for p in incoming)!=Counter(pair(r)for r in proof['rows']):return {},None
    current={p.id:p for p in event.participants}
    for previous in sorted(event.documents,key=lambda d:d.id):
        if previous.id==document.id:continue
        old=previous_proof(event,previous,current)
        if old is None:
            prior=source_proof(event,previous,current)
            if prior is not None:
                lineage=prior.get('original_sha256')==proof.get('original_sha256')
                signed=(prior.get('verified_full')is True and prior.get('signed_context')is not None
                    and prior['signed_context']==proof.get('signed_context')and all(pair(p)[1]for p in incoming))
                if (lineage or signed)and Counter(pair(r)for r in prior['rows'])==Counter(pair(r)for r in proof['rows']):
                    raise DuplicateSourceIdentityConflict('Повторный источник: прежний состав изменён вручную или его связь с документом устарела; требуется проверка без повторного добавления студентов')
            continue
        prior,rows=old
        lineage=prior.get('original_sha256')==proof.get('original_sha256')
        signed=(prior.get('verified_full')is True and prior.get('signed_context')is not None
            and prior['signed_context']==proof.get('signed_context')and all(pair(p)[1]for p in incoming))
        if not(lineage or signed)or Counter(pair(p)for p in rows)!=Counter(pair(p)for p in incoming):continue
        if proof.get('verified_full')is not True:
            raise DuplicateSourceIdentityConflict('Повторный источник не подтверждён полностью; существующий состав сохранён до проверки')
        buckets=defaultdict(list)
        for row in rows:buckets[pair(row)].append(row)
        proposed_buckets=defaultdict(list)
        for index,row in enumerate(incoming):proposed_buckets[pair(row)].append((index,row))
        reuse={}
        for key,proposals in proposed_buckets.items():
            candidates=list(buckets[key]);known={row.profile_id for row in candidates if row.profile_id is not None}
            if len({row.id for row in candidates})>1 and known and any(p.profile_id is None for _,p in proposals):
                raise DuplicateSourceIdentityConflict('Повторный документ: одинаковые ФИО и группа имеют разные профили; требуется проверка соответствий')
            for index,proposed in proposals:
                exact=next((row for row in candidates if proposed.profile_id is not None and row.profile_id==proposed.profile_id),None)
                row=exact or candidates[0]
                if proposed.profile_id is not None and row.profile_id is not None and proposed.profile_id!=row.profile_id:
                    raise DuplicateSourceIdentityConflict('Повторный документ содержит другое однозначное соответствие профилю; автоматическое объединение отключено')
                candidates.remove(row);reuse[index]=row
        audit={'schema':'duplicate-source-reuse-v1','previous_document_id':previous.id,'same_original':lineage,
            'same_signed_context':signed,'rows':[{'proposed_index':i,'participant_id':row.id,'preserved_snapshot':snapshot(row)}for i,row in sorted(reuse.items())],
            'source_proof_sha256':proof['proof_sha256'],'raw_recognition_changed':False,'profile_assignment_changed':False}
        return reuse,audit
    return {},None
