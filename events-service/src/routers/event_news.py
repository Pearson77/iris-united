"""Event-local news submission and a narrowly scoped internal mail-worker API."""
from datetime import datetime,timezone
from pathlib import PurePosixPath
import hashlib,json,time,uuid
from fastapi import APIRouter,Depends,File,Form,HTTPException,Request,UploadFile
from pydantic import BaseModel,Field
from sqlalchemy import select,text as sql_text
from contextlib import asynccontextmanager
from src.db.models import Event,EventIntegrationJob
from src.dependencies import get_db_session,get_readonly_session,get_files_client,get_users_client,require_section_access,require_internal_token
from src.repositories.event_repository import EventRepository
from src.services.event_news import (ACTIVE,LIMIT,RECIPIENT,locked_job,executable_status,photo_type,public_state,save,state,valid_news_url,validate_text)

router=APIRouter(tags=['event-news'])
NEWS_FILTER=EventIntegrationJob.payload_json.contains('"kind": "event_news"')

@asynccontextmanager
async def cloud_lock(session,event_id):
    if session.bind.dialect.name != 'postgresql':
        yield
        return
    # Same namespace as event deletion/curator cleanup; survives upload commits.
    async with session.bind.connect()as connection:
        async with connection.begin():
            locked=await connection.scalar(sql_text('SELECT pg_try_advisory_xact_lock(7436,:id)'),{'id':event_id})
            if not locked:raise HTTPException(409,'Документы мероприятия обновляются. Повторите немного позже')
            yield

async def visible(session,event_id,context):
    e=await EventRepository(session).get(event_id)
    if e is None or not context.can_view_event(e.subdivision_id,e.responsible_profile_id,e.unit_ids):raise HTTPException(404,'Мероприятие не найдено')
    await EventRepository(session).load_relations(e)
    return e

async def latest(session,event_id):
    return await session.scalar(select(EventIntegrationJob).where(EventIntegrationJob.event_id==event_id,NEWS_FILTER).order_by(EventIntegrationJob.id.desc()).limit(1))

@router.get('/events/{event_id}/news-submission')
async def get_news(event_id:int,session=Depends(get_readonly_session),context=Depends(require_section_access)):
    await visible(session,event_id,context);job=await latest(session,event_id)
    if not job:return {'status':'empty','photos':[]}
    v=state(job);out=public_state(v)
    out['can_retry']=out['can_retry']and(v.get('actor_id')==context.actor_id or context.can_review)
    return out

@router.post('/events/{event_id}/news-submission',status_code=202)
async def submit_news(event_id:int,request:Request,title:str=Form(...),text:str=Form(...),confirmed:bool=Form(False),
                      request_id:str=Form(...),photos:list[UploadFile]=File(default=[]),session=Depends(get_db_session),
                      context=Depends(require_section_access),files=Depends(get_files_client),users=Depends(get_users_client)):
    async with cloud_lock(session,event_id):
        if not confirmed:raise HTTPException(422,'Подтвердите проверку грамматики, пунктуации и стиля')
        try:request_id=str(uuid.UUID(request_id));title,text=validate_text(title,text)
        except (ValueError,TypeError)as exc:raise HTTPException(422,str(exc))from exc
        roles={r.strip()for r in request.headers.get('x-user-roles','').split(',')if r.strip()}
        if not context.is_system_admin and roles and not roles-{'student','student_curator','applicant','alumni'}:raise HTTPException(403,'Подать новость может сотрудник')
        person=await users.get_authorization_context(context.actor_id)
        if not person.get('is_active'):raise HTTPException(403,'Учётная запись сотрудника неактивна')
        e=await visible(session,event_id,context)
        if not e.cloud_folder_path or not e.cloud_folder_url:raise HTTPException(409,'Сначала дождитесь создания папки мероприятия')
        if e.status=='cancelled':raise HTTPException(409,'Мероприятие отменено')
        if len(photos)>10:raise HTTPException(422,'Можно приложить не более 10 фотографий')
        buffers=[];total=0
        try:
            for index,photo in enumerate(photos,1):
                data=await photo.read(LIMIT-total+1);total+=len(data)
                if not data or total>LIMIT:raise ValueError('Фотографии должны занимать не более 50 МБ суммарно')
                kind=photo_type(data[:256],photo.filename or'')
                name=(photo.filename or'Фото').replace('\\','/').split('/')[-1]
                name=''.join(c for c in name if ord(c)>=32)[:180]or'Фото'
                buffers.append((f'{index:02d}_{name}',kind,data))
        except ValueError as exc:raise HTTPException(422,str(exc))from exc
        # Serialize only reservation; slow cloud uploads never hold the event lock.
        await session.scalar(select(Event).where(Event.id==event_id).with_for_update())
        prior=await latest(session,event_id)
        if prior:
            v=state(prior)
            if v.get('request_id')==request_id:return public_state(v)
            if v.get('status')in ACTIVE or v.get('status')=='uploading':raise HTTPException(409,'Новость уже обрабатывается или отправлена. Дождитесь результата')
            if v.get('status')=='error':v['status']='discarding';await save(session,prior,v)
        news_id=uuid.uuid4().hex
        folder=e.cloud_folder_path.rstrip('/')+'/Новость/'+news_id
        value={'id':news_id,'request_id':request_id,'event_id':event_id,'actor_id':context.actor_id,'title':title,'text':text,
            'department':', '.join(sorted({u.short_name or u.name for u in e.subdivisions if u.short_name or u.name}))or e.subdivision_short_name or'ИРИП',
            'status':'uploading','folder':folder,'photos':[],'assets':[],'expected_photos':len(buffers),'uploads_complete':False,'old_news_url':e.news_url or'',
            'message_id':f'<event-news-{news_id}@mirea.ru>','created_at':time.time(),'error':''}
        job=EventIntegrationJob(event_id=event_id,payload_json=json.dumps({'kind':'event_news','news':value},ensure_ascii=False))
        session.add(job);await session.flush();job_id=job.id;await session.commit()
        try:
            for name,kind,data in buffers:
                stored=await files.upload(folder=folder,filename=name,content=data,content_type=kind,owner_profile_id=context.actor_id)
                row={'id':int(stored['id']),'name':name,'content_type':kind,'size':len(data),'sha256':hashlib.sha256(data).hexdigest()}
                value['photos'].append(row);value['assets'].append(row['id'])
                current=await locked_job(session,job_id);await save(session,current,value);await session.commit()
            stored=await files.upload(folder=folder,filename='Исходная_новость.txt',content=(title+'\n\n'+text).encode(),content_type='text/plain',owner_profile_id=context.actor_id)
            value['assets'].append(int(stored['id']));value['status']='queued';value['uploads_complete']=True
        except Exception:
            value.update(status='error',error='Не удалось загрузить материалы. Текст сохранён; повторите проверку')
        job=await locked_job(session,job_id);await save(session,job,value)
        return public_state(value)

@router.post('/events/{event_id}/news-submission/retry')
async def retry_news(event_id:int,session=Depends(get_db_session),context=Depends(require_section_access)):
    await visible(session,event_id,context);job=await latest(session,event_id)
    if not job:raise HTTPException(404,'Новость не найдена')
    job=await locked_job(session,job.id);v=state(job)
    if v.get('actor_id')!=context.actor_id and not context.can_review:raise HTTPException(403,'Повторить проверку может автор или дирекция')
    if v.get('status')!='error' or not v.get('uploads_complete'):raise HTTPException(409,'Эту отправку нельзя повторить автоматически')
    v.update(status='queued',error='');await save(session,job,v);return public_state(v)

internal=APIRouter(prefix='/internal/event-news',dependencies=[Depends(require_internal_token)],tags=['internal-event-news'])

class Receipt(BaseModel):
    job_id:int=Field(gt=0)
    token:str=Field(min_length=32,max_length=32)
    status:str=Field(max_length=40)
    error:str=Field(default='',max_length=500)
    optimization:str=Field(default='',max_length=500)

@internal.post('/claim')
async def claim(session=Depends(get_db_session)):
    now=time.time()
    jobs=list(await session.scalars(select(EventIntegrationJob).where(NEWS_FILTER,EventIntegrationJob.done_at.is_(None),executable_status('ready','sending'))
        .order_by(EventIntegrationJob.id).limit(100).with_for_update(skip_locked=True)))
    for job in jobs:
        v=state(job)
        if v.get('status')=='sending'and v.get('lease_until',0)<now:
            v.update(status='unknown'if v.get('smtp_started')else'ready',error='Отправка прервалась; повтор SMTP остановлен'if v.get('smtp_started')else'')
            await save(session,job,v)
        if v.get('status')!='ready'or v.get('retry_after',0)>now:continue
        event=await session.get(Event,job.event_id)
        if not event or event.status=='cancelled':
            v.update(status='discarding');await save(session,job,v);continue
        published=valid_news_url(event.news_url or'')
        if published and published!=v.get('old_news_url'):
            v.update(status='cleanup',published_url=published);await save(session,job,v);continue
        token=uuid.uuid4().hex;v.update(status='sending',token=token,lease_until=now+600,smtp_started=False)
        await save(session,job,v)
        await session.commit()
        return {'job_id':job.id,'token':token,'recipient':RECIPIENT,'message_id':v['message_id'],
            'title':v['corrected_title'],'text':v['corrected_text'],'changes':v.get('changes',[]),
            'subject':f"Новость каф. {v['department']} {v['short_title']}"[:250],'photos':v['photos']}
    return None

@internal.post('/intent')
async def intent(body:Receipt,session=Depends(get_db_session)):
    job=await locked_job(session,body.job_id)
    if not job:raise HTTPException(404,'Задание не найдено')
    v=state(job)
    if v.get('token')!=body.token or v.get('status')!='sending' or v.get('smtp_started'):raise HTTPException(409,'Устаревшая попытка отправки')
    event=await session.get(Event,job.event_id)
    if not event or event.status=='cancelled':raise HTTPException(409,'Мероприятие отменено или удалено')
    v['smtp_started']=True;await save(session,job,v);await session.commit();return {'accepted':True}

@internal.post('/receipt')
async def receipt(body:Receipt,session=Depends(get_db_session)):
    job=await locked_job(session,body.job_id)
    if not job:raise HTTPException(404,'Задание не найдено')
    v=state(job)
    if v.get('token')!=body.token:raise HTTPException(409,'Устаревшая попытка отправки')
    if v.get('status')in{'sent','cleanup','published'}:return {'accepted':True}
    if v.get('status')not in{'sending','unknown'}:raise HTTPException(409,'Задание не ожидает отправку')
    if body.status=='smtp_accepted':v.update(status='sent',sent_at=datetime.now(timezone.utc).isoformat(),error='',photo_optimization=body.optimization)
    elif body.status=='unknown':v.update(status='unknown',error='Ответ SMTP потерян. Автоматическая повторная отправка запрещена')
    elif body.status=='retrying':v.update(status='ready',retry_after=time.time()+120,error=body.error)
    elif body.status=='failed':v.update(status='error',error=body.error or'Почтовый сервер отклонил письмо')
    else:raise HTTPException(422,'Некорректный статус SMTP')
    await save(session,job,v);return {'accepted':True}

@internal.get('/awaiting')
async def awaiting(after_id:int=0,session=Depends(get_readonly_session)):
    jobs=list(await session.scalars(select(EventIntegrationJob).where(NEWS_FILTER,EventIntegrationJob.id>max(0,after_id),EventIntegrationJob.done_at.is_(None),executable_status('sent','unknown','sending')).order_by(EventIntegrationJob.id).limit(100)))
    return {'items':[{'job_id':j.id,'message_id':v['message_id'],'token':v.get('token'),'status':v['status']}for j in jobs
        if(v:=state(j)).get('status')in{'sent','unknown','sending'}and v.get('message_id')], 'next_after':jobs[-1].id if len(jobs)==100 else None}

class Publication(BaseModel):
    job_id:int=Field(gt=0)
    message_id:str=Field(max_length=100)
    url:str=Field(max_length=1024)

@internal.post('/publication')
async def publication(body:Publication,session=Depends(get_db_session)):
    url=valid_news_url(body.url)
    if not url:raise HTTPException(422,'Нужна ссылка на новость mirea.ru')
    job=await locked_job(session,body.job_id)
    if not job:raise HTTPException(404,'Задание не найдено')
    v=state(job)
    if v.get('message_id')!=body.message_id or v.get('status')not in{'sent','unknown','cleanup','published'}:raise HTTPException(409,'Ответ относится к другой отправке')
    e=await session.scalar(select(Event).where(Event.id==job.event_id).with_for_update())
    if not e:raise HTTPException(404,'Мероприятие не найдено')
    if e.news_url and e.news_url not in{v.get('old_news_url'),url}:raise HTTPException(409,'В карточке уже указана другая новость; требуется проверка дирекции')
    if e.news_url!=url:
        e.news_url=url
        from src.services.event_service import recompute_status
        from src.services.integration_jobs import queue_integration
        from src.services.curator_reports import queue_curator_reports
        recompute_status(e);queue_integration(session,e,kind='news',actor='Ответ на письмо о новости')
        if e.review_status=='accepted':queue_curator_reports(session,e)
    if v.get('status')!='published':v.update(status='cleanup',published_url=url,error='');await save(session,job,v)
    return {'saved':True,'url':url}
