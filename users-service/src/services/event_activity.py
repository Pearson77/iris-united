"""Read-only activity projection; event facts remain owned by events-service."""
import httpx
from fastapi import HTTPException
from src.config import get_settings
from src.services.event_group_context import group_context


async def activity_for_groups(session, group_ids, *, curator_id=None):
    groups=(await group_context(session,group_ids))['items']
    if not groups:return {'items':[]}
    settings=get_settings()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(5.0,connect=1.0))as client:
            response=await client.post(settings.events_service_internal_url.rstrip('/')+'/internal/group-activity',
                headers={'X-Internal-Token':settings.internal_service_token},json={'group_ids':[g['group_id']for g in groups]})
            response.raise_for_status();items=response.json()['items']
    except (httpx.HTTPError,ValueError,KeyError,TypeError)as exc:
        raise HTTPException(status_code=503,detail='Список мероприятий временно недоступен. Повторите позже.')from exc
    lookup={g['group_id']:g for g in groups}
    output=[]
    for row in items:
        if row.get('group_id')not in lookup:continue
        group=lookup[row['group_id']]
        names={c['profile_id']:c['full_name']for c in group.get('curators',[])}
        reports=[{**r,'curator_name':names.get(r['curator_id'],'Куратор')}for r in row.get('confirmations',[])
            if r.get('curator_id')in names and(curator_id is None or r['curator_id']==curator_id)]
        output.append({**row,'group_title':group['title'],'group_total':group['total'],
            'confirmations':reports,'confirmation_count':len(reports)})
    return {'items':output}


async def summary_for_group(session, group_id, event_id):
    settings=get_settings()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(5.0,connect=1.0))as client:
            response=await client.post(settings.events_service_internal_url.rstrip('/')+'/internal/group-event-summary',
                headers={'X-Internal-Token':settings.internal_service_token},json={'group_id':group_id,'event_id':event_id})
            if response.status_code==404:raise HTTPException(status_code=404,detail='Мероприятие не найдено')
            response.raise_for_status();value=response.json()
    except (httpx.HTTPError,ValueError)as exc:
        raise HTTPException(status_code=503,detail='Сведения о мероприятии временно недоступны.')from exc
    group=(await group_context(session,[group_id]))['items'][0]
    return {**value,'group_title':group['title'],'group_total':group['total']}
