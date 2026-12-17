"""CAT organizing staff are distinct from the department's signing head."""
from copy import deepcopy


class CatDirectoryUnavailable(RuntimeError):
    pass


def is_upcoming(event):
    return getattr(event, 'held_on', None) is None and getattr(event, 'status', None) in (None, 'planned')


def is_cat(department):
    return (department.get('short_name') or '').strip().upper() == 'ЦАТ' or \
        'цифровых и аддитивных технологий' in (department.get('name') or '').casefold()


def event_is_cat(event):
    return is_cat({'name': event.subdivision_name,
        'short_name': getattr(event, 'subdivision_short_name', '')}) or any(
        is_cat({'name': r.name, 'short_name': r.short_name}) for r in getattr(event, 'subdivisions', []))


def select_organizer(event, department):
    candidates = {p['profile_id']: p for p in department.get('organizer_candidates', [])}
    head_id = (department.get('head') or {}).get('profile_id')
    candidates.pop(head_id, None)
    row = next((r for r in getattr(event, 'subdivisions', [])
        if r.subdivision_id == department['subdivision_id']), None)
    # An existing organizer for this particular event is stronger than a default.
    ids = [getattr(event, 'responsible_profile_id', None)]
    if row:
        ids += [row.accompanying_profile_id, row.education_profile_id]
    for pid in ids:
        if pid in candidates:
            return candidates[pid]
    fallback = department.get('event_responsible') or department.get('accompanying')
    return fallback if fallback and fallback.get('profile_id') in candidates else None


def validate_cat_departments(event, departments):
    expected = {r.subdivision_id for r in getattr(event, 'subdivisions', [])
        if is_cat({'name': r.name, 'short_name': r.short_name})}
    if is_cat({'name': event.subdivision_name, 'short_name': getattr(event, 'subdivision_short_name', '')}):
        expected.add(event.subdivision_id)
    confirmed = {d['subdivision_id'] for d in departments if is_cat(d)}
    if expected - confirmed:
        raise CatDirectoryUnavailable('Справочник не подтвердил ответственных ЦАТ. Повторите позже.')


def apply_cat_responsibility(event, departments):
    if not is_upcoming(event):
        return False
    validate_cat_departments(event, departments)
    changed = False
    for department in departments:
        if not is_cat(department):
            continue
        head = department.get('head') or {}
        head_id = head.get('profile_id')
        organizer = select_organizer(event, department)
        head_is_responsible = (head_id is not None and event.responsible_profile_id == head_id) or (
            bool(head.get('full_name')) and (event.responsible_name or '').strip() == head['full_name'].strip())
        needs_default = event.subdivision_id == department['subdivision_id'] and not event.responsible_profile_id
        candidates = {p['profile_id']: p for p in department.get('organizer_candidates', [])}
        if (event.subdivision_id == department['subdivision_id'] and event.responsible_profile_id is not None
            and not head_is_responsible and event.responsible_profile_id not in candidates):
            raise ValueError('Ответственный ЦАТ должен быть действующим сотрудником этой кафедры')
        if head_is_responsible or needs_default:
            if organizer is None:
                raise ValueError('Для ЦАТ не найден другой ответственный: назначьте сотрудника или куратора кафедры')
            event.responsible_profile_id = organizer['profile_id']
            event.responsible_name = organizer['full_name']
            changed = True
        elif event.responsible_profile_id in candidates and not (event.responsible_name or '').strip():
            event.responsible_name = candidates[event.responsible_profile_id]['full_name']
            changed = True
        for row in getattr(event, 'subdivisions', []):
            if row.subdivision_id != department['subdivision_id'] or organizer is None:
                continue
            for field in ('education_profile_id', 'accompanying_profile_id'):
                if getattr(row, field) is None or getattr(row, field) == head_id:
                    setattr(row, field, organizer['profile_id'])
                    changed = True
    return changed


def template_departments(event, departments):
    if not is_upcoming(event):
        return deepcopy(departments)
    validate_cat_departments(event, departments)
    result = deepcopy(departments)
    for department in result:
        if is_cat(department):
            department['accompanying'] = select_organizer(event, department)
            if department['accompanying'] is None:
                raise ValueError('Для ЦАТ не найден другой ответственный: назначьте сотрудника или куратора кафедры')
    return result
