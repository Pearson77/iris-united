"""Director-controlled derived reporting flag; signed evidence is never modified."""
import json
from sqlalchemy import text,Boolean
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.ext.compiler import compiles
from fastapi import HTTPException
KEY='reporting_settings_v1'
LOCK_NAMESPACE=7436

def settings(event):
 try:value=json.loads((getattr(event,'templates_json','')or'').strip()or'{}')
 except (ValueError,TypeError,AttributeError):return{}
 row=value.get(KEY)if isinstance(value,dict)else None
 return row if isinstance(row,dict)else{}

def metadata_is_object(event):
 try:value=json.loads((getattr(event,'templates_json','')or'').strip()or'{}')
 except (ValueError,TypeError,AttributeError):return False
 return isinstance(value,dict)

def reporting_enabled(event):return settings(event).get('curator_reporting_enabled')is not False

def settings_version(event):
 version=settings(event).get('version',0)
 return version if type(version)is int and version>=0 else 0

class ReportingEnabled(FunctionElement):
 type=Boolean();inherit_cache=True
@compiles(ReportingEnabled)
@compiles(ReportingEnabled,'postgresql')
def compile_postgres(element,compiler,**kw):
 column=compiler.process(list(element.clauses)[0],**kw)
 return "NOT (CAST(CASE WHEN pg_input_is_valid(NULLIF(BTRIM("+column+"), ''), 'jsonb') THEN NULLIF(BTRIM("+column+"), '') ELSE '{}' END AS JSONB) @> '{\"reporting_settings_v1\":{\"curator_reporting_enabled\":false}}'::jsonb)"
@compiles(ReportingEnabled,'sqlite')
def compile_sqlite(element,compiler,**kw):
 column=compiler.process(list(element.clauses)[0],**kw)
 return "CASE WHEN json_valid("+column+") = 1 THEN COALESCE(json_type("+column+", '$.reporting_settings_v1.curator_reporting_enabled'), '') != 'false' ELSE 1 END"

async def reporting_lock(session,event_id):
 # Held through commit, including a worker's upload AND ownership-state merge.
 # Flag updates and owned cleanup must acquire this same event-specific lock.
 if session.bind.dialect.name!='postgresql':return True
 return bool(await session.scalar(text('SELECT pg_try_advisory_xact_lock(:namespace,:event_id)'),{'namespace':LOCK_NAMESPACE,'event_id':event_id}))

def change_reporting(event,enabled,expected_version,actor_id):
 if type(enabled)is not bool or type(expected_version)is not int or expected_version<0:raise HTTPException(422,'Некорректная настройка отчётов')
 if settings_version(event)!=expected_version:raise HTTPException(409,'Настройка изменилась. Обновите карточку мероприятия')
 try:value=json.loads((getattr(event,'templates_json','')or'').strip()or'{}')
 except (ValueError,TypeError,AttributeError):raise HTTPException(409,'Метаданные мероприятия требуют проверки')
 if not isinstance(value,dict):raise HTTPException(409,'Метаданные мероприятия требуют проверки')
 if reporting_enabled(event)==enabled:return False
 previous=dict(settings(event));previous.update(curator_reporting_enabled=enabled,version=expected_version+1,changed_by=actor_id)
 value[KEY]=previous
 state=value.get('curator_reports_v1')
 if isinstance(state,dict):
  state=dict(state)
  state['status']='pending'if enabled else'disabled';state['error']=''if enabled else'Мероприятие исключено из отчётов кураторов'
  if enabled:
   if not isinstance(state.get('reports',[]),list):raise HTTPException(409,'Реестр подтверждений требует проверки')
   # Preserve all ownership/history URLs, but never trust a deleted old 'done'.
   state['reports']=[dict(row,status='pending')if isinstance(row,dict)and row.get('status')=='done'else row for row in state.get('reports',[])]
  value['curator_reports_v1']=state
 event.templates_json=json.dumps(value,ensure_ascii=False)
 return True
