from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy.ext.asyncio import AsyncSession

from src.api_serialization import detail_payload, participant_payload
from src.app_logger import get_app_logger
from src.authorization import EventsContext
from src.config import Settings, get_settings
from src.db.models import (
    MATCH_AMBIGUOUS,
    MATCH_MANUAL,
    MATCH_MATCHED,
    MATCH_NOT_FOUND,
    SOURCE_IMPORT,
    SOURCE_MANUAL,
    EventParticipant,
)
from src.dependencies import (
    get_db_session,
    get_readonly_session,
    get_users_client,
    get_files_client,
    require_section_access,
)
from src.repositories.event_repository import EventRepository
from src.services import event_service, exports
from src.services.participant_import import ParticipantParseError, build_template, parse_participants
from src.services.participant_store import ParticipantRow, build_participants, match_rows
from src.services.users_client import UsersServiceError
from src.services.integration_jobs import queue_integration
from src.services.participant_group_override import effective_group, effective_name

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/events/{event_id}/participants", tags=["participants"])


class EventGroupPatch(BaseModel):
    expected_version: str = Field(pattern=r'^[0-9a-f]{64}$')
    mode: Literal['manual', 'profile_current', 'profile_verified', 'reset'] = 'manual'
    group_id: StrictInt | None = Field(default=None, gt=0)
    group_title: str | None = Field(default=None, max_length=255)
    source_note: str = Field(default='',max_length=1000)
    source_reference: str = Field(default='',max_length=2000)
    source_kind: Literal['manual','document','excel'] = 'manual'
    full_name: str | None = Field(default=None,min_length=1,max_length=512)
    confirm_same_student: bool = False


@router.get('/group-catalog')
async def participant_group_catalog(event_id:int, session:AsyncSession=Depends(get_readonly_session),
        users_client=Depends(get_users_client), context:EventsContext=Depends(require_section_access)):
    repository=EventRepository(session);event=await repository.get(event_id)
    if event is None or not context.can_view_event(event.subdivision_id,event.responsible_profile_id,event.unit_ids):
        raise HTTPException(status_code=404,detail='Мероприятие не найдено')
    if not context.can_manage_event(event.subdivision_id,event.responsible_profile_id,event.unit_ids):
        raise HTTPException(status_code=403,detail='Недостаточно прав')
    if users_client is None: raise HTTPException(status_code=503,detail='Справочник групп недоступен')
    try: catalog=await users_client.event_student_directory('catalog')
    except UsersServiceError as exc: raise HTTPException(status_code=503,detail=str(exc)) from exc
    return {'items':[{'id':r['id'],'title':r['title']} for r in catalog.get('groups',[])]}


class EventGroupBatchRow(EventGroupPatch):
    participant_id: StrictInt = Field(gt=0)

class EventGroupBatch(BaseModel):
    rows: list[EventGroupBatchRow] = Field(min_length=1,max_length=2000)


async def _apply_group_batch(event, rows, *, session, users_client, context):
    """Prepare all read-only resolutions before atomically assigning local JSON."""
    from types import SimpleNamespace
    from src.services.participant_group_override import apply_group, group_version, invalidate_curator_reports, source_group_present
    by_id={p.id:p for p in event.participants}
    edit_by_id={r.participant_id:r for r in rows}
    if len({r.participant_id for r in rows})!=len(rows):
        raise HTTPException(status_code=422,detail='Участник указан несколько раз')
    for edit in rows:
        row=by_id.get(edit.participant_id)
        if row is None: raise HTTPException(status_code=404,detail='Участник не найден')
        if edit.expected_version!=group_version(row):
            raise HTTPException(status_code=409,detail=f'Группа участника {row.full_name} изменена. Обновите карточку.')
        if edit.mode=='profile_verified' and not edit.confirm_same_student:
            raise HTTPException(status_code=422,detail='Подтвердите, что выбранный профиль принадлежит этому студенту')
        if edit.mode=='profile_current' and (source_group_present(row) or (effective_group(row)['overridden'] and effective_group(row)['title'].strip())):
            raise HTTPException(status_code=409,detail='В исходном документе уже указана группа; выберите исправление вручную')
    fallback=[by_id[r.participant_id] for r in rows if r.mode in {'profile_current','profile_verified'}]
    unknown=[p for p in fallback if not p.profile_id]
    lookup_ids={p.id:p.profile_id for p in fallback if p.profile_id}
    profiles={};catalog={}
    try:
        if unknown:
            from src.services.official_report_completeness import full_name as complete_full_name
            if any(not complete_full_name(effective_name(p))for p in unknown):
                raise HTTPException(status_code=422,detail='Для поиска профиля нужно полное ФИО; совпадения одной фамилии недостаточно')
            if users_client is None: raise HTTPException(status_code=503,detail='Справочник студентов недоступен')
            found=await users_client.match_historical_identities([{'row_number':p.id,'full_name':effective_name(p),'group_title':''}for p in unknown])
            found={r.get('row_number'):r for r in found}
            for person in unknown:
                candidate=found.get(person.id)or{}
                if candidate.get('match_status')!='matched' or type(candidate.get('profile_id'))is not int:
                    raise HTTPException(status_code=422,detail=f'Не найден единственный профиль студента: {person.full_name}')
                lookup_ids[person.id]=candidate['profile_id']
        if fallback:
            if users_client is None: raise HTTPException(status_code=503,detail='Справочник студентов недоступен')
            # scope-info supplies the profile primary group, never min(enrollments).
            response=await users_client.scope_profiles(sorted(set(lookup_ids.values())))
            profiles={r['profile_id']:{k:r.get(k)for k in ['profile_id','full_name','kind','study_group_id','study_group_title']}for r in response}
        group_ids={r.group_id for r in rows if r.mode=='manual' and r.group_id is not None}
        for person in fallback:
            profile=profiles.get(lookup_ids[person.id])or{}
            if not profile.get('study_group_id') or profile.get('kind')!='student':
                raise HTTPException(status_code=422,detail=f'В профиле нет текущей учебной группы: {person.full_name}')
            if not person.profile_id and ' '.join(str(profile.get('full_name')or'').casefold().replace('ё','е').split())!=' '.join(effective_name(person).casefold().replace('ё','е').split()):
                raise HTTPException(status_code=422,detail='ФИО профиля не совпало с участником')
            group_ids.add(profile['study_group_id'])
        if group_ids:
            if users_client is None: raise HTTPException(status_code=503,detail='Справочник групп недоступен')
            if len(group_ids)>500: raise HTTPException(status_code=422,detail='Слишком много разных групп в одном запросе')
            response=await users_client.event_group_context(sorted(group_ids))
            catalog={g['group_id']:g['title']for g in response.get('items',[])}
            if not group_ids<=set(catalog): raise HTTPException(status_code=422,detail='Учебная группа не найдена')
    except UsersServiceError as exc: raise HTTPException(status_code=503,detail=str(exc)) from exc
    prepared=[]
    for edit in rows:
        row=by_id[edit.participant_id];gid,title,source=edit.group_id,edit.group_title,'manual_event'
        if edit.mode=='manual' and gid is None and title is None:
            existing=effective_group(row);gid,title=existing['id'],existing['title']
        proposed_name=edit.full_name
        source_profile_id=None
        if edit.mode in {'profile_current','profile_verified'}:
            source_profile_id=lookup_ids[row.id];gid=profiles[source_profile_id]['study_group_id'];source='profile_current'
            proposed_name=profiles[source_profile_id].get('full_name') or effective_name(row)
        if edit.mode!='reset' and gid is not None and gid in catalog: title=catalog[gid]
        if title is None: title=''
        shadow=SimpleNamespace(**{k:getattr(row,k)for k in ['id','event_id','profile_id','full_name','study_group_id','study_group_title','group_override_json']})
        try:
            changed,before,after=apply_group(shadow,expected_version=edit.expected_version,group_id=gid,group_title=title,
                source=source,actor_id=context.actor_id,actor_name=context.display_name,reset=edit.mode=='reset',source_profile_id=source_profile_id,source_note=edit.source_note,source_reference=edit.source_reference,asserted_source=edit.source_kind,full_name=proposed_name,verified_profile_correction=edit.mode=='profile_verified')
        except ValueError as exc: raise HTTPException(status_code=422,detail=str(exc)) from exc
        prepared.append((row,shadow.group_override_json,changed,before,after,source_profile_id))
    changes=[]
    for row,encoded,changed,before,after,lookup_id in prepared:
        if not changed: continue
        before_name=effective_name(row)
        row.group_override_json=encoded
        changes.append({'participant_id':row.id,'profile_id':row.profile_id,'source_profile_id':lookup_id,'before':before,'after':after,
            'source_group_id':row.study_group_id,'source_group_title':row.study_group_title,'source_note':edit_by_id[row.id].source_note,'source_reference':edit_by_id[row.id].source_reference,'source_kind':edit_by_id[row.id].source_kind,'source_full_name':row.full_name,'before_full_name':before_name,'full_name':effective_name(row)})
    if changes:
        event.updated_at=datetime.now(timezone.utc)
        if event.review_status=='accepted' and event.status!='cancelled':
            from src.services.curator_reports import queue_curator_reports
            invalidate_curator_reports(event)
            queue_curator_reports(session,event)
        get_app_logger().action(actor_type='user',actor_id=context.actor_id,actor_name=context.actor_name,
            action='event_participant_group_update',entity_type='event',entity_id=event.id,
            summary=f'Уточнены группы участников только в мероприятии: {len(changes)}',
            details_json={'event_id':event.id,'rows':changes,'profile_or_enrollment_changed':False})
        await session.flush()
    return {'changed':len(changes),'participants':[participant_payload(by_id[r.participant_id])for r in rows],
            'event':detail_payload(event,context)}


@router.patch('/groups')
async def update_event_participant_groups(event_id:int,body:EventGroupBatch,
        session:AsyncSession=Depends(get_db_session),users_client=Depends(get_users_client),context:EventsContext=Depends(require_section_access)):
    event,_=await _load_manageable(session,event_id,context)
    return await _apply_group_batch(event,body.rows,session=session,users_client=users_client,context=context)


@router.patch('/{participant_id}/group')
async def update_event_participant_group(event_id:int,participant_id:int,body:EventGroupPatch,
        session:AsyncSession=Depends(get_db_session),users_client=Depends(get_users_client),context:EventsContext=Depends(require_section_access)):
    event,_=await _load_manageable(session,event_id,context)
    result=await _apply_group_batch(event,[EventGroupBatchRow(participant_id=participant_id,**body.model_dump())],
        session=session,users_client=users_client,context=context)
    return {'changed':bool(result['changed']),'participant':result['participants'][0],'event':result['event']}


@router.post('/reconcile')
async def reconcile(event_id:int,session:AsyncSession=Depends(get_db_session),
    users_client=Depends(get_users_client),files_client=Depends(get_files_client),context:EventsContext=Depends(require_section_access)):
    event,repository=await _load_manageable(session,event_id,context)
    from src.services.historical_participant_identity import historical_policy,restore_owned_literal_groups,queue_historical_identity_reconciliation
    if historical_policy(event)is not None:
        changed=await restore_owned_literal_groups(event,users_client,files_client)
        queued=queue_historical_identity_reconciliation(session,event,actor=context.display_name)
        await session.flush()
        _journal(context,event.id,'event_participants_reconcile',f'Исторические снимки: восстановлено {changed}, задач сопоставления {queued}')
        return {'changed':changed,'queued':queued,'available':bool(users_client),'candidates':{},'historical_source_preserved':True,'event':detail_payload(event,context)}
    from src.services.participant_reconcile import reconcile_participants
    result=await reconcile_participants(event,users_client)
    if not result['available']:
        raise HTTPException(status_code=503,detail='Общая база участников недоступна')
    await session.flush()
    _journal(context,event.id,'event_participants_reconcile',f"Повторное сопоставление: обновлено {result['changed']} строк")
    return {**result,'event':detail_payload(event,context)}


@router.get("/template")
async def participants_template(
    event_id: int,
    session: AsyncSession = Depends(get_readonly_session),
    context: EventsContext = Depends(require_section_access),
) -> Response:
    await _load_manageable(session, event_id, context)
    return Response(
        content=build_template(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="uchastniki-shablon.xlsx"'},
    )


def _assert_import_replaceable(event):
    """Excel replaces only preliminary rosters; actual evidence remains source-owned."""
    import json
    from src.services.memo_participants import contribution
    from src.db.models import DOC_MEMO, DOC_OTHER
    locked = event.review_status == 'accepted'
    if event.participants:
        locked = locked or any(contribution(doc) or (doc.kind in {DOC_MEMO,DOC_OTHER} and doc.confirmed_at is not None) for doc in event.documents)
        try: metadata=json.loads(event.templates_json or '{}')
        except (ValueError,TypeError): metadata={}
        locked = locked or bool(metadata.get('reporting_evidence_confirmations_v1'))
    if locked:
        raise HTTPException(status_code=423,detail='Фактический список участников защищён от замены Excel. Уточните ФИО или группу в строке мероприятия либо загрузите исправленный подтверждающий скан.')


@router.post("/import")
async def import_participants(
    event_id: int,
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db_session),
    users_client=Depends(get_users_client),
    settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """Заменяет предварительный список участниками из Excel до подтверждения."""
    event, repository = await _load_manageable(session, event_id, context)
    _assert_import_replaceable(event)
    was_complete = event.is_complete
    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="Файл слишком большой")
    try:
        parsed = parse_participants(content, file.filename or "")
    except ParticipantParseError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    rows = [
        ParticipantRow(row_number=row.row_number, full_name=row.full_name, group_title=row.group_title)
        for row in parsed
    ]
    matches, available = await match_rows(users_client, rows)
    participants, duplicates = build_participants(rows, matches, source=SOURCE_IMPORT)
    await repository.replace_participants(event.id, participants)
    await repository.load_relations(event)
    event_service.recompute_status(event)
    if not was_complete and event.is_complete and (settings.cloud_folders_enabled or settings.notify_profile_id):
        queue_integration(session,event,kind='ready',actor=context.display_name)
    await session.flush()
    resolved = sum(1 for participant in participants if participant.is_resolved)
    ambiguous = sum(1 for participant in participants if participant.match_status == MATCH_AMBIGUOUS)
    _journal(
        context, event.id, "event_participants_import",
        f"Участники из Excel: {len(participants)} строк, {resolved} сопоставлено",
    )
    return {
        "rows_total": len(parsed),
        "stored": len(participants),
        "resolved": resolved,
        "ambiguous": ambiguous,
        "not_found": sum(1 for participant in participants if participant.match_status == MATCH_NOT_FOUND),
        "duplicates_dropped": duplicates,
        "matching_available": available,
        "candidates": {
            str(item.get("row_number")): item.get("candidates", [])
            for item in matches if item.get("match_status") == MATCH_AMBIGUOUS
        },
        "event": detail_payload(event, context),
    }

class ParticipantPatch(BaseModel):
    """Ручной разбор строки списка.

    `profile_id` — кого именно выбрал человек из кандидатов. Пустой означает
    «никого»: строка остаётся в списке снимком ФИО, но в подсчёт уникальных
    студентов не идёт.
    """

    profile_id: int | None = None
    full_name: str | None = Field(default=None, max_length=512)
    study_group_id: int | None = None
    study_group_title: str | None = Field(default=None, max_length=255)


class ParticipantAdd(BaseModel):
    full_name: str = Field(min_length=1, max_length=512)
    group_title: str = Field(default="", max_length=255)


def _journal(context: EventsContext, event_id: int, action: str, summary: str) -> None:
    get_app_logger().action(
        actor_type="user",
        actor_id=context.actor_id,
        actor_name=context.actor_name,
        action=action,
        entity_type="event",
        entity_id=event_id,
        summary=summary,
        details_json={"event_id": event_id},
    )


async def _load_manageable(session: AsyncSession, event_id: int, context: EventsContext):
    repository = EventRepository(session)
    event = await repository.get(event_id, for_update=True)
    if event is None or not context.can_view_event(
        event.subdivision_id, event.responsible_profile_id, event.unit_ids
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Мероприятие не найдено"
        )
    if not context.can_manage_event(
        event.subdivision_id, event.responsible_profile_id, event.unit_ids
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недостаточно прав для изменения этого мероприятия",
        )
    await repository.load_relations(event)
    return event, repository


@router.get("")
async def list_participants(
    event_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    repository = EventRepository(session)
    event = await repository.get(event_id)
    if event is None or not context.can_view_event(
        event.subdivision_id, event.responsible_profile_id, event.unit_ids
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Мероприятие не найдено"
        )
    participants = await repository.participants(event_id)
    unresolved = [p for p in participants if not p.is_resolved]
    return {
        "items": [participant_payload(p) for p in participants],
        "total": len(participants),
        "resolved": len(participants) - len(unresolved),
        # Неразобранные отдельным списком: это очередь работы, а не деталь
        # общего списка.
        "unresolved": [participant_payload(p) for p in unresolved],
    }


# Как строка разобрана — словами, как в карточке мероприятия.
MATCH_TITLES: dict[str, str] = {
    MATCH_MATCHED: "автоматически",
    MATCH_MANUAL: "вручную",
    MATCH_AMBIGUOUS: "неоднозначно",
    MATCH_NOT_FOUND: "не найден",
}


@router.post("/export")
async def export_participants(
    event_id: int,
    session: AsyncSession = Depends(get_readonly_session),
    context: EventsContext = Depends(require_section_access),
    users_client=Depends(get_users_client),
) -> dict:
    """Участники мероприятия в XLSX: №, ФИО, Группа, Сопоставление.

    Достаточно права видеть мероприятие — в файле то же, что в карточке.
    """
    repository = EventRepository(session)
    event = await repository.get(event_id)
    if event is None or not context.can_view_event(
        event.subdivision_id, event.responsible_profile_id, event.unit_ids
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Мероприятие не найдено"
        )
    await repository.load_relations(event)
    from src.services.participant_reconcile import reconcile_participants
    refreshed=await reconcile_participants(event,users_client)
    if event.participants and not refreshed['available']:
        raise HTTPException(status_code=503,detail='Общая база участников недоступна. Повторите формирование отчёта.')
    participants = sorted(event.participants,key=lambda p:(p.row_number,p.id))
    rows = [
        {
            "row_number": participant.row_number or None,
            "full_name": effective_name(participant),
            "study_group_title": effective_group(participant)["title"],
            "match_title": MATCH_TITLES.get(participant.match_status, participant.match_status),
        }
        for participant in participants
    ]
    content = exports.build_workbook([("Участники", exports.PARTICIPANT_COLUMNS, rows)])
    return exports.export_payload(
        report="participants",
        file_name=f"uchastniki-{event_id}.xlsx",
        content=content,
        academic_year=event.academic_year,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def add_participant(
    event_id: int,
    body: ParticipantAdd,
    session: AsyncSession = Depends(get_db_session),
    users_client=Depends(get_users_client),
    settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """Добавляет одного участника вручную — того, кто пришёл сверх списка.

    Сам список приходит из Excel или служебной записки; здесь — правка
    фактического состава после её подтверждения.
    """
    event, repository = await _load_manageable(session, event_id, context)
    was_complete = event.is_complete
    participants = await repository.participants(event_id)
    next_row = max((p.row_number for p in participants), default=0) + 1

    match: dict = {}
    if users_client is not None:
        try:
            found = await users_client.match_participants(
                [
                    {
                        "full_name": body.full_name,
                        "group_title": body.group_title,
                        "row_number": next_row,
                    }
                ]
            )
            match = found[0] if found else {}
        except UsersServiceError as exc:
            logger.warning("participant matching is unavailable: %s", exc)

    profile_id = match.get("profile_id")
    if profile_id is not None and any(p.profile_id == profile_id for p in participants):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Этот участник уже есть в списке",
        )

    participant = EventParticipant(
        event_id=event.id,
        profile_id=profile_id,
        full_name=str(match.get("full_name") or body.full_name),
        study_group_id=match.get("study_group_id"),
        study_group_title=str(match.get("study_group_title") or body.group_title),
        match_status=str(match.get("match_status") or MATCH_NOT_FOUND),
        source=SOURCE_MANUAL,
        row_number=next_row,
    )
    session.add(participant)
    await session.flush()
    await repository.load_relations(event)
    event_service.recompute_status(event)
    if not was_complete and event.is_complete and (settings.cloud_folders_enabled or settings.notify_profile_id):
        queue_integration(session,event,kind='ready',actor=context.display_name)
    await session.flush()
    _journal(
        context,
        event.id,
        "event_participant_add",
        f"Добавлен участник: {participant.full_name}"
        + (f", {participant.study_group_title}" if participant.study_group_title else ""),
    )
    return participant_payload(participant)


@router.put("/{participant_id}")
async def resolve_participant(
    event_id: int,
    participant_id: int,
    body: ParticipantPatch,
    session: AsyncSession = Depends(get_db_session),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """Разбор нераспознанной строки: человек выбирает, кто это.

    Статус становится `manual` — так в отчётах видно, что связь поставлена
    руками, а не найдена автоматически.
    """
    event, repository = await _load_manageable(session, event_id, context)
    participant = next(
        (p for p in await repository.participants(event_id) if p.id == participant_id),
        None,
    )
    if participant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Участник не найден"
        )

    if body.profile_id is not None:
        clash = next(
            (
                p
                for p in await repository.participants(event_id)
                if p.profile_id == body.profile_id and p.id != participant_id
            ),
            None,
        )
        if clash is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Этот студент уже отмечен на мероприятии",
            )

    participant.profile_id = body.profile_id
    participant.match_status = MATCH_MANUAL if body.profile_id is not None else MATCH_NOT_FOUND
    if body.full_name is not None:
        participant.full_name = body.full_name.strip()
    if body.study_group_id is not None:
        participant.study_group_id = body.study_group_id
    if body.study_group_title is not None:
        participant.study_group_title = body.study_group_title.strip()

    await session.flush()
    await repository.load_relations(event)
    _journal(
        context,
        event.id,
        "event_participant_resolve",
        f"Участник сопоставлен вручную: {participant.full_name}",
    )
    return participant_payload(participant)


@router.delete("/{participant_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def remove_participant(
    event_id: int,
    participant_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: EventsContext = Depends(require_section_access),
) -> None:
    event, repository = await _load_manageable(session, event_id, context)
    participant = next(
        (p for p in await repository.participants(event_id) if p.id == participant_id),
        None,
    )
    if participant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Участник не найден"
        )
    name = participant.full_name
    await session.delete(participant)
    await session.flush()
    _journal(context, event.id, "event_participant_remove", f"Удалён участник: {name}")


class ParticipantsDelete(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=2000)


# Сколько ФИО перечислять в журнале. Остальные -- числом: запись читают в
# истории мероприятия, и простыня из сотни фамилий там не поможет.
JOURNAL_NAMES_LIMIT = 5


@router.post("/delete")
async def remove_participants(
    event_id: int,
    body: ParticipantsDelete,
    session: AsyncSession = Depends(get_db_session),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """Удаляет выбранных участников пачкой, в том числе несопоставленных.

    Одним запросом и одной записью журнала: снять два десятка ошибочных строк
    по одной -- это два десятка запросов и два десятка строк в истории.
    Чужие для мероприятия идентификаторы молча пропускаются, а не валят весь
    запрос: список на экране мог устареть.
    """
    event, repository = await _load_manageable(session, event_id, context)
    wanted = set(body.ids)
    doomed = [p for p in await repository.participants(event_id) if p.id in wanted]
    if not doomed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Участники не найдены"
        )
    names = [p.full_name for p in doomed]
    for participant in doomed:
        await session.delete(participant)
    await session.flush()

    await repository.load_relations(event)
    event_service.recompute_status(event)
    await session.flush()

    listed = ", ".join(names[:JOURNAL_NAMES_LIMIT])
    rest = len(names) - JOURNAL_NAMES_LIMIT
    summary = (
        f"Удалён участник: {listed}"
        if len(names) == 1
        else f"Удалено участников: {len(names)} — {listed}" + (f" и ещё {rest}" if rest > 0 else "")
    )
    _journal(context, event.id, "event_participant_remove", summary)
    return detail_payload(event, context)
