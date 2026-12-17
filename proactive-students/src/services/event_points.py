"""Canonical per-event tariff editing for the trusted events review workflow."""
from hashlib import sha256
import json
from fastapi import HTTPException
from src.db.models import TrackedEvent,EventImportTariff,Semester,SEMESTER_ACTIVE,SETTING_EVENT_DEFAULT_POINTS,now_utc
from src.services.event_import_tariff import lock_event
from src.services.ledger import get_settings_values
from src.services.awards import apply_event

async def points_payload(session,event_id,tracked=None):
 if tracked is None:tracked=await session.get(TrackedEvent,event_id)
 binding=await session.get(EventImportTariff,event_id)
 if binding is not None and(tracked is None or tracked.points!=0):raise HTTPException(409,'Нулевой тариф исторического импорта требует проверки')
 default=(await get_settings_values(session))[SETTING_EVENT_DEFAULT_POINTS]
 semester=await session.get(Semester,tracked.semester_id)if tracked and tracked.semester_id else None
 locked=binding is not None or semester is not None and semester.status!=SEMESTER_ACTIVE
 reason='Тариф исторического импорта закреплён: 0 баллов'if binding else'Семестр закрыт'if locked else''
 raw={'fingerprint_schema':'event-tariff-v2','event_id':event_id,'points':tracked.points if tracked else None,'default_points':default,
      'import_source':binding.source_fingerprint if binding else None,'semester_id':tracked.semester_id if tracked else None,'semester_status':semester.status if semester else None}
 version=sha256(json.dumps(raw,sort_keys=True,separators=(',',':')).encode()).hexdigest()
 return {'event_id':event_id,'points':raw['points'],'effective_points':raw['points']if raw['points']is not None else default,'default_points':default,'locked':locked,'lock_reason':reason,'version':version}

async def set_points(session,event_id,*,points,expected_version,title,held_on):
 if points is not None and(type(points)is not int or not 0<=points<=1000):raise HTTPException(422,'Баллы должны быть целым числом от0до1000')
 tracked=await lock_event(session,event_id)
 before=await points_payload(session,event_id,tracked)
 if before['version']!=expected_version:raise HTTPException(409,'Тариф изменился. Обновите карточку мероприятия')
 if before['locked']:
  if points==before['points']:return before,False
  raise HTTPException(409,before['lock_reason'])
 if tracked is not None and tracked.points==points:return before,False
 if tracked is None:
  tracked=TrackedEvent(event_id=event_id,title=title[:500],held_on=held_on,points=points,participants=[],participants_count=0)
  session.add(tracked)
 else:tracked.points=points
 tracked.updated_at=now_utc();await session.flush()
 result=await apply_event(session,tracked)
 if result.status=='semester_closed':raise HTTPException(409,'Семестр мероприятия закрыт')
 return await points_payload(session,event_id,tracked),True
