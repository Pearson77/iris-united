"""Preview/explicit confirmation of Excel as a draft Word roster, never attendance."""
from datetime import date,datetime,timezone
from zoneinfo import ZoneInfo
import re
from hashlib import sha256
import json,secrets
from fastapi import HTTPException
from src.services.student_selection import event_metadata,selection_payload,store_selection
from src.services.participant_import import parse_participants,ParticipantParseError
from src.services.users_client import UsersServiceError

KEY='student_selection_excel_preview_v1'
SOURCE='excel-draft-v1'

def norm(value):return ' '.join(str(value or '').casefold().replace('ё','е').split())
def digest(value):return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def today():return datetime.now(ZoneInfo('Europe/Moscow')).date()
def academic_start():
    day=today();return date(day.year-(day.month<9),9,1)
def source_group_present(title):return norm(title)not in {'','-','—','нет данных','н/д','неизвестно'}and not any(c in str(title)for c in '*_?')
def temporal_policy(event,title):
    current=academic_start();match=re.match(r'\s*(\d{4})',str(event.academic_year or''));year=int(match[1])if match else None
    held=event.held_on or getattr(event,'planned_from',None)
    historical=bool((year is not None and year<current.year)or(isinstance(held,date)and held<current))
    reference=held if isinstance(held,date)else date(year or current.year,9,1)
    event_cohort=reference.year-(reference.month<9)
    cohort=re.search(r'-(\d{4}|\d{2})\s*$',str(title or''));cohort_year=int(cohort[1])if cohort else None
    if cohort_year is not None and cohort_year<100:cohort_year+=2000
    future=cohort_year is not None and cohort_year>event_cohort
    present=source_group_present(title)
    warning=(f'Группа относится к набору {cohort_year} года после даты мероприятия; проверьте исходную группу.'if future else
        'Историческая группа из Excel сохраняется; текущее обучение не заменяет её.'if historical and present else
        'Историческая группа не указана. Текущую группу профиля можно выбрать только явно; она не подтверждена на дату мероприятия.'if historical else'')
    return {'historical':historical,'historical_group_priority':historical and present,'source_cohort_future':future,'temporal_warning':warning}

def snapshot(event):
    current=selection_payload(event)
    return digest({'id':event.id,'units':sorted(event.unit_ids),'selection_version':current['version'],
      'review_status':event.review_status,'academic_year':event.academic_year,'held_on':str(event.held_on),'planned_from':str(getattr(event,'planned_from',None)),'policy_academic_start':academic_start().isoformat(),'documents':[(d.id,d.kind,str(d.confirmed_at))for d in event.documents]})

def public(value):return {k:value[k]for k in ['token','version','source','rows','matching_available']}

async def group_catalog(users):
    if users is None:return {},False
    try:catalog=await users.event_student_directory('catalog')
    except UsersServiceError:return {},False
    by_title={}
    for group in catalog.get('groups',[]):
        if type(group.get('id'))is int and group['id']>0 and norm(group.get('title')):
            by_title.setdefault(norm(group['title']),set()).add(group['id'])
    return {title:next(iter(ids))for title,ids in by_title.items()if len(ids)==1},True


async def create_preview(event,content,filename,users,actor_id):
    parsed=parse_participants(content,filename)
    if len(parsed)>2000:raise HTTPException(422,'В одном файле допускается до 2000 участников')
    if any(len(p.full_name)>512 or len(p.group_title)>255 for p in parsed):raise HTTPException(422,'Слишком длинные ФИО или группа')
    items=[{'row_number':p.row_number,'full_name':p.full_name,'group_title':p.group_title}for p in parsed]
    exact={};suggestions={};available=False;profiles={}
    if users is not None:
        try:
            strict=await users.match_historical_identities([{**r,'group_title':''}for r in items])
            exact={r['row_number']:r for r in strict if r.get('match_status')=='matched'and type(r.get('profile_id'))is int}
            uncertain=[r for r in items if r['row_number']not in exact]
            loose=await users.match_participants(uncertain)if uncertain else[]
            suggestions={r['row_number']:r for r in loose}
            ids={r['profile_id']for r in exact.values()}
            for match in loose:
                if type(match.get('profile_id'))is int:ids.add(match['profile_id'])
                ids.update(r['profile_id']for r in (match.get('candidates')or[])[:5]if type(r.get('profile_id'))is int)
            for start in range(0,len(ids),500):
                for profile in await users.scope_profiles(sorted(ids)[start:start+500]):
                    if profile.get('kind')=='student':profiles[profile['profile_id']]={k:profile.get(k)for k in ['profile_id','full_name','study_group_id','study_group_title']}
            available=True
        except UsersServiceError:
            exact={};suggestions={};profiles={}
    groups,groups_available=await group_catalog(users)
    rows=[]
    for item in items:
        number=item['row_number'];match=exact.get(number)or{};pro=profiles.get(match.get('profile_id'))
        policy=temporal_policy(event,item['group_title'])
        identity_certain=bool(pro and norm(pro['full_name'])==norm(item['full_name'])and len(item['full_name'].split())>=2 and all(len(p)>1 for p in item['full_name'].split()))
        primary_known=bool(pro and type(pro.get('study_group_id'))is int and pro['study_group_id']>0 and source_group_present(pro.get('study_group_title'))and not temporal_policy(event,pro.get('study_group_title'))['source_cohort_future'])
        certain=identity_certain and not policy['source_cohort_future']and(policy['historical_group_priority']or(not policy['historical']and primary_known))
        suggestion=(dict(pro,study_group_id=groups.get(norm(item['group_title'])),study_group_title=item['group_title'])if policy['historical_group_priority']else pro)if certain else None
        candidates=[]
        loose=suggestions.get(number)or{}
        candidate_ids=([loose['profile_id']]if type(loose.get('profile_id'))is int else[])+[r.get('profile_id')for r in (loose.get('candidates')or[])[:5]]
        if pro:candidate_ids.insert(0,pro['profile_id'])
        for pid in dict.fromkeys(candidate_ids):
            if pid in profiles:candidates.append(profiles[pid])
        # Exact full identity is required; a surname or fuzzy candidate never auto-binds.
        rows.append({'row_number':number,'original_full_name':item['full_name'],'original_group_title':item['group_title'],'original_group_id':None if policy['source_cohort_future']else groups.get(norm(item['group_title'])),**policy,
          'suggestion':suggestion,'candidates':candidates,'status':'exact'if certain else('needs_review'if candidates else('not_found'if available else'unavailable'))})
    value={'token':secrets.token_hex(24),'version':selection_payload(event)['version'],'snapshot':snapshot(event),
      'actor_id':actor_id,'created_at':datetime.now(timezone.utc).isoformat(),
      'group_catalog_available':groups_available,
      'source':{'filename':str(filename or '')[:255],'sha256':sha256(content).hexdigest(),'rows':len(rows)},'rows':rows,'matching_available':available}
    metadata=event_metadata(event);metadata[KEY]=value;event.templates_json=json.dumps(metadata,ensure_ascii=False)
    return public(value)

async def confirm_preview(event,body,users,actor_id):
    metadata=event_metadata(event);preview=metadata.get(KEY)
    if not isinstance(preview,dict)or preview.get('token')!=body.token or preview.get('actor_id')!=actor_id:
        raise HTTPException(409,'Предпросмотр устарел; загрузите Excel ещё раз')
    if body.expected_version!=preview['version']or snapshot(event)!=preview['snapshot']:
        raise HTTPException(409,'Список или документы изменены; повторите проверку Excel')
    original={r['row_number']:r for r in preview['rows']}
    if len(body.rows)!=len(original)or len({r.row_number for r in body.rows})!=len(original)or set(r.row_number for r in body.rows)!=set(original):
        raise HTTPException(422,'Подтвердите решение для каждой строки Excel')
    host=body.memo_subdivision_id
    if host is None and len(event.unit_ids)==1:host=next(iter(event.unit_ids))
    if host not in event.unit_ids:raise HTTPException(422,'Выберите кафедру автора СЗ')
    choices={};wanted=set()
    for decision in body.rows:
        source=original[decision.row_number]
        if decision.action=='base':
            pid=decision.profile_id or (source.get('suggestion')or{}).get('profile_id')
            allowed={p['profile_id']for p in source['candidates']}
            if pid not in allowed:raise HTTPException(422,'Выбранный профиль отсутствует среди проверенных кандидатов')
            choices[decision.row_number]=pid;wanted.add(pid)
    profiles={}
    if wanted:
        if users is None:raise HTTPException(503,'Справочник студентов недоступен; выбор сохранён без изменения')
        try:
            for start in range(0,len(wanted),500):
                for pro in await users.scope_profiles(sorted(wanted)[start:start+500]):
                    if pro.get('kind')=='student':profiles[pro['profile_id']]=pro
        except UsersServiceError as exc:raise HTTPException(503,'Справочник студентов недоступен; выбор не изменён')from exc
    groups,groups_available=await group_catalog(users)
    rows=[]
    for decision in body.rows:
        raw=original[decision.row_number];pid=choices.get(decision.row_number);pro=profiles.get(pid)if pid else None
        if pid and pro is None:raise HTTPException(422,'Профиль больше не доступен; повторите проверку')
        if pro:
            shown=next(candidate for candidate in raw['candidates']if candidate['profile_id']==pid)
            if any(pro.get(k)!=shown.get(k)for k in ['full_name','study_group_id','study_group_title']):
                raise HTTPException(409,'Данные выбранного профиля изменились; повторите проверку Excel')
        if pro:
            name,group,gid=pro.get('full_name')or'',pro.get('study_group_title')or'',pro.get('study_group_id')
        elif decision.action=='manual':
            name,group=decision.full_name or'',decision.group_title or''
            gid=groups.get(norm(group)) if groups_available else None
        else:
            name,group=raw['original_full_name'],raw['original_group_title']
            expected_group=raw.get('original_group_id')
            if expected_group is not None and not groups_available:
                raise HTTPException(503,'Справочник групп недоступен; подтверждение не изменено')
            gid=None if raw.get('source_cohort_future')else(groups.get(norm(group))if groups_available else None)
            if gid!=expected_group:
                raise HTTPException(409,'Учебная группа в справочнике изменилась; повторите проверку Excel')
        group_evidence='manual'if decision.action=='manual'else'excel'
        if pro:
            if raw.get('historical_group_priority'):
                name,group=pro.get('full_name')or'',raw['original_group_title']
                gid=None if raw.get('source_cohort_future')else(groups.get(norm(group))if groups_available else None)
                if not raw.get('source_cohort_future')and gid!=raw.get('original_group_id'):
                    raise HTTPException(409,'Историческая группа в справочнике изменилась; повторите проверку Excel')
                group_evidence='historical_excel'
            elif raw.get('historical'):
                group_evidence='current_profile_fallback'
            else:group_evidence='current_profile_correction'
        name=' '.join(name.split());group=' '.join(group.split())
        if not name or len(name)>512 or len(group)>255 or any(ord(c)<32 for c in name+group):raise HTTPException(422,'Укажите ФИО и корректную группу')
        rows.append({'profile_id':pid,'full_name':name,'study_group_id':gid,'study_group_title':group,'memo_subdivision_id':host,
          'match_status':'manual'if pid else'not_found','source_kind':SOURCE,
          'source_excel':{'sha256':preview['source']['sha256'],'filename':preview['source']['filename'],'row_number':decision.row_number,
           'original_full_name':raw['original_full_name'],'original_group_title':raw['original_group_title'],'decision':decision.action,'group_evidence':group_evidence,'temporal_warning':raw.get('temporal_warning',''),'actor_id':actor_id,'memo_subdivision_id':host}})
    # Profile identity is proven/explicitly chosen; one student per host Word.
    # Literal unknown rows remain separate, even when names/groups coincide.
    canonical=[];known={}
    for row in rows:
        occurrences=[row['source_excel']]
        if row.get('profile_id')is not None:
            key=(row['memo_subdivision_id'],row['profile_id'])
            prior=known.get(key)
            if prior is not None:
                prior['source_excel_occurrences'].extend(occurrences)
                continue
            known[key]=row
        row['source_excel_occurrences']=occurrences
        canonical.append(row)
    rows=canonical
    current=selection_payload(event)
    keep=[r for r in current['rows']if r.get('memo_subdivision_id')!=host]
    if len(keep)+len(rows)>2000:raise HTTPException(422,'В проекте допускается до 2000 строк')
    version=store_selection(event,[*keep,*rows],current)
    metadata=event_metadata(event);metadata.pop(KEY,None);metadata['student_selection_excel_last_source_v1']={**preview['source'],'actor_id':actor_id,'selection_version':version}
    event.templates_json=json.dumps(metadata,ensure_ascii=False)
    return version


async def match_event_time_rows(event,users,rows):
    """Historical signed groups outrank current enrollment; no directory writes.

    None keeps the ordinary current-year matcher unchanged. Explicit human
    identity choices stay bound; only the group projection uses the source text.
    """
    if not temporal_policy(event,'')['historical']:return None
    groups,groups_available=await group_catalog(users)
    unknown=[row for row in rows if row.profile_id is None]
    found={};profiles={};available=users is not None
    if unknown and users is not None:
        try:
            strict=await users.match_historical_identities([{'row_number':r.row_number,'full_name':r.full_name,'group_title':''}for r in unknown])
            found={r['row_number']:r for r in strict if r.get('match_status')=='matched'and type(r.get('profile_id'))is int}
            ids=sorted({r['profile_id']for r in found.values()})
            for start in range(0,len(ids),500):
                for pro in await users.scope_profiles(ids[start:start+500]):
                    if pro.get('kind')=='student':profiles[pro['profile_id']]={k:pro.get(k)for k in ['profile_id','full_name']}
        except UsersServiceError:found={};profiles={};available=False
    matches=[]
    from src.services.official_report_completeness import full_name as complete_name
    for row in rows:
        policy=temporal_policy(event,row.group_title)
        gid=groups.get(norm(row.group_title))if groups_available and source_group_present(row.group_title)and not policy['source_cohort_future']else None
        if row.profile_id is not None:
            row.study_group_id=gid
            continue
        candidate=profiles.get((found.get(row.row_number)or{}).get('profile_id'))
        certain=bool(candidate and complete_name(row.full_name)and norm(candidate['full_name'])==norm(row.full_name))
        matches.append({'row_number':row.row_number,'profile_id':candidate['profile_id']if certain else None,
            'full_name':candidate['full_name']if certain else row.full_name,'study_group_id':gid,
            'study_group_title':row.group_title,'match_status':'matched'if certain else'not_found','candidates':[],
            'temporal_warning':policy['temporal_warning']})
    return matches,available
