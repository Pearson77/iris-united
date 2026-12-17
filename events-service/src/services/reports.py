"""Отчёты и мониторинги по мероприятиям института.

Главная цифра здесь — «уникальные студенты»: она считается по `profile_id`, а
не по строкам ФИО, и поэтому честна. Всё, что не удалось сопоставить с
профилем, не тонет в общем числе, а показывается отдельно — иначе отчёт
выглядел бы точнее, чем он есть.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Iterable

from src.db.models import (
    DIRECTION_TITLES,
    DOC_MEMO,
    DOC_ORDER,
    DOC_ORDER_DRAFT,
    ORDER_STAGE_DRAFT,
    ORDER_TYPE_TITLES,
    LEVEL_RANK,
    LEVEL_TITLES,
    REVIEW_TITLES,
    STATUS_CANCELLED,
    STATUS_CLOSED,
    STATUS_TITLES,
    Event,
)
from src.api_serialization import document_url
from src.services.event_service import is_overdue, plan_is_overdue
from src.services.memo_participants import contribution
from src.services.participant_group_override import effective_group, effective_name

# Уровень, выше которого мероприятие считается «крупным». Университетский —
# базовый; всё, что выше, это выход института наружу, и дирекция считает это
# отдельно.
MAJOR_LEVEL_RANK = LEVEL_RANK["university"]


def _memo(event: Event):
    return event.latest_documents.get(DOC_MEMO)


def order_fields(event: Event) -> dict[str, str]:
    """Вид, номер и дата распорядительного документа — только подтверждённые.

    Пока человек не подтвердил реквизиты, в отчёт они не идут: подсказка
    нейросети — ещё не факт.
    """
    order = event.latest_documents.get(DOC_ORDER)
    if order is None or not order.has_requisites:
        return {"order_type_title": "", "order_number": "", "order_date": ""}
    return {
        "order_type_title": ORDER_TYPE_TITLES.get(order.order_type, ""),
        "order_number": order.doc_number,
        "order_date": order.doc_date.isoformat() if order.doc_date else "",
    }


def participation_rows(events: Iterable[Event]) -> list[dict[str, Any]]:
    """Сводная таблица участия.

    ФИО · Группа · Мероприятие · Дата · Новость · Ссылка на СЗ ·
    распорядительный документ (вид, №, дата).

    Перед построением API обновляет ФИО и группы сопоставленных участников
    из общей базы. Несопоставленные строки остаются в виде из записки.
    """
    rows: list[dict[str, Any]] = []
    for event in events:
        if event.status == STATUS_CANCELLED:
            continue
        memo = _memo(event)
        memo_urls = {}
        for document in sorted(event.documents, key=lambda d: d.sort_key):
            if document.kind == DOC_MEMO:
                for entry in contribution(document):
                    memo_urls.setdefault(entry.get("participant_id"), []).append(document_url(document, absolute=True))
        order = order_fields(event)
        for participant in sorted(
            event.participants, key=lambda p: (p.row_number, p.id or 0)
        ):
            rows.append(
                {
                    "full_name": effective_name(participant),
                    "study_group_title": effective_group(participant)["title"],
                    "profile_id": participant.profile_id,
                    "resolved": participant.is_resolved,
                    "event_id": event.id,
                    "event_title": event.title,
                    "subdivision_name": event.subdivision_name,
                    "held_on": event.held_on.isoformat() if event.held_on else "",
                    "news_url": event.news_url,
                    "memo_url": "\n".join(dict.fromkeys(memo_urls.get(participant.id, []))) or (document_url(memo, absolute=True) if memo else ""),
                    **order,
                }
            )
    return rows


@dataclass(slots=True)
class StudentRow:
    profile_id: int
    full_name: str = ""
    study_group_title: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "full_name": self.full_name,
            "study_group_title": self.study_group_title,
            "events_count": len(self.events),
            "events": self.events,
        }


def unique_students(events: Iterable[Event]) -> dict[str, Any]:
    """Список уникальных студентов института и сколько мероприятий у каждого."""
    by_profile: dict[int, StudentRow] = {}
    unresolved = 0
    for event in events:
        if event.status == STATUS_CANCELLED:
            continue
        for participant in event.participants:
            if not participant.is_resolved or participant.profile_id is None:
                unresolved += 1
                continue
            row = by_profile.get(participant.profile_id)
            if row is None:
                row = StudentRow(profile_id=participant.profile_id)
                by_profile[participant.profile_id] = row
            # Снимок берём самый свежий: имя и группа на последнем мероприятии
            # ближе к сегодняшнему дню, чем на первом.
            row.full_name = effective_name(participant) or row.full_name
            row.study_group_title = (
                effective_group(participant)["title"] or row.study_group_title
            )
            row.events.append(
                {
                    "event_id": event.id,
                    "title": event.title,
                    "held_on": event.held_on.isoformat() if event.held_on else "",
                }
            )

    items = sorted(
        (row.as_dict() for row in by_profile.values()),
        key=lambda item: (-item["events_count"], item["full_name"]),
    )
    return {
        "total": len(items),
        # Нераспознанные строки — отдельной цифрой, а не в составе total:
        # это показатель качества данных, а не количество людей.
        "unresolved_rows": unresolved,
        "items": items,
    }


def subdivision_stats(events: Iterable[Event], groups=()) -> dict[str, Any]:
    """Organizer credit: single host gets all; joint hosts split by group or evenly."""
    groups = list(groups)
    by_id = {g['id']: g for g in groups}
    by_title = {}
    for group in groups:
        key = ' '.join(str(group.get('title') or '').upper().split())
        by_title.setdefault(key, []).append(group)
    buckets = {}
    unassigned = 0
    credited_profiles = set()

    def bucket(unit, name):
        return buckets.setdefault(unit, {
            'subdivision_id': unit, 'subdivision_name': name,
            'events_total': 0, 'events_held': 0, 'events_closed': 0,
            'events_accepted': 0, 'events_major': 0, 'participations': 0,
            'target_headcount': 0, '_students': set(),
        })

    for event in sorted(events, key=lambda e: (e.held_on or date.max, e.id or 0)):
        if event.status == STATUS_CANCELLED:
            continue
        organizers = ({event.subdivision_id: event.subdivision_name}
                      if event.subdivision_id is not None else {})
        for unit in event.subdivisions:
            if unit.subdivision_id is not None:
                organizers[unit.subdivision_id] = unit.name or organizers.get(unit.subdivision_id, '')
        if not organizers:
            organizers[None] = event.subdivision_name
        for unit, name in organizers.items():
            stats = bucket(unit, name)
            stats['events_total'] += 1
            stats['events_held'] += int(event.held_on is not None)
            stats['events_closed'] += int(event.status == STATUS_CLOSED)
            stats['events_accepted'] += int(event.review_status == 'accepted')
            stats['events_major'] += int(LEVEL_RANK.get(event.level, 0) > MAJOR_LEVEL_RANK)
            stats['target_headcount'] += event.target_headcount
        seen = set()
        attendees = []
        for person in sorted(event.participants, key=lambda p: (getattr(p, 'row_number', 0), p.id or 0)):
            group = effective_group(person)
            record = by_id.get(group['id'])
            if record is None and group['id'] is None:
                matches = by_title.get(' '.join(group['title'].upper().split()), [])
                record = matches[0] if len(matches) == 1 else None
            unit = record.get('subdivision_id') if record else None
            identity = ('profile', person.profile_id) if person.is_resolved and person.profile_id else ('row', person.id)
            if identity in seen:
                continue
            seen.add(identity)
            attendees.append((person, unit))

        # This is organizer credit only. Actual group/curator/student reports
        # continue to use the original attendance and event-local groups.
        units = sorted(organizers, key=lambda value: (value is None, value or 0))
        assignments = {unit: [] for unit in units}
        if len(units) == 1:
            assignments[units[0]] = attendees
        elif len({unit for _, unit in attendees}) <= 1:
            # A single source department (or wholly unknown origin) must not
            # leave co-organizers without credit: split the entire attendance.
            for index, attendee in enumerate(attendees):
                assignments[units[index % len(units)]].append(attendee)
        else:
            shared = []
            for attendee in attendees:
                if attendee[1] in assignments:
                    assignments[attendee[1]].append(attendee)
                else:
                    shared.append(attendee)
            for index, attendee in enumerate(shared):
                assignments[units[index % len(units)]].append(attendee)
        for unit, credited in assignments.items():
            stats = bucket(unit, organizers[unit])
            stats['participations'] += len(credited)
            # Institute-wide unique ownership belongs to the first chronological
            # credited event, while every attendance still counts above.
            for person, _ in credited:
                if person.is_resolved and person.profile_id and person.profile_id not in credited_profiles:
                    stats['_students'].add(person.profile_id)
                    credited_profiles.add(person.profile_id)

    items = []
    for bucket in buckets.values():
        students = bucket.pop("_students")
        bucket["unique_students"] = len(students)
        target = bucket["target_headcount"]
        # План против факта. Ноль в знаменателе — не ошибка: у мероприятия
        # могла не быть указана целевая численность, и доля тогда неопределена.
        bucket["plan_ratio"] = (
            round(bucket["participations"] / target, 3) if target else None
        )
        bucket["closed_ratio"] = (
            round(bucket["events_closed"] / bucket["events_total"], 3)
            if bucket["events_total"]
            else 0.0
        )
        items.append(bucket)

    items.sort(key=lambda item: (-item["events_total"], item["subdivision_name"]))
    return {"items": items, "total": len(items), "unassigned_participations": unassigned}


def breakdown(events: Iterable[Event], attribute: str) -> dict[str, Any]:
    """Разрез по направленности или уровню."""
    titles = DIRECTION_TITLES if attribute == "direction" else LEVEL_TITLES
    buckets: dict[str, dict[str, Any]] = {}
    for event in events:
        if event.status == STATUS_CANCELLED:
            continue
        code = getattr(event, attribute) or ""
        bucket = buckets.setdefault(
            code,
            {
                "code": code,
                "title": titles.get(code, "не указано"),
                "events_total": 0,
                "participations": 0,
                "_students": set(),
            },
        )
        bucket["events_total"] += 1
        bucket["participations"] += len(event.participants)
        bucket["_students"].update(event.unique_participant_ids)

    items = []
    for bucket in buckets.values():
        students = bucket.pop("_students")
        bucket["unique_students"] = len(students)
        items.append(bucket)
    items.sort(key=lambda item: -item["events_total"])
    return {"items": items}


def completeness(
    events: Iterable[Event], *, today: date, grace_days: int
) -> dict[str, Any]:
    """Мониторинг «кто не сдал».

    Два разных списка, а не один: «провели и не оформили» и «по плану уже
    должны были провести» — это разные разговоры с кафедрой.
    """
    overdue_documents: list[dict[str, Any]] = []
    overdue_plan: list[dict[str, Any]] = []
    # Очередь представителя института: проект распоряжения загружен, а
    # подписанного скана ещё нет — его ждут печать, подпись и регистрация.
    awaiting_signature: list[dict[str, Any]] = []
    missing_counter: dict[str, int] = {}

    for event in events:
        if event.status == STATUS_CANCELLED:
            continue
        if is_overdue(event, today=today, grace_days=grace_days):
            missing = event.missing_artifacts
            for kind in missing:
                missing_counter[kind] = missing_counter.get(kind, 0) + 1
            overdue_documents.append(
                {
                    "event_id": event.id,
                    "title": event.title,
                    "subdivision_name": event.subdivision_name,
                    "responsible_name": event.responsible_name,
                    "responsible_profile_id": event.responsible_profile_id,
                    "held_on": event.held_on.isoformat() if event.held_on else "",
                    "days_since": (today - event.held_on).days if event.held_on else 0,
                    "missing": list(missing),
                }
            )
        if event.order_stage == ORDER_STAGE_DRAFT:
            draft = event.latest_documents[DOC_ORDER_DRAFT]
            awaiting_signature.append(
                {
                    "event_id": event.id,
                    "title": event.title,
                    "subdivision_name": event.subdivision_name,
                    "responsible_name": event.responsible_name,
                    "responsible_profile_id": event.responsible_profile_id,
                    "draft_document_id": draft.id,
                    "draft_uploaded_at": draft.uploaded_at.isoformat()
                    if draft.uploaded_at
                    else "",
                    "planned_from": event.planned_from.isoformat()
                    if event.planned_from
                    else "",
                }
            )
        if plan_is_overdue(event, today=today):
            overdue_plan.append(
                {
                    "event_id": event.id,
                    "title": event.title,
                    "subdivision_name": event.subdivision_name,
                    "responsible_name": event.responsible_name,
                    "responsible_profile_id": event.responsible_profile_id,
                    "period_text": event.period_text,
                    "planned_to": event.planned_to.isoformat()
                    if event.planned_to
                    else "",
                }
            )

    overdue_documents.sort(key=lambda item: -item["days_since"])
    return {
        "grace_days": grace_days,
        "overdue_documents": overdue_documents,
        "overdue_plan": overdue_plan,
        "awaiting_signature": sorted(
            awaiting_signature, key=lambda item: item["draft_uploaded_at"]
        ),
        "missing_counts": missing_counter,
    }


def overview(events: Iterable[Event], *, today: date, grace_days: int) -> dict[str, Any]:
    """Сводка института: четыре числа, с которых начинается экран дирекции."""
    materialized = list(events)
    active = [e for e in materialized if e.status != STATUS_CANCELLED]
    students: set[int] = set()
    unresolved_rows = 0
    for event in active:
        students.update(event.unique_participant_ids)
        unresolved_rows += sum(
            1 for p in event.participants if not p.is_resolved
        )

    monitor = completeness(active, today=today, grace_days=grace_days)
    return {
        "events_planned": len(active),
        "events_held": sum(1 for e in active if e.held_on is not None),
        "events_closed": sum(1 for e in active if e.status == STATUS_CLOSED),
        "events_accepted": sum(1 for e in active if e.review_status == "accepted"),
        "events_cancelled": len(materialized) - len(active),
        "unique_students": len(students),
        "unresolved_rows": unresolved_rows,
        "participations": sum(len(e.participants) for e in active),
        "target_headcount": sum(e.target_headcount for e in active),
        "overdue_documents": len(monitor["overdue_documents"]),
        "overdue_plan": len(monitor["overdue_plan"]),
        "awaiting_signature": len(monitor["awaiting_signature"]),
        "review_pending": sum(1 for e in active if e.review_status == "pending"),
        "review_rework": sum(1 for e in active if e.review_status == "rework"),
    }


def events_table(events: Iterable[Event]) -> list[dict[str, Any]]:
    """Плоская таблица мероприятий — для выгрузки «весь план как есть»."""
    rows: list[dict[str, Any]] = []
    for event in events:
        rows.append(
            {
                "id": event.id,
                "subdivision_name": event.subdivision_name,
                "title": event.title,
                "direction_title": DIRECTION_TITLES.get(event.direction, ""),
                "level_title": LEVEL_TITLES.get(event.level, ""),
                "is_fundamental": bool(event.is_fundamental),
                "period_text": event.period_text,
                "held_on": event.held_on.isoformat() if event.held_on else "",
                "target_headcount": event.target_headcount,
                "participations": len(event.participants),
                "unique_students": len(event.unique_participant_ids),
                "industrial_partner": event.industrial_partner,
                "venue": event.venue,
                "responsible_name": event.responsible_name,
                "responsible_profile_id": event.responsible_profile_id,
                "status_title": STATUS_TITLES.get(event.status, event.status),
                "review_title": REVIEW_TITLES.get(event.review_status, ""),
                "news_url": event.news_url,
                **order_fields(event),
                "cloud_folder_url": event.cloud_folder_url,
            }
        )
    return rows
