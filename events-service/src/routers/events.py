from __future__ import annotations

import logging
import json
from urllib.parse import quote
from fastapi.responses import Response, RedirectResponse
from datetime import date, datetime, timezone
import hashlib

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, StrictBool, StrictInt, ConfigDict
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api_serialization import detail_payload, event_payload
from src.app_logger import get_app_logger
from src.config import Settings, get_settings
from src.authorization import (
    SCOPE_GLOBAL,
    SCOPE_NONE,
    EventsContext,
    require_manage,
    require_plan_manage,
    require_review,
)
from src.db.models import (
    DIRECTIONS, DIRECTION_TITLES, LEVELS, LEVEL_TITLES,
    REVIEW_PENDING, STATUS_CANCELLED, DOC_ORDER_DRAFT, ORDER_DIRECTIVE,
    Event, EventDocument, EventIntegrationJob, EventSubdivision,
)
from src.dependencies import (
    get_db_session,
    get_files_client,
    get_logs_client,
    get_readonly_session,
    get_users_client,
    require_section_access,
)
from src.services.cloud_folder import ensure_event_folder, resolve_department
from src.services.integration_jobs import queue_integration
from src.services.files_client import FilesServiceError
from src.services.users_client import UsersServiceError
from src.repositories.event_repository import EventQuery, EventRepository
from src.services import event_service, exports, reports
from src.services.academic_year import academic_year_for, current_academic_year
from src.services.logs_client import LogsServiceError
from src.services.people import backfill_person_names
from src.services.responsible import forget_profile_if_renamed, resolve_responsibles
from src.services.event_defaults import fundamental_department

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/events", tags=["events"])


# --------------------------------------------------------------------------
# Схемы
# --------------------------------------------------------------------------


class EventCreate(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    subdivision_id: int | None = None
    subdivision_ids: list[int] = Field(default_factory=list, max_length=50)
    start_date: date | None = None
    subdivision_name: str = Field(default="", max_length=512)
    direction: str = Field(default="", max_length=32)
    level: str = Field(default="", max_length=32)
    period_text: str = Field(default="", max_length=128)
    planned_from: date | None = None
    planned_to: date | None = None
    target_headcount: int = Field(default=0, ge=0)
    is_fundamental: bool = False
    industrial_partner: str = Field(default="", max_length=512)
    venue: str = Field(default="", max_length=512)
    responsible_profile_id: int | None = None
    responsible_name: str = Field(default="", max_length=255)
    academic_year: str = Field(default="", max_length=9)


class EventUpdate(BaseModel):
    """Частичное обновление: `None` — «поле не трогать».

    Плановые поля отделены от фактических не типом, а правом: их правку
    пропускает только `events.plan.manage.global`. См. `PLAN_FIELDS`.
    """

    title: str | None = Field(default=None, min_length=1, max_length=512)
    subdivision_id: int | None = None
    subdivision_name: str | None = Field(default=None, max_length=512)
    direction: str | None = Field(default=None, max_length=32)
    level: str | None = Field(default=None, max_length=32)
    period_text: str | None = Field(default=None, max_length=128)
    planned_from: date | None = None
    planned_to: date | None = None
    target_headcount: int | None = Field(default=None, ge=0)
    is_fundamental: bool | None = None
    industrial_partner: str | None = Field(default=None, max_length=512)
    venue: str | None = Field(default=None, max_length=512)
    responsible_profile_id: int | None = None
    responsible_name: str | None = Field(default=None, max_length=255)
    news_url: str | None = Field(default=None, max_length=1024)
    held_on: date | None = None


# Поля, которые принадлежат плану, а не кафедре. Заведующий их видит, но не
# правит: иначе «целевая численность» подгонялась бы под факт, и метрика
# «план против факта» перестала бы что-либо значить.
PLAN_FIELDS: frozenset[str] = frozenset(
    {
        "subdivision_id",
        "subdivision_name",
        "direction",
        "level",
        "period_text",
        "planned_from",
        "planned_to",
        "target_headcount",
    }
)


class HoldIn(BaseModel):
    held_on: date


class CancelIn(BaseModel):
    reason: str = Field(default="", max_length=512)


class ReviewIn(BaseModel):
    accepted: bool
    # Комментарий обязателен при возврате: «на доработку» без объяснения — это
    # задача без условия, и заведующий всё равно придёт спрашивать голосом.
    comment: str = Field(default="", max_length=4000)


# --------------------------------------------------------------------------
# Вспомогательное
# --------------------------------------------------------------------------


async def _load(
    session: AsyncSession, event_id: int, context: EventsContext, *, manage: bool = False, lock: bool = False
) -> Event:
    event = await EventRepository(session).get(event_id, for_update=manage or lock)
    # «Нет доступа» и «не существует» отвечают одинаково: иначе перебором
    # идентификаторов можно было бы узнать, какие мероприятия есть у соседней
    # кафедры.
    if event is None or not context.can_view_event(
        event.subdivision_id, event.responsible_profile_id, event.unit_ids
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Мероприятие не найдено"
        )
    if manage and not context.can_manage_event(
        event.subdivision_id, event.responsible_profile_id, event.unit_ids
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недостаточно прав для изменения этого мероприятия",
        )
    await EventRepository(session).load_relations(event)
    return event


def _validate_enums(direction: str | None, level: str | None) -> None:
    if direction and direction not in DIRECTIONS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Неизвестная направленность: {direction}",
        )
    if level and level not in LEVELS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Неизвестный уровень: {level}",
        )


def _journal(context: EventsContext, event: Event, action: str, summary: str) -> None:
    get_app_logger().action(
        actor_type="user",
        actor_id=context.actor_id,
        actor_name=context.actor_name,
        action=action,
        entity_type="event",
        entity_id=event.id,
        summary=summary,
        details_json={
            "event_id": event.id,
            "title": event.title,
            "subdivision_id": event.subdivision_id,
            "status": event.status,
            "review_status": event.review_status,
        },
    )


# --------------------------------------------------------------------------
# Маршруты
# --------------------------------------------------------------------------


class EventListFilters:
    """Фильтры списка из строки запроса.

    Одни и те же для экрана и для выгрузки в XLSX: файл обязан содержать ровно
    то, что человек видит под своими фильтрами, только без пагинации.
    """

    def __init__(
        self,
        academic_year: str = Query(default=""),
        subdivision_id: int | None = Query(default=None),
        responsible_profile_id: int | None = Query(default=None),
        event_status: str = Query(default="", alias="status"),
        review_status: str = Query(default=""),
        direction: str = Query(default=""),
        level: str = Query(default=""),
        is_fundamental: bool | None = Query(default=None),
        search: str = Query(default="", max_length=255),
        held_from: date | None = Query(default=None),
        held_to: date | None = Query(default=None),
        incomplete_only: bool = Query(default=False),
        activity_projection: bool = Query(default=False),
        sort: str = Query(default="", pattern="^(|title|subdivision_name|responsible_name|when|status|artifacts|participants)$"),
        sort_dir: str = Query(default="asc", pattern="^(asc|desc)$"),
    ) -> None:
        self.academic_year = academic_year
        self.subdivision_id = subdivision_id
        self.responsible_profile_id = responsible_profile_id
        self.status = event_status
        self.review_status = review_status
        self.direction = direction
        self.level = level
        self.is_fundamental = is_fundamental
        self.search = search
        self.held_from = held_from
        self.held_to = held_to
        self.incomplete_only = incomplete_only
        self.activity_projection = activity_projection
        self.sort = sort
        self.sort_dir = sort_dir

    def query(self, context: EventsContext, *, limit: int = 0, offset: int = 0) -> EventQuery:
        return EventQuery(
            scope=context.view_scope,
            actor_id=context.actor_id,
            subdivision_ids=context.subdivision_ids,
            academic_year=self.academic_year,
            subdivision_id=self.subdivision_id,
            responsible_profile_id=self.responsible_profile_id,
            status=self.status,
            review_status=self.review_status,
            direction=self.direction,
            level=self.level,
            is_fundamental=self.is_fundamental,
            search=self.search,
            held_from=self.held_from,
            held_to=self.held_to,
            incomplete_only=self.incomplete_only,
            activity_projection=self.activity_projection,
            sort=self.sort,
            sort_dir=self.sort_dir,
            limit=limit,
            offset=offset,
        )


@router.get("")
async def list_events(
    filters: EventListFilters = Depends(),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db_session),
    users_client=Depends(get_users_client),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    query = filters.query(context, limit=limit, offset=offset)
    items, total = await EventRepository(session).page(query)
    # Ответственные без профиля -- только с этой страницы: пачкой в один запрос.
    await resolve_responsibles(items, users_client)
    await session.flush()
    return {
        "items": [event_payload(event) for event in items],
        "total": total,
        "limit": limit,
        "offset": offset,
        "scope": context.view_scope,
        "allowed_subdivision_ids": None if context.view_scope == SCOPE_GLOBAL else sorted(context.subdivision_ids),
        "can_manage": context.manage_scope != SCOPE_NONE,
        "can_manage_plan": context.can_manage_plan,
        "can_review": context.can_review,
    }


@router.post("/export")
async def export_events(
    filters: EventListFilters = Depends(),
    session: AsyncSession = Depends(get_readonly_session),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """Перечень мероприятий в XLSX — под теми же фильтрами, что и список.

    Отдельного права не требует: в файл попадает только то, что человеку и так
    видно на экране, с той же областью видимости.
    """
    query = filters.query(context)
    events = await EventRepository(session).list_all(query)
    if query.incomplete_only:
        events = [event for event in events if not event.is_complete]
    content = exports.build_workbook(
        [("Мероприятия", exports.EVENT_COLUMNS, reports.events_table(events))]
    )
    year = query.academic_year.replace("/", "-")
    return exports.export_payload(
        report="events",
        file_name=f"meropriyatiya-{year}.xlsx" if year else "meropriyatiya.xlsx",
        content=content,
        academic_year=query.academic_year,
    )


@router.get("/create-options")
async def create_options(
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """Справочники формы и кафедры, для которых разрешено создание."""
    require_manage(context)
    return {
        "subdivision_ids": (
            None if context.manage_scope == SCOPE_GLOBAL else sorted(context.subdivision_ids)
        ),
        "default_subdivision_ids": sorted(context.subdivision_ids),
        "directions": [{"value": code, "label": DIRECTION_TITLES[code]} for code in DIRECTIONS],
        "levels": [{"value": code, "label": LEVEL_TITLES[code]} for code in LEVELS],
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_event(
    body: EventCreate,
    session: AsyncSession = Depends(get_db_session),
    users_client=Depends(get_users_client),
    files_client=Depends(get_files_client),
    settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    require_manage(context)
    if body.start_date is not None:
        body.planned_from = body.start_date
        body.planned_to = body.start_date
        body.period_text = body.start_date.strftime("%d.%m.%Y")
        body.academic_year = academic_year_for(body.start_date)
        body.direction = body.direction or "educational"
        body.level = body.level or "university"
    units = list(dict.fromkeys(body.subdivision_ids or ([body.subdivision_id] if body.subdivision_id else [])))
    if not units and context.subdivision_ids:
        units = [min(context.subdivision_ids)]
    # Do not let a unit-scoped account add a foreign department as co-organizer.
    if any(not context.can_manage_event(unit) for unit in units):
        raise HTTPException(status_code=403, detail="Можно выбирать только доступные кафедры")
    departments = []
    compact_form = body.start_date is not None or bool(body.subdivision_ids)
    if units:
        if users_client is None:
            raise HTTPException(status_code=503, detail='Справочник кафедр временно недоступен. Повторите создание позже.')
        try:
            catalog = {int(d["id"]): d for d in await users_client.list_subdivisions()}
        except UsersServiceError as exc:
            raise HTTPException(status_code=503, detail="Справочник кафедр временно недоступен. Повторите создание позже.") from exc
        if compact_form and any(unit not in catalog or catalog[unit].get("type", "department") not in {"department","base_department"} for unit in units):
            raise HTTPException(status_code=422, detail="Выберите действующие кафедры")
        departments = [catalog[unit] for unit in units if unit in catalog and catalog[unit].get('type', 'department') in {'department','base_department'}]
        if compact_form:
            body.subdivision_id = units[0]
        if departments and (compact_form or not body.subdivision_name):
            body.subdivision_name = departments[0]["name"]
    _validate_enums(body.direction, body.level)
    if not context.can_manage_event(body.subdivision_id, body.responsible_profile_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Мероприятие можно заводить только для своей кафедры",
        )

    academic_year = body.academic_year
    if not academic_year:
        academic_year = (
            academic_year_for(body.planned_from)
            if body.planned_from is not None
            else current_academic_year()
        )

    from src.services.event_templates import normalized_event_venue
    event = Event(
        title=body.title.strip(),
        subdivision_id=body.subdivision_id,
        subdivision_name=body.subdivision_name.strip(),
        direction=body.direction,
        level=body.level,
        period_text=body.period_text.strip(),
        planned_from=body.planned_from,
        planned_to=body.planned_to,
        target_headcount=body.target_headcount,
        is_fundamental=body.is_fundamental or any(
            fundamental_department(d.get("name", ""), d.get("short_name", "")) for d in departments
        ) or fundamental_department(body.subdivision_name),
        industrial_partner=body.industrial_partner.strip(),
        venue=normalized_event_venue(body.venue),
        responsible_profile_id=body.responsible_profile_id,
        responsible_name=body.responsible_name.strip(),
        academic_year=academic_year,
        created_by_profile_id=context.actor_id,
    )
    event.subdivisions = [EventSubdivision(subdivision_id=d["id"], name=d["name"], short_name=d.get("short_name") or "") for d in departments]
    people = None
    if body.start_date is not None and not event.responsible_name and event.responsible_profile_id is None and users_client is not None:
        try:
            people = await users_client.department_people(units)
            for row in event.subdivisions:
                department_people = next((item for item in people.get("items", []) if item.get("subdivision_id") == row.subdivision_id), {})
                row.education_profile_id = (department_people.get("education_responsible") or {}).get("profile_id")
                row.accompanying_profile_id = (department_people.get("accompanying") or {}).get("profile_id")
            primary = next(iter(people.get("items", [])), {})
            person = primary.get("event_responsible") or primary.get("education_responsible") or {}
            event.responsible_profile_id = person.get("profile_id") or context.actor_id
            event.responsible_name = person.get("full_name") or context.display_name
        except Exception:
            logger.exception("Cannot resolve automatic event responsible; using creator")
            event.responsible_profile_id, event.responsible_name = context.actor_id, context.display_name
    if settings.cloud_folders_enabled:
        primary_department = next((d for d in departments if d['id'] == event.subdivision_id), None)
        if primary_department:
            event.subdivision_name = primary_department['name']
            event.subdivision_short_name = primary_department.get('short_name') or primary_department['name']
        else:
            await resolve_department(event, users_client)
    await resolve_responsibles([event], users_client, force=True)
    from src.services.cat_responsibility import apply_cat_responsibility, event_is_cat, CatDirectoryUnavailable
    if users_client is not None and units and (people is not None or event_is_cat(event)):
        try:
            if people is None:
                people = await users_client.department_people(units)
            apply_cat_responsibility(event, people.get('items') or [])
        except (UsersServiceError, CatDirectoryUnavailable) as exc:
            raise HTTPException(status_code=503, detail='Не удалось проверить ответственного ЦАТ. Повторите позже.') from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    event_service.recompute_status(event)
    repository = EventRepository(session)
    repository.add(event)
    await session.flush()
    await repository.load_relations(event)
    if settings.cloud_folders_enabled:
        # Isolated suffix only for genuine collisions after punctuation removal.
        from src.services.cloud_folder import allocate_folder
        await allocate_folder(session,event)
        await ensure_event_folder(event, files_client, enabled=True)
        metadata=json.loads(event.templates_json or '{}')
        metadata['template_preparation_v1']={'status':'queued','error':''}
        event.templates_json=json.dumps(metadata,ensure_ascii=False)
        queue_integration(session,event,kind='sync', generate_templates=True)
    _journal(context, event, "event_create", f"Заведено мероприятие «{event.title}»")
    return detail_payload(event, context)


@router.get("/{event_id}/templates/{kind}")
async def download_event_example(event_id: int, kind: str,
    session: AsyncSession = Depends(get_db_session),
    files_client=Depends(get_files_client),
    context: EventsContext = Depends(require_section_access)):
    event = await _load(session, event_id, context)
    metadata = json.loads(event.templates_json or "{}").get(kind) if kind in ("directive", "memo") else None
    if not metadata or not metadata.get("file_id") or files_client is None:
        raise HTTPException(status_code=404, detail="Пример ещё не сформирован")
    upstream = await files_client.open_content(int(metadata["file_id"]))
    try:
        content = await upstream.aread()
    finally:
        await upstream.aclose()
    from src.services.event_templates import CONTENT_TYPE
    return Response(content, media_type=CONTENT_TYPE,
        headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(metadata["filename"])})


@router.post("/{event_id}/templates/prepare")
async def prepare_event_templates(event_id: int,
    session: AsyncSession = Depends(get_db_session), files_client=Depends(get_files_client),
    users_client=Depends(get_users_client), settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access)):
    event = await _load(session, event_id, context, manage=True)
    if event.review_status == 'accepted' or event.status == 'cancelled':
        raise HTTPException(status_code=409, detail='Проекты принятого или отменённого мероприятия не изменяются')
    if not settings.cloud_folders_enabled or files_client is None:
        raise HTTPException(status_code=503, detail="Облачные проекты документов недоступны")
    if not await ensure_event_folder(event, files_client, enabled=True):
        raise HTTPException(status_code=502, detail="Не удалось подготовить папку мероприятия")
    from src.services.event_templates import ensure_event_templates
    try:
        await ensure_event_templates(event, files_client, users_client, upgrade_legacy=True)
        metadata=json.loads(event.templates_json or '{}');metadata['template_preparation_v1']={'status':'ready','error':''};event.templates_json=json.dumps(metadata,ensure_ascii=False)
        if event.latest_documents.get('order') or event.latest_documents.get('memo'):
            queue_integration(session, event, cleanup_templates=True)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (FilesServiceError, RuntimeError) as exc:
        raise HTTPException(status_code=502, detail="Не удалось подготовить проекты. Повторите попытку.") from exc
    _journal(context, event, "event_templates_prepare", "Подготовлены предзаполненные проекты документов")
    await session.flush()
    return detail_payload(event, context)


@router.get("/{event_id}/templates/{kind}/edit")
async def edit_event_template(event_id: int, kind: str,
    session: AsyncSession = Depends(get_db_session), files_client=Depends(get_files_client),
    context: EventsContext = Depends(require_section_access)):
    event = await _load(session, event_id, context)
    if not context.can_manage_event(event.subdivision_id, event.responsible_profile_id, event.unit_ids):
        raise HTTPException(status_code=403, detail="Недостаточно прав для редактирования проекта")
    template = json.loads(event.templates_json or "{}").get(kind) if kind in ("directive", "memo") else None
    if not template or not template.get("file_id") or files_client is None:
        raise HTTPException(status_code=404, detail="Проект ещё не подготовлен")
    try:
        url = await files_client.template_editor(int(template["file_id"]), event.cloud_folder_url)
    except FilesServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return RedirectResponse(url, status_code=302)


@router.post("/{event_id}/templates/directive/submit")
async def submit_order_template(event_id: int,
    session: AsyncSession = Depends(get_db_session), files_client=Depends(get_files_client),
    settings: Settings = Depends(get_settings), context: EventsContext = Depends(require_section_access)):
    event = await _load(session, event_id, context, manage=True)
    if event.latest_documents.get("order") is not None:
        raise HTTPException(status_code=409, detail="Подписанный документ уже загружен")
    metadata = json.loads(event.templates_json or "{}")
    template = metadata.get("directive") or {}
    if template.get("version", 0) < 2 or not template.get("file_id") or files_client is None:
        raise HTTPException(status_code=409, detail="Сначала подготовьте и заполните проект распоряжения")
    try:
        upstream = await files_client.open_template_content(int(template["file_id"]))
        try:
            content = await upstream.aread()
        finally:
            await upstream.aclose()
        from src.services.event_templates import read_package
        from zipfile import BadZipFile
        import xml.etree.ElementTree as ET
        try:
            package, root, _prefixes = read_package(content)
            package.close()
            if root.tag != "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}document":
                raise ValueError("Некорректный проект Word")
        except (BadZipFile, KeyError, ET.ParseError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="Облачный проект Word повреждён. Проверьте файл перед отправкой.") from exc
        checksum = hashlib.sha256(content).hexdigest()
        draft = event.latest_documents.get(DOC_ORDER_DRAFT)
        if draft is not None and template.get("submitted_sha256") == checksum:
            return detail_payload(event, context)
        # A saved snapshot preserves exactly the version sent for signature.
        uploaded = await files_client.upload(folder=event.cloud_folder_path,
            filename="Проект_распоряжения_на_подписание.docx", content=content,
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            owner_profile_id=context.actor_id)
    except FilesServiceError as exc:
        raise HTTPException(status_code=502, detail="Не удалось сохранить проект для подписания. Повторите попытку.") from exc
    if not uploaded.get("id"):
        raise HTTPException(status_code=502, detail="Хранилище не подтвердило сохранение проекта")
    document = EventDocument(event_id=event.id, kind=DOC_ORDER_DRAFT, order_type=ORDER_DIRECTIVE,
        file_id=int(uploaded["id"]), file_name=uploaded.get("original_filename") or "Проект_распоряжения_на_подписание.docx",
        content_type=uploaded.get("content_type") or "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        size_bytes=len(content), cloud_url=uploaded.get("external_url") or "",
        uploaded_by_profile_id=context.actor_id, uploaded_by_name=context.display_name[:255])
    session.add(document)
    await session.flush()
    template.update(submitted_at=datetime.now(timezone.utc).isoformat(), submitted_by=context.display_name,
        submitted_document_id=document.id, submitted_sha256=checksum)
    event.templates_json = json.dumps(metadata, ensure_ascii=False)
    await EventRepository(session).load_relations(event)
    if settings.notify_profile_id:
        queue_integration(session, event, kind="order_submission", actor=context.display_name, filename=document.file_name)
    _journal(context, event, "event_order_submit", "Проект распоряжения отправлен на подписание")
    await session.flush()
    return detail_payload(event, context)


@router.get("/{event_id}")
async def get_event(
    event_id: int,
    session: AsyncSession = Depends(get_db_session),
    users_client=Depends(get_users_client),
    settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    event = await _load(session, event_id, context)
    await resolve_responsibles([event], users_client)
    await backfill_person_names(event, users_client)
    candidates = {}
    if settings.reconcile_on_read:
        from src.services.participant_reconcile import reconcile_participants
        result = await reconcile_participants(event,users_client)
        candidates = result['candidates']
    await session.flush()
    from src.services.accompanying_staff import enrich_accompanying_names
    await enrich_accompanying_names(event, users_client)
    return {**detail_payload(event, context),'participant_candidates':candidates}


# Подписи действий журнала. Коды -- внутреннее дело сервиса, как и подписи
# справочников: фронтенд получает готовый текст.
ACTION_TITLES: dict[str, str] = {
    "event_create": "Мероприятие заведено",
    "event_update": "Изменены сведения",
    "event_news_update": "Ссылка на новость",
    "event_hold": "Отмечено проведённым",
    "event_cancel": "Отменено",
    "event_restore": "Возвращено в работу",
    "event_review": "Приёмка",
    "event_document_upload": "Загружен документ",
    "event_order_submit": "Проект отправлен на подписание",
    "event_templates_prepare": "Подготовлены проекты документов",
    "event_document_update": "Изменены реквизиты записки",
    "event_document_delete": "Удалён документ",
    "event_participants_import": "Загружен список участников",
    "event_participant_add": "Добавлен участник",
    "event_participant_resolve": "Участник сопоставлен",
    "event_participant_remove": "Удалён участник",
}


# Как поля называются в истории. Профиль ответственного отдельно не
# называем: он меняется вместе с ФИО и читается как та же правка.
FIELD_TITLES: dict[str, str] = {
    "title": "название",
    "subdivision_id": "кафедра",
    "subdivision_name": "кафедра",
    "direction": "направленность",
    "level": "уровень",
    "period_text": "срок по плану",
    "planned_from": "срок по плану",
    "planned_to": "срок по плану",
    "target_headcount": "целевая численность",
    "industrial_partner": "индустриальный партнёр",
    "venue": "место проведения",
    "responsible_name": "ответственный",
    "held_on": "дата проведения",
}

# Отметка-переключатель: в истории читается действием, а не «изменено: ...».
FUNDAMENTAL_SUMMARIES: dict[bool, str] = {
    True: "Отмечено как фундаментальная дисциплина",
    False: "Снята отметка «Фундаментальная дисциплина»",
}


def _journal_update(
    context: EventsContext, event: Event, changed: list[str], old_news_url: str
) -> None:
    """Правка мероприятия -- конкретными событиями, а не «мероприятие изменено».

    Ссылка на новость -- один из четырёх артефактов приёмки, поэтому у неё
    своё событие с самой ссылкой. Остальное -- одной записью со списком полей.
    Сохранение без изменений в журнал не пишется.
    """
    if "news_url" in changed:
        if not event.news_url:
            summary = "Ссылка на новость удалена"
        elif old_news_url:
            summary = f"Ссылка на новость изменена: {event.news_url}"
        else:
            summary = f"Добавлена ссылка на новость: {event.news_url}"
        _journal(context, event, "event_news_update", summary)

    if "is_fundamental" in changed:
        _journal(
            context, event, "event_update", FUNDAMENTAL_SUMMARIES[bool(event.is_fundamental)]
        )

    fields = list(dict.fromkeys(FIELD_TITLES[name] for name in changed if name in FIELD_TITLES))
    if fields:
        _journal(context, event, "event_update", "Изменено: " + ", ".join(fields))


@router.get("/{event_id}/history")
async def event_history(
    event_id: int,
    session: AsyncSession = Depends(get_db_session),
    logs_client=Depends(get_logs_client),
    users_client=Depends(get_users_client),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """История действий с мероприятием из журнала logs-service.

    Видна тому, кто видит мероприятие: права проверяются здесь, а не правом
    на весь журнал. Журнал недоступен -- `available: false`, а не ошибка:
    карточка без истории остаётся рабочей.
    """
    await _load(session, event_id, context)
    if logs_client is None:
        return {"items": [], "available": False}
    try:
        rows = await logs_client.event_history(event_id)
    except LogsServiceError as exc:
        logger.warning("event history is unavailable for event=%s: %s", event_id, exc)
        return {"items": [], "available": False}

    names: dict[int, str] = {}
    if users_client is not None:
        names = await users_client.profile_names(
            [int(row["actor_id"]) for row in rows if row.get("actor_id")]
        )
    items = []
    for row in rows:
        actor_id = row.get("actor_id")
        action = str(row.get("action") or "")
        items.append(
            {
                "id": row.get("id"),
                "created_at": row.get("created_at"),
                "action": action,
                "action_title": ACTION_TITLES.get(action, action),
                "summary": row.get("summary") or "",
                "actor_id": actor_id,
                # ФИО из профиля, иначе то, что записано в журнале (логин).
                "actor_name": (names.get(int(actor_id)) if actor_id else None)
                or row.get("actor_name")
                or "",
            }
        )
    return {"items": items, "available": True}


@router.put("/{event_id}")
async def update_event(
    event_id: int,
    body: EventUpdate,
    session: AsyncSession = Depends(get_db_session),
    users_client=Depends(get_users_client),
    files_client=Depends(get_files_client),
    settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    event = await _load(session, event_id, context, manage=True)
    changes = body.model_dump(exclude_unset=True)
    from src.services.event_templates import _planned_unsigned, normalized_event_venue
    if isinstance(changes.get('venue'), str) and _planned_unsigned(event):
        changes['venue'] = normalized_event_venue(changes['venue'])
    # Колонка NOT NULL: явный null значит «не трогать», как и отсутствие поля.
    if "is_fundamental" in changes and changes["is_fundamental"] is None:
        changes.pop("is_fundamental")

    touched_plan = PLAN_FIELDS & set(changes)
    if touched_plan and not context.can_manage_plan:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Плановые поля правит только дирекция: "
                + ", ".join(sorted(touched_plan))
            ),
        )

    _validate_enums(changes.get("direction"), changes.get("level"))

    if "subdivision_id" in changes and not context.can_manage_event(
        changes["subdivision_id"], event.responsible_profile_id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Мероприятие нельзя передать на недоступную вам кафедру",
        )

    # Новое ФИО без явного профиля -- новый человек: привязку снимаем и
    # ищем заново, иначе ссылка и права остались бы у прежнего.
    renamed = "responsible_name" in changes and "responsible_profile_id" not in changes
    if renamed:
        forget_profile_if_renamed(event, changes["responsible_name"] or "")

    old_subdivision_id = event.subdivision_id
    changed: list[str] = []
    old_news_url = event.news_url or ""
    for name, value in changes.items():
        if isinstance(value, str):
            value = value.strip()
        if getattr(event, name) != value:
            changed.append(name)
        setattr(event, name, value)

    if "subdivision_id" in changed:
        if users_client is None:
            raise HTTPException(status_code=503, detail='Не удалось проверить новую кафедру. Повторите позже.')
        try:
            catalog = await users_client.list_subdivisions()
        except UsersServiceError as exc:
            raise HTTPException(status_code=503, detail='Не удалось проверить новую кафедру. Повторите позже.') from exc
        department = next((d for d in catalog if d['id'] == event.subdivision_id), None)
        if department is None:
            raise HTTPException(status_code=422, detail='Выберите действующую кафедру')
        event.subdivision_name = department['name']
        event.subdivision_short_name = department.get('short_name') or ''
        old_primary = [row for row in event.subdivisions if row.subdivision_id == old_subdivision_id]
        for row in old_primary:
            event.subdivisions.remove(row)
        if event.subdivision_id is not None and not any(row.subdivision_id == event.subdivision_id for row in event.subdivisions):
            event.subdivisions.append(EventSubdivision(subdivision_id=event.subdivision_id, name=event.subdivision_name, short_name=event.subdivision_short_name))
    if renamed:
        await resolve_responsibles([event], users_client, force=True)

    from src.services.cat_responsibility import apply_cat_responsibility, event_is_cat, CatDirectoryUnavailable, is_upcoming
    if is_upcoming(event) and event_is_cat(event) and set(changes) & {'responsible_profile_id', 'responsible_name', 'subdivision_id'}:
        if users_client is None:
            raise HTTPException(status_code=503, detail='Не удалось проверить ответственного ЦАТ. Повторите позже.')
        try:
            people = await users_client.department_people(event.unit_ids)
            apply_cat_responsibility(event, people.get('items') or [])
        except (UsersServiceError, CatDirectoryUnavailable) as exc:
            raise HTTPException(status_code=503, detail='Не удалось проверить ответственного ЦАТ. Повторите позже.') from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    if settings.cloud_folders_enabled:
        await resolve_department(event, users_client)
        await ensure_event_folder(event, files_client, enabled=True)
        queue_integration(session,event,kind='news' if 'news_url' in changed else 'sync',
                          actor=context.display_name)

    if "held_on" in changes and changes["held_on"] is not None:
        event_service.mark_held(event, changes["held_on"])
    else:
        event_service.recompute_status(event)

    await session.flush()
    _journal_update(context, event, changed, old_news_url)
    return detail_payload(event, context)


@router.post("/{event_id}/hold")
async def hold_event(
    event_id: int,
    body: HoldIn,
    session: AsyncSession = Depends(get_db_session),
    files_client=Depends(get_files_client),
    settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """«Провести»: фактическая дата и, если облако включено, папка в нём.

    Папка создаётся здесь, а не при первой загрузке файла: заведующий должен
    увидеть, куда класть документы, ещё до того, как начнёт их класть. Пока
    документы хранятся в S3 (EVENTS_CLOUD_FOLDERS_ENABLED=false), папки нет.
    """
    event = await _load(session, event_id, context, manage=True)
    if event.status == STATUS_CANCELLED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Мероприятие отменено. Сначала верните его в работу.",
        )

    from src.services.historical_source_details import HistoricalSourceMetadataError
    try:
        event_service.mark_held(event, body.held_on)
    except HistoricalSourceMetadataError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    # Идентификатор нужен для имени папки, поэтому сначала запись, потом облако.
    await session.flush()

    await ensure_event_folder(event, files_client, enabled=settings.cloud_folders_enabled)
    await session.flush()

    _journal(
        context,
        event,
        "event_hold",
        f"Мероприятие «{event.title}» проведено {body.held_on.isoformat()}",
    )
    return detail_payload(event, context)


@router.post("/{event_id}/cancel")
async def cancel_event(
    event_id: int,
    body: CancelIn,
    session: AsyncSession = Depends(get_db_session),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    event = await _load(session, event_id, context, manage=True)
    event_service.cancel(event, body.reason)
    await session.flush()
    _journal(
        context,
        event,
        "event_cancel",
        f"Мероприятие «{event.title}» отменено: {body.reason or 'без причины'}",
    )
    return detail_payload(event, context)


@router.post("/{event_id}/restore")
async def restore_event(
    event_id: int,
    session: AsyncSession = Depends(get_db_session),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    event = await _load(session, event_id, context, manage=True)
    event_service.restore(event)
    await session.flush()
    _journal(context, event, "event_restore", f"Мероприятие «{event.title}» возвращено в работу")
    return detail_payload(event, context)


@router.post("/{event_id}/review")
async def review_event(
    event_id: int,
    body: ReviewIn,
    session: AsyncSession = Depends(get_db_session),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """Приёмка дирекцией: принять или вернуть на доработку."""
    require_review(context)
    event = await _load(session, event_id, context, lock=True)

    if event.review_status != REVIEW_PENDING and body.accepted:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Принять можно только мероприятие, собравшее все документы",
        )
    if not body.accepted and not body.comment.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Укажите, что именно нужно доработать",
        )

    if body.accepted:
        event_service.accept(
            event, profile_id=context.actor_id, name=context.display_name
        )
        from src.services.curator_reports import queue_curator_reports
        queue_curator_reports(session, event)
        # The committed outbox handles PDF-backed draft retirement and delivery.
        # Ordinary signed-document cleanup remains unchanged.
        queue_integration(session, event, kind="review_accepted", actor=context.display_name,
            cleanup_templates=True)
        summary = f"Мероприятие «{event.title}» принято"
    else:
        event_service.send_to_rework(
            event,
            profile_id=context.actor_id,
            name=context.display_name,
            comment=body.comment,
        )
        summary = f"Мероприятие «{event.title}» возвращено на доработку"

    await session.flush()
    _journal(context, event, "event_review", summary)
    return detail_payload(event, context)


@router.delete("/{event_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_event(
    event_id: int,
    session: AsyncSession = Depends(get_db_session),
    files_client=Depends(get_files_client),
    context: EventsContext = Depends(require_section_access),
) -> None:
    """Удаляет отменённое мероприятие вместе с его облачной папкой и файлами."""
    require_plan_manage(context)
    event = await _load(session, event_id, context, lock=True)
    if event.status != STATUS_CANCELLED:
        raise HTTPException(status_code=409, detail="Сначала отмените мероприятие")
    folder = event.cloud_folder_path
    if folder and await session.scalar(select(Event.id).where(
        Event.cloud_folder_path == folder, Event.id != event.id).limit(1)):
        raise HTTPException(status_code=409, detail="Папка связана с другим мероприятием; удаление остановлено")
    file_ids = [d.file_id for d in event.documents if d.file_id]
    file_ids += [int(v["file_id"]) for v in json.loads(event.templates_json or "{}").values() if v.get("file_id")]
    file_ids = sorted(set(file_ids))
    if file_ids and await session.scalar(select(EventDocument.id).where(
        EventDocument.file_id.in_(file_ids), EventDocument.event_id != event.id).limit(1)):
        raise HTTPException(status_code=409, detail="Документ используется другим мероприятием; удаление остановлено")
    try:
        if files_client is None:
            raise FilesServiceError('Файловый сервис недоступен')
        await files_client.delete_event_assets(folder, file_ids)
    except FilesServiceError as exc:
        raise HTTPException(status_code=502, detail="Не удалось удалить папку и файлы в облаке. Мероприятие сохранено; повторите удаление.") from exc
    title = event.title
    await session.execute(delete(EventIntegrationJob).where(EventIntegrationJob.event_id == event.id))
    await EventRepository(session).delete(event)
    await session.flush()
    await session.commit()
    get_app_logger().action(
        actor_type="user",
        actor_id=context.actor_id,
        actor_name=context.actor_name,
        action="event_delete",
        entity_type="event",
        entity_id=event_id,
        summary=f"Удалено мероприятие «{title}»",
        details_json={"event_id": event_id, "title": title, "cloud_folder_path":folder, "files_deleted":len(file_ids)},
    )


class ReportingSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    curator_reporting_enabled: StrictBool
    expected_version: StrictInt = Field(ge=0)


@router.patch('/{event_id}/reporting-settings')
async def update_reporting_settings(event_id: int, body: ReportingSettingsIn,
    session: AsyncSession = Depends(get_db_session),
    context: EventsContext = Depends(require_section_access)):
    require_review(context)
    from src.services.event_reporting import reporting_lock, change_reporting
    if not await reporting_lock(session, event_id):
        raise HTTPException(409, 'Подтверждение сейчас формируется. Повторите изменение через несколько секунд')
    event = await _load(session, event_id, context, lock=True)
    changed = change_reporting(event, body.curator_reporting_enabled, body.expected_version, context.actor_id)
    if changed and body.curator_reporting_enabled and event.review_status == 'accepted':
        from src.services.curator_reports import queue_curator_reports
        queue_curator_reports(session, event)
    await session.flush()
    if changed:
        _journal(context, event, 'event_reporting_settings', 'Настройка включения мероприятия в отчёты кураторов изменена')
    return detail_payload(event, context)


class ParticipationPointsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    points: StrictInt | None = Field(default=None, ge=0, le=1000)
    expected_version: str = Field(pattern=r'^[a-f0-9]{64}$')


async def _participation_points_request(event, context, method, body=None):
    import httpx
    settings = get_settings()
    headers = {'X-Internal-Token': settings.internal_service_token}
    payload = None
    if body is not None:
        payload = {'points': body.points, 'expected_version': body.expected_version,
            'title': event.title, 'held_on': event.held_on.isoformat() if event.held_on else None,
            'actor_id': context.actor_id, 'actor_name': context.display_name}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.request(method, settings.proactive_service_url.rstrip('/')+
                '/internal/events/'+str(event.id)+'/review-points', headers=headers, json=payload)
        if response.status_code in (409,422):
            raise HTTPException(response.status_code, response.json().get('detail','Тариф требует проверки'))
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise ValueError('Invalid tariff payload')
        return result
    except (httpx.HTTPError,ValueError,TypeError) as exc:
        raise HTTPException(503,'Тариф мероприятия временно недоступен. Повторите позже') from exc


@router.get('/{event_id}/participation-points')
async def get_participation_points(event_id: int,
    session: AsyncSession = Depends(get_readonly_session),
    context: EventsContext = Depends(require_section_access)):
    require_review(context)
    event = await _load(session, event_id, context)
    return await _participation_points_request(event, context, 'GET')


@router.put('/{event_id}/participation-points')
async def set_participation_points(event_id: int, body: ParticipationPointsIn,
    session: AsyncSession = Depends(get_readonly_session),
    context: EventsContext = Depends(require_section_access)):
    require_review(context)
    event = await _load(session, event_id, context)
    return await _participation_points_request(event, context, 'PUT', body)
