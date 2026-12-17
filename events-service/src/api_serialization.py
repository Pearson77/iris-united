"""Представление мероприятий во внешнем API.

Подписи справочников подставляются здесь, а не на фронтенде: коды латиницей —
внутреннее дело сервиса, и перечислять их русские названия во второй раз в
другом репозитории значит однажды их рассогласовать.
"""

from __future__ import annotations

import json

import json
from typing import TYPE_CHECKING, Any

from src.config import get_settings
from src.services.accompanying_staff import accompanying_staff_payload
from src.services.memo_participants import metadata as memo_metadata
from src.db.models import (
    DIRECTION_TITLES,
    DOC_TITLES,
    REQUIRED_DOC_KINDS,
    LEVEL_RANK,
    LEVEL_TITLES,
    ORDER_TYPE_TITLES,
    REVIEW_TITLES,
    STATUS_TITLES,
    Event,
    EventDocument,
    EventParticipant,
)

if TYPE_CHECKING:
    from src.authorization import EventsContext

# Подписи недостающих артефактов — тем же словарём, что и документы, плюс
# ссылка на новость, которая документом не является.
MISSING_TITLES: dict[str, str] = {**DOC_TITLES, "news_url": "Ссылка на новость"}

# Распоряжение, список участников, служебная записка и ссылка на новость.
REQUIRED_ARTIFACTS = len(REQUIRED_DOC_KINDS) + 2


# Как документ открывается через шлюз. Сервис живёт за префиксом `/api/events`,
# и ссылку на содержимое удобнее отдать готовой, чем собирать на каждом клиенте.
DOCUMENT_CONTENT_PATH = "/api/events/events/{event_id}/documents/{document_id}/content"


def document_url(document: EventDocument, *, absolute: bool = False) -> str:
    """Ссылка на файл документа.

    Документ, загруженный в облако, открывается там; остальные -- через
    events-service, который проверит права и отдаст файл из S3. `absolute`
    нужен выгрузкам: в XLSX относительный путь никуда не ведёт.
    """
    if document.cloud_url:
        return document.cloud_url
    if document.file_id is None or document.id is None:
        return ""
    path = DOCUMENT_CONTENT_PATH.format(
        event_id=document.event_id, document_id=document.id
    )
    if absolute:
        base = get_settings().public_base_url.strip().rstrip("/")
        return f"{base}{path}" if base else ""
    return path


def _recognition(document: EventDocument, event: Event | None = None) -> dict[str, Any] | None:
    if not document.recognition_json:
        return None
    try:
        value = json.loads(document.recognition_json)
    except ValueError:
        return None
    if not isinstance(value,dict):return None
    public={key:item for key,item in value.items()if not key.startswith('_memo_')and key not in {'_documentary_ai_v1','_server_memo_ai_v1'}}
    public['participants_source']='manual'if value.get('_confirmation_method')=='manual'else'scan'
    if not public.get('scan_preview'):
        from src.services.documentary_recognition_jobs import cached_scan_preview
        preview=cached_scan_preview(document)
        if preview is not None:public['scan_preview']=preview
    if event is not None and isinstance(public.get('scan_preview'),dict):
        from src.services.automatic_document_application import title_matches
        from src.services.document_recognition import normalize_date
        preview=dict(public['scan_preview']);conflicts=[]
        title=getattr(event,'title','');day=getattr(event,'held_on',None)or getattr(event,'planned_from',None)
        if title and preview.get('event_title')and not title_matches(title,preview['event_title']):
            conflicts.append({'field':'event_title','scan':preview['event_title'],'card':title})
        if day and preview.get('held_on')and normalize_date(str(day))!=normalize_date(preview['held_on']):
            conflicts.append({'field':'held_on','scan':preview['held_on'],'card':str(day)})
        preview['identity_conflicts']=conflicts;public['scan_preview']=preview
    def friendly(item):
        if isinstance(item,str)and item.startswith('Не подтверждены цитаты/структура диапазона:'):
            return 'Не удалось достоверно прочитать часть сведений из скана. Откройте «Уточнить участников»: используйте распознанный список либо сохранённый проект.'
        if isinstance(item,list):return [friendly(v)for v in item]
        if isinstance(item,dict):return {k:friendly(v)for k,v in item.items()}
        return item
    return friendly(public)


def document_payload(document: EventDocument, event: Event | None = None) -> dict[str, Any]:
    from src.services.documentary_evidence_application import evidence_summary
    evidence = evidence_summary(document)
    return {
        **({"documentary_evidence": evidence} if evidence is not None else {}),
        "id": document.id,
        "kind": document.kind,
        "kind_title": DOC_TITLES.get(document.kind, document.kind),
        "file_id": document.file_id,
        "file_name": document.file_name,
        "content_type": document.content_type,
        "size_bytes": document.size_bytes,
        "cloud_url": document.cloud_url,
        "url": document_url(document),
        "order_type": document.order_type,
        "order_type_title": ORDER_TYPE_TITLES.get(document.order_type, ""),
        "doc_number": document.doc_number,
        "doc_title": document.doc_title,
        "doc_date": document.doc_date.isoformat() if document.doc_date else None,
        "requisites_confirmed": bool(document.requisites_confirmed),
        "subdivision_ids": memo_metadata(document).get("_memo_subdivision_ids", []) if document.kind == "memo" else [],
        "memo_subdivision_ids": memo_metadata(document).get("_memo_subdivision_ids", []) if document.kind == "memo" else [],
        "memo_confirmed": bool(document.confirmed_at) if document.kind == "memo" else None,
        "confirmed_by_name": document.confirmed_by_name,
        "confirmed_at": document.confirmed_at.isoformat() if document.confirmed_at else None,
        "recognition_status": document.recognition_status,
        # Что прочитала нейросеть: окно подтверждения открывается повторно
        # с этими значениями.
        "recognition": _recognition(document,event=event),
        "uploaded_by_profile_id": document.uploaded_by_profile_id,
        "uploaded_by_name": document.uploaded_by_name,
        "uploaded_at": document.uploaded_at.isoformat() if document.uploaded_at else None,
    }


def participant_payload(participant: EventParticipant) -> dict[str, Any]:
    from src.services.participant_group_override import effective_group, group_version, override, effective_name
    group = effective_group(participant)
    return {
        "id": participant.id,
        "profile_id": participant.profile_id,
        "full_name": effective_name(participant),
        "source_full_name": participant.full_name,
        "participant_changed": override(participant) is not None,
        "study_group_id": group["id"],
        "study_group_title": group["title"],
        "source_study_group_id": participant.study_group_id,
        "source_study_group_title": participant.study_group_title,
        "group_source": group["source"],
        "group_source_kind": (override(participant) or {}).get("asserted_source","source"),
        "event_group_status": "catalog" if group["id"] else "text_only" if group["title"].strip() else "missing",
        "group_override_version": group_version(participant),
        "match_status": participant.match_status,
        "source": participant.source,
        "row_number": participant.row_number,
    }


def event_payload(event: Event, *, detailed: bool = False) -> dict[str, Any]:
    missing = event.missing_artifacts
    resolved = len(event.unique_participant_ids)
    payload: dict[str, Any] = {
        "id": event.id,
        "title": event.title,
        "subdivision_id": event.subdivision_id,
        "subdivisions": [{"id": row.subdivision_id, "name": row.name, "short_name": row.short_name} for row in event.subdivisions] or ([{"id": event.subdivision_id, "name": event.subdivision_name, "short_name": event.subdivision_short_name}] if event.subdivision_id else []),
        "templates": json.loads(event.templates_json or "{}"),
        "template_preparation": json.loads(event.templates_json or "{}").get("template_preparation_v1", {}),
        "subdivision_name": event.subdivision_name,
        "direction": event.direction,
        "direction_title": DIRECTION_TITLES.get(event.direction, ""),
        "level": event.level,
        "level_title": LEVEL_TITLES.get(event.level, ""),
        "level_rank": LEVEL_RANK.get(event.level, 0),
        "period_text": event.period_text,
        "planned_from": event.planned_from.isoformat() if event.planned_from else None,
        "planned_to": event.planned_to.isoformat() if event.planned_to else None,
        "target_headcount": event.target_headcount,
        "is_fundamental": bool(event.is_fundamental),
        "industrial_partner": event.industrial_partner,
        "venue": event.venue,
        "responsible_profile_id": event.responsible_profile_id,
        "responsible_name": event.responsible_name,
        "academic_year": event.academic_year,
        "held_on": event.held_on.isoformat() if event.held_on else None,
        "status": event.status,
        "status_title": STATUS_TITLES.get(event.status, event.status),
        "cancel_reason": event.cancel_reason,
        "news_url": event.news_url,
        # Где распорядительный документ: нет, проект ждёт подписания, скан
        # без подтверждённых реквизитов, готов.
        "order_stage": event.order_stage,
        "cloud_folder_url": event.cloud_folder_url,
        "review_status": event.review_status,
        "review_title": REVIEW_TITLES.get(event.review_status, ""),
        "review_comment": event.review_comment,
        "reviewed_by_name": event.reviewed_by_name,
        "reviewed_at": event.reviewed_at.isoformat() if event.reviewed_at else None,
        # Полнота — то, ради чего заведующий открывает карточку: сколько
        # артефактов собрано и чего именно не хватает.
        "artifacts_required": REQUIRED_ARTIFACTS,
        "artifacts_present": REQUIRED_ARTIFACTS - len(missing),
        "missing_artifacts": [
            {"kind": kind, "title": MISSING_TITLES.get(kind, kind)} for kind in missing
        ],
        "participants_total": len(event.participants),
        "participants_resolved": resolved,
        # Нераспознанные показываются отдельно, а не прячутся в общем числе:
        # иначе «уникальные студенты» выглядели бы точнее, чем они есть.
        "participants_unresolved": len(event.participants) - resolved,
    }
    from src.services.event_reporting import reporting_enabled, settings_version
    payload['curator_reporting_enabled'] = reporting_enabled(event)
    payload['reporting_settings_version'] = settings_version(event)
    if detailed:
        from src.services.reporting_evidence_confirmation import confirmation_summaries
        reporting_confirmations = confirmation_summaries(event)
        payload["documents"] = [
            {**document_payload(document,event=event), **({'reporting_evidence': reporting_confirmations[document.id]}
                if document.id in reporting_confirmations else {})}
            for document in sorted(
                event.documents, key=lambda d: d.sort_key, reverse=True
            )
        ]
        payload["participants"] = [
            participant_payload(participant)
            for participant in sorted(
                event.participants, key=lambda p: (p.row_number, p.id)
            )
        ]
    return payload


def detail_payload(event: Event, context: "EventsContext") -> dict[str, Any]:
    """Карточка мероприятия вместе с правами того, кто её смотрит.

    Любой ответ, которым фронтенд заменяет открытую карточку, обязан нести
    флаги прав: без них после загрузки документа или «провести» пропадали
    блоки приёмки и кнопки управления до перезагрузки страницы.
    """
    payload = event_payload(event, detailed=True)
    payload['can_manage_reporting'] = context.can_review
    from src.services.documentary_evidence_application import documentary_roster_complete
    payload['documentary_roster_complete'] = documentary_roster_complete(event)
    from src.services.historical_source_details import actual_dates, dates_text
    historical_dates = actual_dates(event)
    payload['historical_actual_dates'] = historical_dates
    payload['actual_dates_text'] = dates_text(historical_dates) if historical_dates else ''
    payload["memo_coverage_complete"] = event.memo_coverage_complete
    payload["accompanying_staff"] = accompanying_staff_payload(event)
    payload["can_manage"] = context.can_manage_event(
        event.subdivision_id, event.responsible_profile_id, event.unit_ids
    )
    payload["can_manage_plan"] = context.can_manage_plan
    payload["can_review"] = context.can_review
    return payload
