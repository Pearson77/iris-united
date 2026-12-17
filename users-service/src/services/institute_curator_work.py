"""Bounded read-only institute activity. It grants no editing/contact permission."""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo
from decimal import Decimal, ROUND_HALF_UP
from functools import cmp_to_key, lru_cache
import re
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator
from typing import Annotated, Literal
from sqlalchemy import exists, func, select

from src.config import get_settings
from src.db.models import SUBDIVISION_DEPARTMENT_TYPES
from src.db.models import (CuratorGroup, Direction, Profile, ProfileAlias, ProfileRole, ProfileSubdivision,
                           Role, StaffAppointment, StudyGroup, Subdivision)
from src.services.event_student_directory import _statement

MAX_GROUPS = 500
MAX_ACTIVITY_ROWS = 50000
MAX_CURATOR_LINKS = 5000
MAX_TABLE_ROWS = 100000
LEVELS = {'university': 'университетский', 'regional': 'региональный',
          'national': 'всероссийский', 'international': 'международный', '': 'Не указан'}
ALLOWED_ROLES = frozenset({'department_head', 'deputy_department_head',
                          'director', 'deputy_director', 'academic_office', 'academic_office_head'})
PositiveID = Annotated[StrictInt, Field(gt=0)]
CourseID = Annotated[str, Field(pattern=r'^(bachelor|specialist|master|postgraduate):([1-9]|10)$')]


def academic_year_for(day: date) -> str:
    year=day.year if day.month>=9 else day.year-1
    return f'{year}/{year+1}'


def current_academic_year() -> str:
    return academic_year_for(datetime.now(ZoneInfo('Europe/Moscow')).date())


class CuratorWorkQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    academic_year: str = Field(default_factory=current_academic_year, pattern=r'^\d{4}/\d{4}$')
    search: str = Field(default='', max_length=200)
    date_from: date | None = None
    date_to: date | None = None
    event_types: list[Literal['Мероприятие']] = Field(default_factory=list, max_length=10)
    levels: list[Literal['university', 'regional', 'national', 'international', '']] = Field(default_factory=list, max_length=5)
    department_ids: list[PositiveID] = Field(default_factory=list, max_length=100)
    curator_ids: list[PositiveID] = Field(default_factory=list, max_length=500)
    group_ids: list[PositiveID] = Field(default_factory=list, max_length=500)
    courses: list[CourseID] = Field(default_factory=list, max_length=30)
    sort: Literal['date', 'title', 'event_type', 'level', 'group', 'curator',
                  'department', 'participant_count', 'participation_percent'] = 'date'
    order: Literal['asc', 'desc'] = 'desc'
    page: int = Field(default=1, ge=1, le=100000)
    page_size: int = Field(default=50, ge=1, le=100)

    @model_validator(mode='after')
    def ordered_dates(self):
        start,end=map(int,self.academic_year.split('/'))
        if not 1900<=start<2200 or end!=start+1:
            raise ValueError('Укажите последовательный учебный год, например2026/2027')
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError('Дата окончания не может быть раньше даты начала')
        return self


class CuratorWorkCard(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['event', 'group', 'curator', 'department']
    id: PositiveID
    event_id: PositiveID
    group_id: PositiveID
    curator_id: PositiveID | None = None


def norm(value):
    return ' '.join(str(value or '').casefold().replace('ё', 'е').split())


def educational_work_position(value):
    """Require a literal responsibility/duty, not an arbitrary mention of work."""
    value = norm(value)
    return bool(re.search(r'\bвоспитательн[а-я]*\s+работ[а-я]*\b', value)
                and re.match(r'^(?:ответственн[а-я]*\b|заместител[а-я]*\b|зам\.?\s)', value))


async def allowed(session, context):
    if not context.is_active or not context.profile_id:
        return False
    active = await session.scalar(select(Profile.is_active).where(Profile.id == context.profile_id))
    if active is not True:
        return False
    if context.is_system_admin:
        return True
    roles = set(await session.scalars(select(Role.code).join(ProfileRole, ProfileRole.role_id == Role.id)
                                     .where(ProfileRole.profile_id == context.profile_id)))
    if roles & ALLOWED_ROLES:
        return True
    # Manual appointments are already authoritative for the existing department
    # people resolver; an HR title such as "Доцент" does not revoke these duties.
    if await session.scalar(select(Subdivision.id).where(Subdivision.type.in_(SUBDIVISION_DEPARTMENT_TYPES),
            Subdivision.head_profile_id == context.profile_id).limit(1)):
        return True
    if roles & {'educational_work_responsible', 'academic_acting_department_head'}:
        units = (await session.execute(select(Subdivision.id, Subdivision.head_profile_id)
            .join(ProfileSubdivision, ProfileSubdivision.subdivision_id == Subdivision.id)
            .where(ProfileSubdivision.profile_id == context.profile_id,
                   Subdivision.type.in_(SUBDIVISION_DEPARTMENT_TYPES)))).all()
        if units and 'educational_work_responsible' in roles:
            return True
        if len(units) == 1 and units[0].head_profile_id is None and 'academic_acting_department_head' in roles:
            return True
    positions = await session.scalars(select(StaffAppointment.position)
        .join(Subdivision, Subdivision.id == StaffAppointment.subdivision_id)
        .where(StaffAppointment.profile_id == context.profile_id, Subdivision.type.in_(SUBDIVISION_DEPARTMENT_TYPES)))
    return any(educational_work_position(p) for p in positions)


async def require_access(session, context):
    if not await allowed(session, context):
        raise HTTPException(status_code=403, detail='Работа кураторов института доступна руководству кафедр и администрации ИРИП')


async def directory(session):
    department_id = func.coalesce(StudyGroup.subdivision_id, Direction.subdivision_id)
    groups = (await session.execute(select(StudyGroup.id, StudyGroup.title, StudyGroup.education_level, StudyGroup.course,
        Subdivision.id.label('department_id'), Subdivision.name.label('department_name'),
        Subdivision.short_name.label('department_short_name'))
        .join(Direction, Direction.id == StudyGroup.direction_id)
        .outerjoin(Subdivision, Subdivision.id == department_id)
        .order_by(StudyGroup.id).limit(MAX_GROUPS + 1))).mappings().all()
    if len(groups) > MAX_GROUPS:
        raise HTTPException(status_code=503, detail='Число учебных групп превышает безопасный предел отчёта. Обратитесь к администратору.')
    ids = [g['id'] for g in groups]
    if not ids:
        return {}, {}
    is_teacher_curator = exists(select(ProfileRole.profile_id).join(Role, Role.id == ProfileRole.role_id)
        .where(ProfileRole.profile_id == Profile.id, Role.code == 'curator'))
    curators = (await session.execute(select(CuratorGroup.study_group_id, Profile.id, Profile.full_name)
        .join(Profile, Profile.id == CuratorGroup.profile_id)
        .where(CuratorGroup.study_group_id.in_(ids), Profile.is_active.is_(True), is_teacher_curator,
               ~exists(select(ProfileAlias.profile_id).where(ProfileAlias.profile_id == Profile.id)))
        .order_by(Profile.id, CuratorGroup.study_group_id).limit(MAX_CURATOR_LINKS + 1))).mappings().all()
    if len(curators) > MAX_CURATOR_LINKS:
        raise HTTPException(status_code=503, detail='Число связей кураторов превышает безопасный предел отчёта')
    base = _statement([]).subquery()
    totals = dict((await session.execute(select(base.c.study_group_id, func.count(func.distinct(base.c.profile_id)))
        .where(base.c.study_group_id.in_(ids)).group_by(base.c.study_group_id))).all())
    result = {g['id']: {**g, 'total': totals.get(g['id'], 0), 'curators': []} for g in groups}
    people = {}
    for row in curators:
        people[row['id']] = row['full_name']
        result[row['study_group_id']]['curators'].append(row['id'])
    return result, people


async def fetch_activity(group_ids):
    if not group_ids:
        return []
    settings = get_settings()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(5.0, connect=1.0), verify=_tls_context()) as client:
            response = await client.post(settings.events_service_internal_url.rstrip('/') + '/internal/group-activity',
                headers={'X-Internal-Token': settings.internal_service_token}, json={'group_ids': group_ids})
            response.raise_for_status()
            if len(response.content) > 20_000_000:
                raise ValueError('Activity response too large')
            value = response.json()
            rows = value['items']
            if not isinstance(rows, list) or len(rows) > MAX_ACTIVITY_ROWS:
                raise ValueError('Invalid activity row count')
            return rows
    except (httpx.HTTPError, ValueError, KeyError, TypeError, OSError) as exc:
        raise HTTPException(status_code=503, detail='Сведения о мероприятиях временно недоступны. Повторите позже.') from exc


@lru_cache(maxsize=1)
def _tls_context():
    """Reuse immutable CA configuration, never responses, cookies or user data.

    HTTPX's public factory retains its SSL_CERT_FILE/SSL_CERT_DIR and certifi
    semantics, hostname checks and CERT_REQUIRED. Lazy creation keeps bad CA
    configuration in the existing upstream-error path instead of failing app
    startup. CA configuration is process configuration, refreshed on restart.
    """
    return httpx.create_ssl_context(verify=True, trust_env=True)


def natural(value):
    return tuple((1, int(p)) if p.isdigit() else (0, p)
                 for p in re.split(r'(\d+)', norm(value)) if p)


def context_url(kind, target, event, group, curator):
    if target is None:return None
    query = {'event_id': event, 'group_id': group}
    if curator is not None:query['curator_id'] = curator
    return f'/events/reports/curator-work/{kind}/{target}?' + urlencode(query)


def row_url(kind, target, event, group, curator, context=None):
    """Use full cards only when their existing global read policy already allows.

    The institute report itself does not grant access to a full profile, contacts,
    documents or editing. Department-only actors retain the scoped work card.
    """
    if target is None:return None
    resource = {'event': 'events', 'group': 'structure.groups', 'curator': 'profiles',
                'department': 'structure.subdivisions'}[kind]
    if context is not None and context.is_active and (context.is_system_admin or context.is_global(resource, 'view')):
        return {'event': f'/events/{target}?from_group={group}',
                'group': f'/structure/groups/{target}', 'curator': f'/structure/employees/{target}',
                'department': f'/structure/subdivisions/{target}'}[kind]
    return context_url(kind, target, event, group, curator)


def sorted_rows(rows, key, order):
    field = {'date': 'date', 'title': 'title', 'event_type': 'event_type', 'level': 'level_title',
             'group': 'group_title', 'curator': 'curator_name', 'department': 'department_short_name',
             'participant_count': 'participant_count', 'participation_percent': 'participation_percent'}[key]
    def compare(a, b):
        left, right = a[field], b[field]
        if key == 'curator':
            if a['curator_id'] is None: left = None
            if b['curator_id'] is None: right = None
        if left is None or right is None:
            result = (left is None) - (right is None)
        else:
            if isinstance(left, str):left = natural(left)
            if isinstance(right, str):right = natural(right)
            result = (left > right) - (left < right)
            if order == 'desc':result = -result
        return result or ((a['event_id'], a['group_id'], a['curator_id'] or 0) > (b['event_id'], b['group_id'], b['curator_id'] or 0)) - ((a['event_id'], a['group_id'], a['curator_id'] or 0) < (b['event_id'], b['group_id'], b['curator_id'] or 0))
    return sorted(rows, key=cmp_to_key(compare))


def facets(groups, people, query, activity):
    from src.services.curator_dashboard import course_key, LEVEL_TITLES
    departments = {g['department_id']: {'id': g['department_id'], 'name': g['department_name'],
                   'short_name': g['department_short_name']} for g in groups.values() if g['department_id']}
    eligible = [g for g in groups.values() if not query.department_ids or g['department_id'] in query.department_ids]
    curator_ids = {c for g in eligible for c in g['curators']}
    eligible_groups = [g for g in eligible if not query.curator_ids or set(g['curators']) & set(query.curator_ids)]
    courses = sorted({(g.get('education_level'), g.get('course')) for g in eligible_groups
                      if g.get('education_level') in LEVEL_TITLES and type(g.get('course')) is int and 1 <= g['course'] <= 10},
                     key=lambda item: (list(LEVEL_TITLES).index(item[0]), item[1]))
    eligible_groups = [g for g in eligible_groups if not query.courses or course_key(g) in query.courses]
    levels = {r.get('level') for r in activity}
    return {'departments': sorted(departments.values(), key=lambda d: (natural(d['short_name'] or d['name']), d['id'])),
        'curators': [{'id': c, 'name': people[c]} for c in sorted(curator_ids, key=lambda c: (natural(people[c]), c))],
        'groups': [{'id': g['id'], 'title': g['title'], 'department_id': g['department_id'], 'curator_ids': g['curators']}
                   for g in sorted(eligible_groups, key=lambda g: (natural(g['title']), g['id']))],
        'courses': [{'code': f'{level}:{course}', 'title': f'{LEVEL_TITLES[level]}: {course} курс'} for level, course in courses],
        'event_types': [{'code': 'Мероприятие', 'title': 'Мероприятие'}] if activity else [],
        'levels': [{'code': code, 'title': title} for code, title in LEVELS.items() if code in levels]}


def projection(groups, people, activity, query, context=None):
    from src.services.curator_dashboard import course_key
    result, seen = [], set()
    for source in activity:
        if not isinstance(source, dict):
            raise HTTPException(status_code=503, detail='Сервис мероприятий вернул некорректный отчёт')
        if type(source.get('group_id')) is not int:
            raise HTTPException(status_code=503, detail='Сервис мероприятий вернул некорректную группу')
        group = groups.get(source.get('group_id'))
        if group is None:
            continue
        try:
            event_id, count = source['event_id'], source['participant_count']
            if type(event_id) is not int or event_id <= 0 or type(count) is not int or count <= 0:
                raise ValueError('Invalid count/identity')
            event_date = date.fromisoformat(source['date'])
            title = source['title']
            if not isinstance(title, str) or not title.strip():raise ValueError('Invalid title')
            if source.get('level') not in LEVELS:raise ValueError('Unknown level')
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(status_code=503, detail='Сервис мероприятий вернул некорректный отчёт') from exc
        key = (event_id, group['id'])
        if key in seen:
            raise HTTPException(status_code=503, detail='Сервис мероприятий вернул повторяющиеся строки')
        seen.add(key)
        if query.academic_year is not None and academic_year_for(event_date)!=query.academic_year:continue
        if (query.date_from and event_date < query.date_from) or (query.date_to and event_date > query.date_to):continue
        if query.search and norm(query.search) not in norm(title):continue
        if query.levels and source['level'] not in query.levels:continue
        if query.department_ids and group['department_id'] not in query.department_ids:continue
        if query.group_ids and group['id'] not in query.group_ids:continue
        if query.courses and course_key(group) not in query.courses:continue
        percent = float((Decimal(count) * 100 / Decimal(group['total'])).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)) if group['total'] else None
        for curator in group['curators'] or [None]:
            if query.curator_ids and curator not in query.curator_ids:continue
            if len(result) >= MAX_TABLE_ROWS:
                raise HTTPException(status_code=503, detail='Отчёт превышает безопасный предел. Уточните период или фильтры.')
            result.append({'id': f'{event_id}:{group["id"]}:{curator or 0}', 'event_id': event_id,
                'title': title, 'date': event_date.isoformat(), 'event_type': 'Мероприятие',
                'level': source['level'], 'level_title': LEVELS[source['level']],
                'group_id': group['id'], 'group_title': group['title'], 'curator_id': curator,
                'curator_name': people[curator] if curator else 'Не назначен',
                'department_id': group['department_id'], 'department_name': group['department_name'] or '',
                'department_short_name': group['department_short_name'] or group['department_name'] or '',
                'participant_count': count, 'group_total': group['total'], 'participation_percent': percent,
                'event_url': row_url('event', event_id, event_id, group['id'], curator, context),
                'group_url': row_url('group', group['id'], event_id, group['id'], curator, context),
                'curator_url': row_url('curator', curator, event_id, group['id'], curator, context),
                'department_url': row_url('department', group['department_id'], event_id, group['id'], curator, context)})
    return result


async def all_matching_work(session, context, query):
    await require_access(session, context)
    groups, people = await directory(session)
    from src.services.authorization_snapshot import authorization_snapshot
    from src.services.access_boundaries import GLOBAL_ROLES
    actor=await authorization_snapshot(session,context.profile_id)
    if not context.is_system_admin and not(set(actor['role_codes'])&GLOBAL_ROLES):
        allowed_units=set(actor['managed_subdivision_ids'])
        groups={gid:g for gid,g in groups.items()if g['department_id']in allowed_units}
        ids={pid for g in groups.values()for pid in g['curators']}
        people={pid:name for pid,name in people.items()if pid in ids}
    activity = await fetch_activity(sorted(groups))
    from src.services.curator_dashboard import work_year_groups
    year_groups = {g['id']: g for g in work_year_groups(list(groups.values()), query.academic_year)}
    rows = sorted_rows(projection(year_groups, people, activity, query, context), query.sort, query.order)
    years={current_academic_year(),query.academic_year}
    year_activity=[]
    for source in activity:
        try:year=academic_year_for(date.fromisoformat(source['date']))
        except (ValueError,KeyError,TypeError):continue  # projection already rejects malformed relevant facts.
        years.add(year)
        if year==query.academic_year:year_activity.append(source)
    return rows, facets(year_groups,people,query,year_activity), sorted(years,reverse=True)


async def query_work(session, context, query):
    rows, choices, years = await all_matching_work(session,context,query)
    start=(query.page-1)*query.page_size
    return {'items':rows[start:start+query.page_size],'total':len(rows),
        'page':query.page,'page_size':query.page_size,'facets':choices,
        'academic_year':query.academic_year,'academic_years':years}


def work_xlsx(rows):
    """All matching authorized rows, same nine columns/order as the visible table."""
    from io import BytesIO
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment
    wb=Workbook();ws=wb.active;ws.title='Кураторская работа'
    ws.append(['Дата','Мероприятие','Тип','Уровень','Группа','Куратор','Кафедра','Участников / всего','Участие, %'])
    for row in rows:
        ws.append([date.fromisoformat(row['date']),row['title'],row['event_type'],row['level_title'],
            row['group_title'],row['curator_name'],row['department_short_name'],
            f"{row['participant_count']} / {row['group_total']}",
            row['participation_percent']/100 if row['participation_percent'] is not None else None])
        index=ws.max_row;ws.cell(index,1).number_format='DD.MM.YYYY';ws.cell(index,9).number_format='0.00%'
        for column in range(2,9):ws.cell(index,column).data_type='s'  # Literal values, never spreadsheet formulas.
        for column,key in [(2,'event_url'),(5,'group_url'),(6,'curator_url'),(7,'department_url')]:
            if row.get(key):
                cell=ws.cell(index,column);cell.hyperlink='https://irip24.ru'+row[key];cell.style='Hyperlink'
    for cell in ws[1]:cell.font=Font(bold=True);cell.alignment=Alignment(wrap_text=True)
    for column,width in {'A':14,'B':65,'C':20,'D':22,'E':20,'F':40,'G':16,'H':24,'I':16}.items():ws.column_dimensions[column].width=width
    ws.freeze_panes='A2';ws.auto_filter.ref=ws.dimensions
    content=BytesIO();wb.save(content);return content.getvalue()


async def export_work(session,context,query):
    import asyncio,base64
    rows,_,_=await all_matching_work(session,context,query)
    content=await asyncio.to_thread(work_xlsx,rows)
    return {'file_name':'Кураторская работа '+query.academic_year.replace('/','-')+'.xlsx','format':'xlsx',
        'content_base64':base64.b64encode(content).decode('ascii'),'rows_total':len(rows),'academic_year':query.academic_year}


async def work_card(session, context, body):
    """Read only a public work entity proven to be part of an actual table row.

    These data do not call or broaden the normal profile/group edit or contacts
    APIs. Knowing an arbitrary ID cannot expose an unrelated employee or group.
    """
    await require_access(session, context)
    groups, people = await directory(session)
    from src.services.authorization_snapshot import authorization_snapshot
    from src.services.access_boundaries import GLOBAL_ROLES
    actor=await authorization_snapshot(session,context.profile_id)
    if not context.is_system_admin and not(set(actor['role_codes'])&GLOBAL_ROLES):
        allowed_units=set(actor['managed_subdivision_ids'])
        groups={gid:g for gid,g in groups.items()if g['department_id']in allowed_units}
        ids={pid for g in groups.values()for pid in g['curators']}
        people={pid:name for pid,name in people.items()if pid in ids}
    activity = await fetch_activity(sorted(groups))
    # Context links remain valid for any historical year; this is not a public all-years query.
    rows = projection(groups, people, activity, CuratorWorkQuery().model_copy(update={'academic_year':None}), context)
    row = next((r for r in rows if r['event_id'] == body.event_id and r['group_id'] == body.group_id
                and r['curator_id'] == body.curator_id), None)
    field = {'event': 'event_id', 'group': 'group_id', 'curator': 'curator_id', 'department': 'department_id'}[body.kind]
    if row is None or row[field] != body.id:
        raise HTTPException(status_code=404, detail='Сведения не связаны с выбранной строкой работы кураторов')
    related = sorted_rows([r for r in rows if r[field] == body.id], 'date', 'desc')
    title = {'event': row['title'], 'group': row['group_title'], 'curator': row['curator_name'],
             'department': row['department_name']}[body.kind]
    percent = 'Нет данных о численности группы' if row['participation_percent'] is None else f'{row["participation_percent"]:g} %'
    facts = [('Дата мероприятия', row['date']), ('Мероприятие', row['title']),
             ('Тип', row['event_type']), ('Уровень', row['level_title']), ('Учебная группа', row['group_title']),
             ('Куратор', row['curator_name']), ('Кафедра', row['department_name']),
             ('Участники / численность группы', f'{row["participant_count"]} / {row["group_total"]}'),
             ('Участие группы', percent)]
    return {'kind': body.kind, 'id': body.id, 'title': title, 'subtitle': 'Работа кураторов института · сведения для просмотра',
            'facts': [{'label': label, 'value': value} for label, value in facts], 'row': row,
            'related_rows': related[:50], 'related_total': len(related)}
