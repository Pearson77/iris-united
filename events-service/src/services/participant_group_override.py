"""Event-local group projection. Signed/source participation fields stay immutable."""
from collections.abc import Mapping
from datetime import datetime, timezone
from hashlib import sha256
import json

SCHEMA = 'event-participant-group-v1'

def value(row, key, default=None):
    return row.get(key, default) if isinstance(row, Mapping) else getattr(row, key, default)

def fingerprint(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()

def group_version(row):
    return fingerprint({'participant_id': value(row,'id'), 'event_id': value(row,'event_id'),
        'profile_id':value(row,'profile_id'),'full_name':value(row,'full_name'),
        'source_id':value(row,'study_group_id'), 'source_title':value(row,'study_group_title',''),
        'override':value(row,'group_override_json')})

def override(row):
    raw = value(row,'group_override_json')
    try: data = json.loads(raw) if isinstance(raw,str) else raw
    except (ValueError,TypeError): return None
    if not isinstance(data,dict): return None
    group_id, title = data.get('group_id'), data.get('group_title')
    name=data.get('full_name')
    name_valid=isinstance(name,str) and bool(name.strip()) and len(name)<=512 and not any(ord(c)<32 for c in name)
    if (data.get('schema') != SCHEMA or data.get('event_id') != value(row,'event_id')
            or data.get('participant_id') != value(row,'id') or data.get('source') not in {'manual_event','profile_current'}
            or type(data.get('actor_id')) is not int or data['actor_id'] <= 0
            or not isinstance(title,str) or (not title.strip() and not name_valid) or len(title)>255
            or (name is not None and not name_valid)
            or any(ord(c)<32 for c in title) or (group_id is not None and (type(group_id) is not int or group_id<=0))
            or data.get('proof_sha256') != fingerprint({k:v for k,v in data.items() if k!='proof_sha256'})):
        return None
    return data

def effective_name(row):
    data=override(row)
    return data['full_name'] if data is not None and data.get('full_name') else str(value(row,'full_name','') or '')

def effective_group(row):
    data = override(row)
    if data is not None:
        return {'id':data['group_id'],'title':data['group_title'],'source':data['source'],'overridden':True}
    return {'id':value(row,'study_group_id'),'title':str(value(row,'study_group_title','') or ''),
            'source':'source' if value(row,'study_group_id') or str(value(row,'study_group_title','') or '').strip() else 'missing',
            'overridden':False}

def source_group_present(row):
    title=str(value(row,'study_group_title','') or '').strip()
    return bool(value(row,'study_group_id') or (title.casefold() not in {'','—','-','нет данных','н/д','неизвестно'} and not any(c in title for c in '*_?')))

def apply_group(row, *, expected_version, group_id=None, group_title='', source='manual_event',
                actor_id, actor_name='', reset=False, source_profile_id=None, source_note='', source_reference='', asserted_source='manual', full_name=None, verified_profile_correction=False):
    """Caller owns the event row lock; no user/profile/enrollment writes exist here."""
    if expected_version != group_version(row):
        raise ValueError('Группа изменена в другой вкладке. Обновите карточку.')
    if type(actor_id) is not int or actor_id <= 0:
        raise ValueError('Требуется авторизованный пользователь')
    before = effective_group(row)
    if reset:
        if value(row,'group_override_json') is None: return False, before, before
        row.group_override_json = None
        return True, before, effective_group(row)
    old = override(row)
    name=full_name if full_name is not None else (old.get('full_name') if old is not None else None)
    if name is not None:
        if not isinstance(name,str) or not name.strip() or len(name)>512 or any(ord(c)<32 for c in name): raise ValueError('Укажите корректное полное ФИО')
        name=' '.join(name.split())
        if name==str(value(row,'full_name','') or ''): name=None
    title = ' '.join(str(group_title).split())
    if (source not in {'manual_event','profile_current'} or (title.casefold() in {'','—','-','нет данных','н/д','неизвестно'} and not (title=='' and name)) or len(title)>255
            or any(ord(c)<32 for c in str(group_title))
            or (group_id is not None and (type(group_id) is not int or group_id<=0))):
        raise ValueError('Укажите корректную учебную группу')
    if source=='profile_current' and source_group_present(row) and not verified_profile_correction:
        raise ValueError('Текущая группа профиля подставляется только при отсутствии группы в исходных данных')
    if asserted_source not in {'manual','document','excel'}: raise ValueError('Неизвестный источник группы')
    if (before == {'id':group_id,'title':title,'source':source,'overridden':True} and old is not None
            and old.get('source_note','')==str(source_note)[:1000] and old.get('source_reference','')==str(source_reference)[:2000]
            and old.get('asserted_source','manual')==('profile' if source=='profile_current' else asserted_source) and old.get('full_name')==name):
        return False, before, before
    history = list(old.get('history',[])) if old is not None else []
    if old is not None:
        history.append({k:old.get(k) for k in ['group_id','group_title','source','actor_id','actor_name','changed_at','source_note','source_reference','asserted_source','full_name']})
    data = {'schema':SCHEMA,'event_id':value(row,'event_id'),'participant_id':value(row,'id'),
        'group_id':group_id,'group_title':title,'full_name':name,'source':source,'actor_id':actor_id,
        'source_profile_id':source_profile_id if source=='profile_current' else None,'source_note':str(source_note)[:1000],
        'correction_kind':'profile_verified' if verified_profile_correction else 'group_correction',
        'source_reference':str(source_reference)[:2000],'asserted_source':'profile' if source=='profile_current' else asserted_source,
        'actor_name':str(actor_name)[:255],'changed_at':datetime.now(timezone.utc).isoformat(),'history':history[-20:]}
    data['proof_sha256'] = fingerprint(data)
    row.group_override_json = json.dumps(data,ensure_ascii=False)
    return True, before, effective_group(row)

def invalidate_curator_reports(event):
    """Hide stale derived links now; durable worker rebuilds current payloads."""
    try: data=json.loads(event.templates_json or '{}')
    except (ValueError,TypeError): data={}
    reports=data.get('curator_reports_v1')
    if isinstance(reports,dict):
        cleanup=data.get('curator_report_cleanup_v1') or {'schema':'owned-curator-report-cleanup-v1','items':[]}
        seen={(r.get('url'),r.get('fingerprint')) for r in cleanup['items']}
        from src.services.actual_attendance import actual_attendance
        current_groups={p['study_group_id'] for p in actual_attendance(event.participants)}
        state_fingerprint=fingerprint([{'id':p.id,'profile_id':p.profile_id,'full_name':effective_name(p),'group':effective_group(p)}for p in sorted(event.participants,key=lambda x:x.id)])
        for row in reports.get('reports',[]):
            if not isinstance(row,dict): continue
            if row.get('url') and row.get('fingerprint') and (row['url'],row['fingerprint']) not in seen:
                cleanup['items'].append({k:row.get(k) for k in ['url','filename','fingerprint','group_id','curator_id']})
                cleanup['items'][-1].update(event_id=event.id,status='awaiting_verified_replacement',
                    required_action='backup_source_SHA_ETag_then_owner_conditional_delete',effective_group_fingerprint=state_fingerprint)
            for old in cleanup['items']:
                if old.get('status')=='completed': continue
                old['effective_group_fingerprint']=state_fingerprint
                if old.get('group_id') not in current_groups:
                    old.update(status='awaiting_verified_replacement',replacement_url=None,removed_from_group=True,reason='В группе больше нет участников мероприятия; очистка после проверки новых подтверждений')
            row.update(status='stale',error='Группа участника уточнена; подтверждение обновляется')
        data['curator_report_cleanup_v1']=cleanup
        reports.update(status='pending',error='Группы участников уточнены; подтверждения обновляются')
        event.templates_json=json.dumps(data,ensure_ascii=False)
