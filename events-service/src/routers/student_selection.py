"""Minimal authorized directory and draft memo rosters, separate from attendance."""
from __future__ import annotations
from fastapi import APIRouter, Depends, HTTPException, File, UploadFile
from pydantic import BaseModel, Field, StrictInt
from typing import Literal
from sqlalchemy.ext.asyncio import AsyncSession
from src.authorization import EventsContext
from src.config import Settings,get_settings
from src.dependencies import get_db_session, get_users_client, get_files_client, require_section_access
from src.repositories.event_repository import EventRepository
from src.services.users_client import UsersServiceError
from src.services.integration_jobs import queue_integration
from src.services.student_selection import selection_payload, catalog_defaults, validate_saved_rows, store_selection, signed_hosts

router = APIRouter(prefix="/events/{event_id}/student-selection", tags=["student-selection"])


class EducationRow(BaseModel):
    profile_id: int = Field(gt=0)
    study_group_id: int = Field(gt=0)


class SelectedStudent(EducationRow):
    memo_subdivision_id: int | None = Field(default=None, gt=0)


class CandidatesQuery(BaseModel):
    department_ids: list[int] = Field(default_factory=list, max_length=50)
    education_levels: list[str] = Field(default_factory=list, max_length=10)
    courses: list[str] = Field(default_factory=list, max_length=30)
    direction_ids: list[int] = Field(default_factory=list, max_length=100)
    program_ids: list[int] = Field(default_factory=list, max_length=100)
    group_ids: list[int] = Field(default_factory=list, max_length=300)
    selected_rows: list[EducationRow] = Field(default_factory=list, max_length=2000)
    search: str = Field(default="", max_length=120)
    sort: Literal["full_name", "group", "selected"] = "full_name"
    order: Literal["asc", "desc"] = "asc"
    page: int = Field(default=1, ge=1, le=10000)
    page_size: int = Field(default=50, ge=1, le=200)


class SelectionSave(BaseModel):
    expected_version: int = Field(ge=0)
    rows: list[SelectedStudent] = Field(max_length=2000)


class CandidatesBulk(CandidatesQuery):
    selected_only: bool = False


async def _load(session, event_id, context, *, manage=False, lock=False):
    repository = EventRepository(session)
    event = await repository.get(event_id, for_update=lock)
    if event is None or not context.can_view_event(event.subdivision_id, event.responsible_profile_id, event.unit_ids):
        raise HTTPException(status_code=404, detail="Мероприятие не найдено")
    if manage and not context.can_manage_event(event.subdivision_id, event.responsible_profile_id, event.unit_ids):
        raise HTTPException(status_code=403, detail="Недостаточно прав для изменения этого мероприятия")
    await repository.load_relations(event)
    return event


async def _directory(users_client, action, **filters):
    if users_client is None:
        raise HTTPException(status_code=503, detail="Справочник студентов временно недоступен")
    try:
        return await users_client.event_student_directory(action, **filters)
    except UsersServiceError as exc:
        raise HTTPException(status_code=503, detail="Справочник студентов временно недоступен; сохранённый выбор не изменён") from exc


@router.get("/catalog")
async def catalog(event_id: int, session: AsyncSession = Depends(get_db_session),
                  users_client=Depends(get_users_client), context: EventsContext = Depends(require_section_access)):
    await _load(session, event_id, context, manage=True)
    value = await _directory(users_client, "catalog")
    return {**value, "defaults": catalog_defaults(value, context)}


@router.post("/candidates/query")
async def candidates(event_id: int, body: CandidatesQuery, session: AsyncSession = Depends(get_db_session),
                     users_client=Depends(get_users_client), context: EventsContext = Depends(require_section_access)):
    await _load(session, event_id, context, manage=True)
    if any(value <= 0 for value in [*body.department_ids, *body.direction_ids, *body.program_ids, *body.group_ids]):
        raise HTTPException(status_code=422, detail="Некорректные фильтры")
    for value in body.courses:
        parts = value.rsplit(":", 1)
        if len(parts) != 2 or not parts[0] or not parts[1].isdigit() or not 1 <= int(parts[1]) <= 10:
            raise HTTPException(status_code=422, detail="Курс должен иметь вид bachelor:1")
    return await _directory(users_client, "candidates", **body.model_dump())


@router.post("/candidates/bulk")
async def bulk_candidates(event_id: int, body: CandidatesBulk, session: AsyncSession = Depends(get_db_session),
                          users_client=Depends(get_users_client), context: EventsContext = Depends(require_section_access)):
    await _load(session, event_id, context, manage=True)
    if any(value <= 0 for value in [*body.department_ids, *body.direction_ids, *body.program_ids, *body.group_ids]):
        raise HTTPException(status_code=422, detail="Некорректные фильтры")
    for value in body.courses:
        parts = value.rsplit(":", 1)
        if len(parts) != 2 or not parts[0] or not parts[1].isdigit() or not 1 <= int(parts[1]) <= 10:
            raise HTTPException(status_code=422, detail="Курс должен иметь вид bachelor:1")
    return await _directory(users_client, "bulk", **body.model_dump())


@router.get("")
async def get_selection(event_id: int, session: AsyncSession = Depends(get_db_session),
                        context: EventsContext = Depends(require_section_access)):
    event = await _load(session, event_id, context)
    return selection_payload(event)


@router.put("")
async def save_selection(event_id: int, body: SelectionSave, session: AsyncSession = Depends(get_db_session),
                         users_client=Depends(get_users_client), context: EventsContext = Depends(require_section_access)):
    event = await _load(session, event_id, context, manage=True, lock=True)
    if any(document.kind == 'memo' for document in event.documents):
        raise HTTPException(status_code=409, detail="СЗ уже загружена. Участники уточняются по подписанному скану.")
    current = selection_payload(event)
    if body.expected_version != current["version"]:
        raise HTTPException(status_code=409, detail="Список изменён в другой вкладке; обновите его перед сохранением")
    locked = signed_hosts(event)
    lookup_rows = [row for row in body.rows if (row.memo_subdivision_id or (next(iter(event.unit_ids)) if len(event.unit_ids) == 1 else None)) not in locked]
    response = await _directory(users_client, "resolve", rows=[{"profile_id": row.profile_id, "study_group_id": row.study_group_id} for row in lookup_rows])
    if response.get("invalid"):
        raise HTTPException(status_code=422, detail="Выбранное обучение студента не подтверждено; обновите список")
    rows = validate_saved_rows(event, current, body.rows, response.get("items") or [])
    from src.services.excel_selection import SOURCE as EXCEL_SOURCE
    preserved=[row for row in current['rows']if row.get('source_kind')==EXCEL_SOURCE and (not row.get('profile_id')or not row.get('study_group_id')) and not any(new.get('profile_id')and new.get('profile_id')==row.get('profile_id')and new.get('memo_subdivision_id')==row.get('memo_subdivision_id')for new in rows)]
    for row in rows:
        prior=next((old for old in current['rows']if old.get('source_kind')==EXCEL_SOURCE and old.get('profile_id')==row.get('profile_id') and old.get('memo_subdivision_id')==row.get('memo_subdivision_id')),None)
        if prior:
            row.update(source_kind=EXCEL_SOURCE,source_excel=prior['source_excel'])
            if prior.get('source_excel_occurrences'):row['source_excel_occurrences']=prior['source_excel_occurrences']
    rows=[*rows,*preserved]
    if len(rows)>2000:raise HTTPException(422,'В проекте допускается до 2000 строк')
    if rows == current["rows"]:
        return current
    version = store_selection(event, rows, current)
    queue_integration(session, event, kind="sync", update_selection=True, selection_version=version)
    await session.flush()
    return selection_payload(event)


class ExcelDecision(BaseModel):
    row_number:StrictInt=Field(gt=0)
    action:Literal['base','manual','original']
    profile_id:StrictInt|None=Field(default=None,gt=0)
    full_name:str|None=Field(default=None,max_length=512)
    group_title:str|None=Field(default=None,max_length=255)

class ExcelConfirmation(BaseModel):
    token:str=Field(min_length=48,max_length=48)
    expected_version:StrictInt=Field(ge=0)
    memo_subdivision_id:StrictInt|None=Field(default=None,gt=0)
    rows:list[ExcelDecision]=Field(min_length=1,max_length=2000)

@router.post('/excel-preview')
async def preview_excel(event_id:int,file:UploadFile=File(...),session:AsyncSession=Depends(get_db_session),
        users_client=Depends(get_users_client),settings:Settings=Depends(get_settings),context:EventsContext=Depends(require_section_access)):
    from src.routers.participants import _assert_import_replaceable
    from src.services.excel_selection import create_preview
    from src.services.participant_import import ParticipantParseError
    event=await _load(session,event_id,context,manage=True,lock=True)
    _assert_import_replaceable(event)
    content=await file.read(settings.max_upload_bytes+1)
    if len(content)>settings.max_upload_bytes:raise HTTPException(413,'Файл слишком большой')
    try:result=await create_preview(event,content,file.filename or'',users_client,context.actor_id)
    except ParticipantParseError as exc:raise HTTPException(422,str(exc))from exc
    await session.flush()
    return result

@router.post('/excel-confirm')
async def confirm_excel(event_id:int,body:ExcelConfirmation,session:AsyncSession=Depends(get_db_session),
        users_client=Depends(get_users_client),context:EventsContext=Depends(require_section_access)):
    from src.routers.participants import _assert_import_replaceable
    from src.services.excel_selection import confirm_preview
    from src.app_logger import get_app_logger
    event=await _load(session,event_id,context,manage=True,lock=True)
    _assert_import_replaceable(event)
    version=await confirm_preview(event,body,users_client,context.actor_id)
    queue_integration(session,event,kind='sync',update_selection=True,selection_version=version)
    get_app_logger().action(actor_type='user',actor_id=context.actor_id,actor_name=context.actor_name,
        action='event_excel_draft_confirm',entity_type='event',entity_id=event.id,
        summary=f'Проверен Excel для проекта СЗ: {len(body.rows)} строк; фактические участники не изменены')
    await session.flush()
    return selection_payload(event)


class DraftReportingConfirmation(BaseModel):
    expected_selection_version:StrictInt=Field(ge=0)
    expected_draft_fingerprint:str=Field(pattern=r'^[0-9a-f]{64}$')
    expected_document_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    coverage_subdivision_ids:list[StrictInt]=Field(min_length=1,max_length=100)
    evidence_role:Literal['program','theses','participant_appendix','report','signed_memo','other_report']='other_report'
    confirm_document_supports_event:Literal[True]
    confirm_roster_is_actual:Literal[True]

@router.get('/reporting-fallback/{document_id}')
async def preview_reporting_fallback(event_id:int,document_id:int,session:AsyncSession=Depends(get_db_session),context:EventsContext=Depends(require_section_access)):
    from src.routers.documents import _load_reporting_confirmable,_load_document
    from src.services.draft_reporting_fallback import preview
    event,repo=await _load_reporting_confirmable(session,event_id,context)
    document=await _load_document(repo,event,document_id)
    try:return preview(event,document)
    except ValueError as exc:raise HTTPException(409,str(exc))from exc

@router.post('/reporting-fallback/{document_id}')
async def confirm_reporting_fallback(event_id:int,document_id:int,body:DraftReportingConfirmation,
        session:AsyncSession=Depends(get_db_session),files_client=Depends(get_files_client),
        settings:Settings=Depends(get_settings),context:EventsContext=Depends(require_section_access)):
    from src.routers.documents import _load_reporting_confirmable,_load_document,confirm_reporting_evidence,ReportingEvidenceBody
    from src.services.reporting_evidence_confirmation import preview as actual_preview
    from src.services.draft_reporting_fallback import promote
    event,repo=await _load_reporting_confirmable(session,event_id,context,locked=True)
    document=await _load_document(repo,event,document_id)
    async def attest():
        current=actual_preview(event,document)
        snapshot_role=current['evidence_role']
        evidence=ReportingEvidenceBody(**{k:current[k]for k in ['expected_event_fingerprint','expected_roster_fingerprint','expected_document_sha256']},
            coverage_subdivision_ids=body.coverage_subdivision_ids,evidence_role=snapshot_role,
            confirm_document_supports_event=True,confirm_roster_is_actual=True,
            note='Пользователь подтвердил фактическое участие по сохранённому проекту и отчётному PDF; распознавание ИИ не заявляется')
        return await confirm_reporting_evidence(event_id,document_id,evidence,session=session,files_client=files_client,settings=settings,context=context)
    try:return await promote(session,event,document,body,actor_id=context.actor_id,actor_name=context.display_name,attest=attest)
    except ValueError as exc:raise HTTPException(409,str(exc))from exc
