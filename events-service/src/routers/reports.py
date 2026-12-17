from __future__ import annotations

import logging
from calendar import monthrange
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.authorization import EventsContext, require_reports
from src.config import Settings, get_settings
from src.dependencies import get_readonly_session, get_users_client, require_section_access
from src.repositories.event_repository import EventQuery, EventRepository
from src.services import exports, reports
from src.services.academic_year import current_academic_year
from src.services.monthly_report import build_monthly
from src.services.participant_reconcile import reconcile_participants

logger = logging.getLogger(__name__)

router = APIRouter(tags=["reports"])


async def department_groups(events, users_client):
    from src.services.participant_group_override import effective_group
    recorded = [effective_group(p) for e in events for p in e.participants]
    ids = {g['id'] for g in recorded if type(g['id']) is int and g['id'] > 0}
    groups = await users_client.event_group_departments(sorted(ids))
    if any(g['id'] is None and g['title'].strip() for g in recorded):
        catalog = await users_client.event_student_directory("catalog")
        known = {g['id'] for g in groups}
        groups.extend(g for g in catalog.get('groups', []) if g['id'] not in known)
    return groups


async def refresh_report_participants(events,users_client):
    """Use current directory names/groups; retain every unresolved source row."""
    for event in events:
        if not event.participants:
            continue
        result=await reconcile_participants(event,users_client)
        if not result['available']:
            raise HTTPException(status_code=503,detail='Общая база участников недоступна. Повторите формирование отчёта.')


@router.post('/reports/monthly-export')
async def monthly_export(
    year: int = Query(ge=2000,le=2100), month: int = Query(ge=1,le=12),
    end_year: int | None = Query(default=None, ge=2000, le=2100),
    end_month: int | None = Query(default=None, ge=1, le=12),
    unique_only: bool = Query(default=False),
    session: AsyncSession = Depends(get_readonly_session),
    context: EventsContext = Depends(require_section_access),
    settings: Settings = Depends(get_settings),
    users_client=Depends(get_users_client),
):
    require_reports(context)
    start, end = monthly_report_period(year, month, end_year=end_year, end_month=end_month)
    events=await EventRepository(session).list_all(EventQuery(scope=context.view_scope,
        actor_id=context.actor_id,subdivision_ids=context.subdivision_ids,
        review_status='accepted',held_from=start,held_to=end))
    from src.services.official_report_completeness import partition_complete_events, excluded_participants
    # Official export uses source snapshots plus event-local group corrections.
    # Directory reconciliation must not silently substitute current enrollment.
    events,excluded=partition_complete_events(events)
    omitted_people=excluded_participants(events)
    content,count=build_monthly(events, unique_only=unique_only)
    period = f'{year}_{month:02d}'
    if (end.year, end.month) != (year, month):
        period += f'_{end.year}_{end.month:02d}'
    suffix = '_уникальные' if unique_only else ''
    result=exports.export_payload(report='monthly',file_name=f'Отчётная_форма_ИРИП_{period}{suffix}.xlsx',content=content)
    result.update({'unique_only':unique_only,'events_count':len(events),'participant_rows':count,'year':year,'month':month,
                   'end_year':end.year,'end_month':end.month,
                   'period_start':start.isoformat(),'period_end':end.isoformat(),
                   'excluded_count':len(excluded),'excluded_events':excluded,
                   'excluded_participant_count':len(omitted_people),'excluded_participants':omitted_people})
    return result


def monthly_report_period(year: int, month: int, *, end_year: int | None = None,
                          end_month: int | None = None) -> tuple[date, date]:
    """Inclusive calendar months, preserving the historical single-month request."""
    if (end_year is None) != (end_month is None):
        raise HTTPException(status_code=422, detail='Укажите год и месяц окончания периода вместе')
    last_year = year if end_year is None else end_year
    last_month = month if end_month is None else end_month
    start = date(year, month, 1)
    end = date(last_year, last_month, monthrange(last_year, last_month)[1])
    if end < start:
        raise HTTPException(status_code=422, detail='Окончание периода не может быть раньше начала')
    return start, end


def _query(
    context: EventsContext,
    *,
    academic_year: str,
    subdivision_id: int | None = None,
    activity_projection: bool = True,
) -> EventQuery:
    return EventQuery(
        scope=context.view_scope,
        actor_id=context.actor_id,
        subdivision_ids=context.subdivision_ids,
        academic_year=academic_year,
        subdivision_id=subdivision_id,
        activity_projection=activity_projection,
        limit=100000,
    )


async def _events(
    session: AsyncSession,
    context: EventsContext,
    *,
    academic_year: str,
    subdivision_id: int | None = None,
    activity_projection: bool = True,
):
    repository = EventRepository(session)
    return await repository.list_all(
        _query(context, academic_year=academic_year, subdivision_id=subdivision_id, activity_projection=activity_projection)
    )


def _year(value: str) -> str:
    return value.strip() or current_academic_year()


# --------------------------------------------------------------------------
# Сводка и статистика
#
# Сводка кафедры доступна её руководству: это те же мероприятия, что оно и так
# видит, только посчитанные. Институт целиком требует отдельного права.
# --------------------------------------------------------------------------


@router.get("/stats/overview")
async def stats_overview(
    academic_year: str = Query(default=""),
    subdivision_id: int | None = Query(default=None),
    session: AsyncSession = Depends(get_readonly_session),
    settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    year = _year(academic_year)
    events = await _events(
        session, context, academic_year=year, subdivision_id=subdivision_id
    )
    payload = reports.overview(
        events, today=date.today(), grace_days=settings.document_grace_days
    )
    payload["academic_year"] = year
    payload["scope"] = context.view_scope
    return payload


@router.get("/stats/subdivisions")
async def stats_subdivisions(
    users_client=Depends(get_users_client),
    academic_year: str = Query(default=""),
    session: AsyncSession = Depends(get_readonly_session),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    require_reports(context)
    year = _year(academic_year)
    events = await _events(session, context, academic_year=year)
    groups = await department_groups(events, users_client)
    payload = reports.subdivision_stats(events, groups)
    payload["academic_year"] = year
    return payload


@router.get("/stats/breakdown")
async def stats_breakdown(
    by: str = Query(default="direction", pattern="^(direction|level)$"),
    academic_year: str = Query(default=""),
    subdivision_id: int | None = Query(default=None),
    session: AsyncSession = Depends(get_readonly_session),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    year = _year(academic_year)
    events = await _events(
        session, context, academic_year=year, subdivision_id=subdivision_id
    )
    payload = reports.breakdown(events, by)
    payload["by"] = by
    payload["academic_year"] = year
    return payload


@router.get("/stats/completeness")
async def stats_completeness(
    academic_year: str = Query(default=""),
    subdivision_id: int | None = Query(default=None),
    session: AsyncSession = Depends(get_readonly_session),
    settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """Мониторинг «кто не сдал».

    Доступен и заведующему: по своей кафедре это его же список дел, и прятать
    его за правом дирекции значило бы заставлять человека искать долги глазами.
    """
    year = _year(academic_year)
    events = await _events(
        session, context, academic_year=year, subdivision_id=subdivision_id
    )
    payload = reports.completeness(
        events, today=date.today(), grace_days=settings.document_grace_days
    )
    payload["academic_year"] = year
    return payload


# --------------------------------------------------------------------------
# Отчёты института
# --------------------------------------------------------------------------


@router.get("/reports/participation")
async def report_participation(
    academic_year: str = Query(default=""),
    subdivision_id: int | None = Query(default=None),
    session: AsyncSession = Depends(get_readonly_session),
    context: EventsContext = Depends(require_section_access),
    users_client=Depends(get_users_client),
) -> dict:
    """ФИО · Группа · Мероприятие · Дата · Новость · Ссылка на СЗ · №СЗ · Подпись."""
    require_reports(context)
    year = _year(academic_year)
    events = await _events(
        session, context, academic_year=year, subdivision_id=subdivision_id
    )
    await refresh_report_participants(events,users_client)
    rows = reports.participation_rows(events)
    return {
        "academic_year": year,
        "total": len(rows),
        "unresolved": sum(1 for row in rows if not row["resolved"]),
        "items": rows,
    }


@router.get("/reports/students")
async def report_students(
    academic_year: str = Query(default=""),
    subdivision_id: int | None = Query(default=None),
    session: AsyncSession = Depends(get_readonly_session),
    context: EventsContext = Depends(require_section_access),
    users_client=Depends(get_users_client),
) -> dict:
    """Уникальные студенты института и сколько мероприятий у каждого."""
    require_reports(context)
    year = _year(academic_year)
    events = await _events(
        session, context, academic_year=year, subdivision_id=subdivision_id
    )
    await refresh_report_participants(events,users_client)
    payload = reports.unique_students(events)
    payload["academic_year"] = year
    return payload


# --------------------------------------------------------------------------
# Выгрузки
# --------------------------------------------------------------------------

EXPORTS = {
    "participation": (
        "Участие",
        exports.PARTICIPATION_COLUMNS,
        lambda events: reports.participation_rows(events),
    ),
    "students": (
        "Студенты",
        exports.STUDENT_COLUMNS,
        lambda events: reports.unique_students(events)["items"],
    ),
    "subdivisions": (
        "Кафедры",
        exports.SUBDIVISION_COLUMNS,
        lambda events: reports.subdivision_stats(events)["items"],
    ),
    "events": (
        "Мероприятия",
        exports.EVENT_COLUMNS,
        lambda events: reports.events_table(events),
    ),
}


@router.post("/exports/{report}")
async def export_report(
    report: str,
    academic_year: str = Query(default=""),
    subdivision_id: int | None = Query(default=None),
    session: AsyncSession = Depends(get_readonly_session),
    context: EventsContext = Depends(require_section_access),
    users_client=Depends(get_users_client),
) -> dict:
    """Выгружает отчёт в XLSX.

    Возвращается base64 в JSON — тем же способом, что и выгрузки приёмной
    кампании: фронтенд уже показывает отчёт на экране, а кнопка лишь сохраняет
    то же самое файлом.
    """
    if report not in EXPORTS:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Неизвестный отчёт"
        )
    require_reports(context)

    title, columns, builder = EXPORTS[report]
    year = _year(academic_year)
    events = await _events(
        session, context, academic_year=year, subdivision_id=subdivision_id,
        activity_projection=report != "events"
    )
    if report in ('participation','students'):
        await refresh_report_participants(events,users_client)
    if report == "subdivisions":
        groups = await department_groups(events, users_client)
        rows = reports.subdivision_stats(events, groups)["items"]
    else:
        rows = builder(events)
    content = exports.build_workbook([(title, columns, rows)])
    return exports.export_payload(
        report=report,
        file_name=f"{report}-{year.replace('/', '-')}.xlsx",
        content=content,
        academic_year=year,
    )
