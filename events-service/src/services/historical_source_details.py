"""Read-only, source-bound additions for reviewed historical imports.

No public editable event field activates these extensions. The reviewed import
writer owns the anchor and metadata; ordinary and legacy events keep defaults.
held_on remains the first-date index, not a claim that all dates equal it.
"""
from __future__ import annotations
from datetime import date
import json
import re

DATES_KEY = 'historical_actual_dates_v1'
STAFF_KEY = 'historical_accompanying_staff_v1'
BINDING_KEY = 'historical_general_import_v1'


class HistoricalSourceMetadataError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise HistoricalSourceMetadataError(message)


def metadata(event):
    try:
        value = json.loads(getattr(event, 'templates_json', '') or '{}')
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def trusted_binding(event):
    value = metadata(event)
    binding = value.get(BINDING_KEY)
    if not isinstance(binding, dict):
        return None
    _require(binding.get('canonical_event_id') == event.id and type(binding.get('canonical_event_id')) is int,
             'Исторические сведения относятся к другому мероприятию')
    _require(binding.get('explicit_source_verified') is True and _sha(binding.get('source_fingerprint')),
             'Источник исторических сведений не подтверждён')
    sources = binding.get('source_sha256s')
    _require(isinstance(sources, list) and bool(sources) and all(_sha(item) for item in sources),
             'Не сохранены контрольные суммы исторических источников')
    return binding


def _marker(event, key, schema):
    value = metadata(event)
    marker = value.get(key)
    if marker is None:
        return None
    binding = trusted_binding(event)
    # Unanchored old/user metadata cannot enable an import-specific template.
    if binding is None:
        return None
    _require(isinstance(marker, dict) and marker.get('schema') == schema
             and marker.get('source_fingerprint') == binding['source_fingerprint'],
             'Историческое поле не связано с подтверждённым источником')
    return marker


def actual_dates(event):
    value = _marker(event, DATES_KEY, 'historical-actual-dates-v1')
    if value is None:
        return None
    dates = value.get('dates')
    _require(isinstance(dates, list) and 1 <= len(dates) <= 366
             and all(isinstance(item, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', item) for item in dates),
             'Фактические даты исторического мероприятия не заполнены')
    try:
        parsed = [date.fromisoformat(item) for item in dates]
    except ValueError as exc:
        raise HistoricalSourceMetadataError('Неверная фактическая дата исторического мероприятия') from exc
    _require(dates == sorted(set(dates)), 'Фактические даты должны быть уникальными и упорядоченными')
    kind = value.get('kind')
    _require((kind == 'single' and len(dates) == 1) or (kind == 'range' and len(dates) == 2)
             or (kind == 'disjoint' and len(dates) >= 2), 'Не определён вид фактических дат')
    _require(value.get('held_on_index') == dates[0] and value.get('first_actual_date_index') is True,
             'Дата-индекс не совпадает с первой фактической датой')
    held = getattr(event, 'held_on', None)
    _require(held is None or held == parsed[0], 'Дата проведения не совпадает с историческими источниками')
    _require(isinstance(value.get('proof'), dict) and bool(value['proof'])
             and isinstance(value.get('source_literal'), str) and bool(value['source_literal'].strip()),
             'Не сохранено документальное основание фактических дат')
    return {key: value[key] for key in ('schema', 'kind', 'dates', 'held_on_index', 'first_actual_date_index', 'source_literal', 'proof', 'source_fingerprint')}


def dates_text(value):
    dates = [date.fromisoformat(item).strftime('%d.%m.%Y') for item in value['dates']]
    if value['kind'] == 'range':
        return 'с ' + dates[0] + ' по ' + dates[1]
    if len(dates) == 1:
        return dates[0]
    return ', '.join(dates[:-1]) + ' и ' + dates[-1]


def accompanying_staff(event):
    value = _marker(event, STAFF_KEY, 'historical-accompanying-staff-v1')
    if value is None:
        return None
    _require(value.get('explicit_source_verified') is True, 'Сопровождающие не подтверждены историческим источником')
    entries = value.get('entries')
    _require(isinstance(entries, list) and len(entries) <= 100, 'Неверный список исторических сопровождающих')
    unit_ids = set(getattr(event, 'unit_ids', []) or [])
    result = []; seen = set()
    for item in entries:
        _require(isinstance(item, dict) and type(item.get('profile_id')) is int and item['profile_id'] > 0
                 and type(item.get('subdivision_id')) is int and item['subdivision_id'] in unit_ids,
                 'Сопровождающий не относится к кафедре исторического мероприятия')
        _require(isinstance(item.get('full_name'), str) and len(item['full_name'].split()) >= 2
                 and isinstance(item.get('source_proof'), dict) and bool(item['source_proof']),
                 'Не сохранено ФИО или основание исторического сопровождающего')
        key = (item['subdivision_id'], item['profile_id'])
        _require(key not in seen, 'Повтор исторического сопровождающего')
        seen.add(key)
        result.append({'profile_id': item['profile_id'], 'full_name': item['full_name'],
                       'position': item.get('position') or '', 'subdivision_id': item['subdivision_id'],
                       'subdivision_name': item.get('subdivision_name') or '', 'source': 'historical_source',
                       'needs_review': False, 'source_proof': item['source_proof']})
    return result
