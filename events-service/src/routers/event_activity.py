"""Trusted group activity read model, derived from the one participant store."""
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy import select,func,or_
from src.dependencies import get_readonly_session,require_internal_token
from src.db.models import Event,EventParticipant,RESOLVED_MATCH_STATUSES,LEVEL_TITLES,STATUS_CANCELLED
from src.services.actual_attendance import actual_attendance
from src.services.event_reporting import reporting_enabled, ReportingEnabled
import json
from types import SimpleNamespace
from urllib.parse import urlsplit,parse_qsl
import re

router=APIRouter(prefix='/internal',tags=['internal-activity'],dependencies=[Depends(require_internal_token)])

class GroupActivityQuery(BaseModel):
    group_ids:list[int]=Field(default_factory=list,max_length=500)

class GroupEventQuery(BaseModel):
    group_id:int=Field(gt=0)
    event_id:int=Field(gt=0)

def group_confirmations(value,group_id):
    """Only the derived confirmations for this authorized group's own roster."""
    if not reporting_enabled(SimpleNamespace(templates_json=value)):
        return []
    try:state=json.loads(value or '{}').get('curator_reports_v1')or{}
    except (ValueError,AttributeError,TypeError):return []
    reports=state.get('reports',[])if isinstance(state,dict)else[]
    if not isinstance(reports,list):return []
    result=[]
    for row in reports:
        if not isinstance(row,dict)or type(row.get('group_id'))is not int or row.get('group_id')!=group_id or row.get('status')!='done':continue
        try:
            if not isinstance(row.get('url'),str)or not isinstance(row.get('filename'),str):continue
            url=urlsplit(row['url']);filename=row['filename']
            curator=row.get('curator_id')
            if (url.scheme!='https'or url.netloc!='cloud.mirea.ru'or url.username or url.password
                or url.fragment or type(curator)is not int or curator<=0
                or not re.fullmatch(r'/(?:index\.php/)?s/[A-Za-z0-9]{5,128}/download',url.path)
                or not filename.endswith('.pdf')or '/'in filename or '\\'in filename
                or any(ord(c)<32 for c in filename)):continue
            query=parse_qsl(url.query,strict_parsing=True)
            if len(query)!=2 or {k for k,v in query}!={'path','files'}:continue
            values=dict(query);folder=values['path']
            if (values['files']!=filename or not re.fullmatch(r'/6\.2\.6\s[^/\\]+',folder)
                or any(ord(c)<32 for c in folder)):continue
        except (ValueError,TypeError):continue
        result.append({'curator_id':curator,'url':row['url'],'filename':str(row.get('filename')or'')})
    return result

@router.post('/group-event-summary')
async def group_event_summary(body:GroupEventQuery,session=Depends(get_readonly_session)):
    rows=(await session.execute(select(EventParticipant.event_id,EventParticipant.profile_id,EventParticipant.full_name,
        EventParticipant.study_group_id,EventParticipant.study_group_title,EventParticipant.match_status,EventParticipant.source,EventParticipant.id,EventParticipant.group_override_json)
        .where(EventParticipant.event_id==body.event_id,or_(EventParticipant.study_group_id==body.group_id,EventParticipant.group_override_json.is_not(None)),
            or_(EventParticipant.full_name!='',EventParticipant.group_override_json.is_not(None)))
        .order_by(EventParticipant.full_name,EventParticipant.profile_id))).mappings().all()
    participants=[p for p in actual_attendance(rows) if p["study_group_id"]==body.group_id]
    if not participants:raise HTTPException(status_code=404,detail='Мероприятие не найдено')
    event=await session.get(Event,body.event_id)
    if event is None or event.status==STATUS_CANCELLED or event.held_on is None or not reporting_enabled(event):
        raise HTTPException(status_code=404,detail='Мероприятие не найдено')
    return {'event_id':event.id,'title':event.title,'date':event.held_on.isoformat(),'event_type':'Мероприятие',
        'level':event.level,'level_title':LEVEL_TITLES.get(event.level,event.level),'venue':event.venue,
        'news_url':event.news_url,'responsible_name':event.responsible_name,'group_id':body.group_id,
        'participant_count':len(participants),'confirmations':group_confirmations(event.templates_json,body.group_id),
        'participants':[{'profile_id':p['profile_id'],'full_name':p['full_name']}for p in participants]}

@router.post('/group-activity')
async def group_activity(body:GroupActivityQuery,session=Depends(get_readonly_session)):
    ids=sorted({x for x in body.group_ids if x>0})
    if not ids:return {'items':[]}
    rows=(await session.execute(select(Event.id.label('event_id'),Event.title,Event.held_on,Event.level,
        EventParticipant.profile_id,EventParticipant.full_name,EventParticipant.study_group_id,
        EventParticipant.study_group_title,EventParticipant.match_status,EventParticipant.source,EventParticipant.id,EventParticipant.group_override_json)
        .join(EventParticipant,EventParticipant.event_id==Event.id)
        .where(or_(EventParticipant.study_group_id.in_(ids),EventParticipant.group_override_json.is_not(None)),Event.status!=STATUS_CANCELLED,Event.held_on.is_not(None),ReportingEnabled(Event.templates_json))
        .order_by(Event.held_on.desc(),Event.title,Event.id,EventParticipant.study_group_id))).mappings().all()
    from collections import Counter
    from src.services.participant_group_override import effective_group
    rows=[dict(r,study_group_id=effective_group(r)['id'],study_group_title=effective_group(r)['title'])for r in rows if effective_group(r)['id'] in ids]
    counts=Counter((r['event_id'],r['study_group_id'])for r in actual_attendance(rows))
    items={}
    for r in rows:
        key=(r['event_id'],r['study_group_id'])
        if key in items or not counts[key]:continue
        items[key]={'event_id':r['event_id'],'title':r['title'],'date':r['held_on'].isoformat(),'event_type':'Мероприятие',
            'level':r['level'],'level_title':LEVEL_TITLES.get(r['level'],r['level']),'group_id':r['study_group_id'],
            'participant_count':counts[key]}
    metadata=dict((await session.execute(select(Event.id,Event.templates_json).where(Event.id.in_({k[0]for k in items})))).all())if items else{}
    for (event_id,group_id),item in items.items():item['confirmations']=group_confirmations(metadata.get(event_id),group_id)
    return {'items':list(items.values())}
