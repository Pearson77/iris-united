"""Apply one Timeweb OCR result only after deterministic local checks.

No second LLM, no per-student HTTP loop, no PDF mutation. Ambiguous files stay
available for the existing human review. Event row is locked by the caller.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import lru_cache
import json
import re
import unicodedata
from zoneinfo import ZoneInfo

from src.db.models import DOC_MEMO, DOC_ORDER, ORDER_DIRECTIVE, ORDER_DECREE, MATCH_MATCHED, STATUS_CANCELLED
from src.services.document_recognition import normalize_date, normalize_number
from src.services.memo_participants import metadata
from src.services.russian_text import morphology


_ORDER_TYPES = {"распоряжение": ORDER_DIRECTIVE, "приказ": ORDER_DECREE}
_GENERIC = {"о", "об", "в", "во", "для", "участие", "студент", "мероприятие", "проведение", "и", "по", "на"}


def norm(value):
    return " ".join(unicodedata.normalize("NFC", str(value or "")).casefold().replace("ё", "е")
                    .replace("–", "-").replace("—", "-").replace("−", "-").split())


@lru_cache(maxsize=2048)
def _lemma(word):
    return morphology().parse(word)[0].normal_form if re.fullmatch("[а-я]+", word) else word


def title_tokens(value):
    return [token for word in re.findall(r"[а-яa-z0-9]+", norm(value))
            if (token := _lemma(word)) not in _GENERIC]


def title_matches(expected, actual):
    """Inflected titles match exactly, or share a sufficiently long full prefix.

    The real order may omit a trailing English brand. No fuzzy edit distance,
    unordered keyword similarity, inferred number, or confidence self-rating.
    """
    left, right = title_tokens(expected), title_tokens(actual)
    if len(left) < 2 or len(right) < 2:
        return bool(left and left == right and len(left[0]) >= 5)
    if left == right:
        return True
    # The card may append a multiword English brand absent from the official
    # Russian heading. Do not accept arbitrary Russian suffixes, years, places,
    # or any extra content present only in the uploaded document.
    tail = left[len(right):] if left[:len(right)] == right else []
    ending = re.search(r'([«"“]?[A-Za-z][A-Za-z\s&™®"«»“”]*)\s*$', str(expected or ""))
    raw_brand = ending.group(1).strip() if ending else ""
    quoted = bool(raw_brand and (raw_brand[0], raw_brand[-1]) in {('"', '"'), ("«", "»"), ("“", "”")})
    marked_brand = "&" in raw_brand or "™" in raw_brand or "®" in raw_brand or quoted
    return (len(right) >= 4 and 2 <= len(tail) <= 4 and marked_brand
            and all(re.fullmatch(r"[a-z]+", token) for token in tail))


def _event_date_valid(event, day):
    if day is None:
        return False
    if event.held_on is not None:
        return day == event.held_on
    start, end = event.planned_from, event.planned_to
    if start is None:
        return False
    return start <= day <= (end or start)


def _department_ids(event, labels):
    if not isinstance(labels, list) or not labels:
        return [], "Не удалось однозначно прочитать кафедру автора служебной записки"
    units = [{"id": row.subdivision_id, "name": row.name, "short_name": row.short_name}
             for row in event.subdivisions]
    if event.subdivision_id not in {row["id"] for row in units}:
        units.append({"id": event.subdivision_id, "name": event.subdivision_name, "short_name": event.subdivision_short_name})
    selected = set()
    for label in labels:
        if not isinstance(label, str) or not label.strip():
            return [], "В распознанной кафедре отсутствует название"
        found = {unit["id"] for unit in units if norm(label) == norm(unit["short_name"])
                 or (len(title_tokens(label)) >= 2 and title_tokens(label) == title_tokens(unit["name"]))}
        if len(found) != 1:
            return [], "Кафедра в скане не совпадает однозначно с кафедрами мероприятия"
        selected.update(found)
    if not selected or not selected <= set(event.unit_ids):
        return [], "В служебной записке указана другая кафедра"
    return sorted(selected), ""


def _store(document, status, reasons):
    value = metadata(document)
    value["auto_apply"] = {"status": status, "reasons": reasons}
    document.recognition_json = json.dumps(value, ensure_ascii=False)
    return value


def _memo_checks(event, value, *, require_matching=True):
    reasons = list(value.get("validation_errors") or [])
    if value.get("conflicting_documents") is True:
        reasons.append("В одном PDF обнаружены записки с разными датами, мероприятиями или распоряжениями")
    if not title_matches(event.title, value.get("event_title")):
        reasons.append("Название мероприятия в служебной записке требует проверки")
    held_on = normalize_date(value.get("held_on"))
    if not _event_date_valid(event, held_on):
        reasons.append("Дата мероприятия в служебной записке не совпадает с карточкой")
    if held_on and held_on > datetime.now(ZoneInfo("Europe/Moscow")).date():
        reasons.append("Дата проведённого мероприятия ещё не наступила")
    departments, department_error = _department_ids(event, value.get("departments"))
    if department_error:
        reasons.append(department_error)
    rows = value.get("participants")
    companion_names = {norm(person.get("full_name")) for person in value.get("companions", [])
                       if isinstance(person, dict) and person.get("full_name")}
    if isinstance(rows, list) and any(norm(row.get("source_name")) in companion_names for row in rows if isinstance(row, dict)):
        reasons.append("Сопровождающий одновременно попал в список студентов; проверьте состав участников")
    if not isinstance(rows, list) or not rows:
        reasons.append("Список студентов не распознан или пуст")
    elif require_matching and not value.get("matching_available"):
        reasons.append("Общая база студентов недоступна для проверки")
    elif require_matching:
        for row in rows:
            if not (isinstance(row, dict) and row.get("match_status") == MATCH_MATCHED
                    and isinstance(row.get("profile_id"), int) and row["profile_id"] > 0
                    and row.get("study_group_id") is not None and not row.get("candidates")
                    and norm(row.get("source_name")) == norm(row.get("full_name"))
                    and norm(row.get("source_group"))
                    and norm(row.get("source_group")) == norm(row.get("group_title"))):
                reasons.append("Не все ФИО и группы точно и однозначно совпали с общей базой; проверьте список")
                break
    reference_number = normalize_number(value.get("order_number"))
    reference_date = normalize_date(value.get("order_date"))
    reference_type = _ORDER_TYPES.get(norm(value.get("order_type")))
    if not reference_number or not reference_date or not reference_type:
        reasons.append("В служебной записке не удалось прочитать номер, дату или вид распорядительного документа")
    sections = value.get("memo_sections") or []
    if len(departments) > 1 and not sections:
        reasons.append("В PDF несколько кафедр; нужно проверить реквизиты каждой отдельной записки")
    if sections:
        section_ids = set()
        for section in sections:
            ids, error = _department_ids(event, [section.get("department")])
            section_ids.update(ids)
            if (error or not title_matches(event.title, section.get("event_title"))
                    or normalize_date(section.get("held_on")) != held_on
                    or normalize_number(section.get("order_number")) != reference_number
                    or normalize_date(section.get("order_date")) != reference_date
                    or _ORDER_TYPES.get(norm(section.get("order_type"))) != reference_type):
                reasons.append("Реквизиты отдельных служебных записок в PDF расходятся или требуют проверки")
                break
        if section_ids != set(departments):
            reasons.append("Кафедры отдельных записок не совпали с общим списком кафедр PDF")
    return reasons, departments, held_on, reference_number, reference_date, reference_type


async def apply_recognized_document(event, document, *, session, repository, settings, context,
                                    files_client, users_client, fresh_matching=False):
    value = metadata(document)
    if document.confirmed_at is not None or (document.kind == DOC_ORDER and document.requisites_confirmed):
        result = _store(document, "preserved", ["Ранее подтверждённые данные сохранены; автоматическая перезапись отключена"])
        await session.flush()
        return result
    if value.get("error"):
        result = _store(document, "needs_review", [str(value["error"])])
        await session.flush()
        return result
    if event.review_status == 'accepted':
        result = _store(document, "needs_review", ["Принятый фактический состав не изменяется автоматически"])
        await session.flush()
        return result
    if event.status == STATUS_CANCELLED:
        result = _store(document, "needs_review", ["Мероприятие отменено; проверьте документ вручную"])
        await session.flush()
        return result
    from src.routers.documents import (_save_requisites, _save_memo_participants,
                                      RequisitesBody, MemoParticipantsBody, _match_recognized)
    if document.kind == DOC_ORDER:
        reasons = []
        number = normalize_number(value.get("number"))
        day = normalize_date(value.get("date"))
        event_day = normalize_date(value.get("event_on"))
        order_type = _ORDER_TYPES.get(norm(value.get("document_type")))
        if not re.fullmatch(r"[0-9][0-9А-Яа-яA-Za-z./\-]{0,63}", number):
            reasons.append("Регистрационный номер требует проверки")
        if not day or day > datetime.now(ZoneInfo("Europe/Moscow")).date():
            reasons.append("Дата регистрации требует проверки")
        if not order_type or order_type != document.order_type:
            reasons.append("Вид распорядительного документа не совпал с выбранным при загрузке")
        if not _event_date_valid(event, event_day):
            reasons.append("Дата участия студентов в документе не совпала с карточкой мероприятия")
        if day and event_day and day < event_day - timedelta(days=366):
            reasons.append("Дата регистрации слишком далеко от даты мероприятия; требуется проверка")
        if day and event_day and day > event_day:
            reasons.append("Дата регистрации позже даты мероприятия; требуется проверка")
        if not title_matches(event.title, value.get("event_title") or value.get("title")):
            reasons.append("Заголовок документа не совпал однозначно с мероприятием")
        # A second different order is never silently substituted for a confirmed one.
        other = [item for item in event.documents if item.kind == DOC_ORDER and item.id != document.id and item.has_requisites]
        if any(item.doc_number != number or item.doc_date != day or item.order_type != order_type for item in other):
            reasons.append("Для мероприятия уже подтверждён другой распорядительный документ")
        if reasons:
            result = _store(document, "needs_review", reasons)
        else:
            await _save_requisites(event, repository, document,
                RequisitesBody(doc_number=number, doc_date=day, doc_title=value.get("title") or None, order_type=order_type),
                session=session, settings=settings, context=context, files_client=files_client,
                users_client=users_client, automatic=True)
            result = _store(document, "applied", [])
    elif document.kind == DOC_MEMO:
        if not fresh_matching and isinstance(value.get("participants"), list):
            # Pending scans are rechecked against CURRENT canonical profiles using
            # their literal OCR rows, in one users-service batch per document.
            source_rows = [{"row_number": i, "full_name": (row["source_name"] if "source_name"in row else row.get("full_name")or""),
                            "group_title": (row["source_group"] if "source_group"in row else row.get("group_title")or""),
                            "memo_department": row.get("memo_department") or ""}
                           for i, row in enumerate(value["participants"], 1) if isinstance(row, dict)]
            value.update(await _match_recognized(users_client, source_rows,event=event))
            document.recognition_json = json.dumps(value, ensure_ascii=False)
        if fresh_matching:
            from src.services.excel_selection import match_event_time_rows
            from src.services.participant_store import ParticipantRow
            literal=[ParticipantRow(row_number=i,full_name=(row['source_name']if 'source_name'in row else row.get('full_name')or''),
                group_title=(row['source_group']if 'source_group'in row else row.get('group_title')or''))for i,row in enumerate(value.get('participants')or[],1)]
            historical=await match_event_time_rows(event,users_client,literal)
            if historical is not None:
                matches,available=historical;by_row={row['row_number']:row for row in matches}
                for i,row in enumerate(value.get('participants')or[],1):
                    match=by_row[i]
                    row.update(full_name=match['full_name'],group_title=match['study_group_title'],
                        profile_id=match['profile_id'],study_group_id=match['study_group_id'],
                        match_status=match['match_status'],candidates=match['candidates'],temporal_warning=match['temporal_warning'])
                value['matching_available']=available
        reasons, departments, held_on, number, day, order_type = _memo_checks(event, value)
        from src.services.roster_completeness import omissions
        if omissions(event,document,value.get('participants')or[],set(departments)):
            reasons.append('Скан распознан не полностью либо состав отличается от проекта или прежнего скана. Сохранённый список не изменён; проверьте полный документ.')
        for row in value.get("participants") or []:
            hosts, error = _department_ids(event, [row.get("memo_department")]) if row.get("memo_department") else ([], "")
            host = hosts[0] if not error and len(hosts) == 1 and hosts[0] in departments else None
            if row.get("memo_department") and host is None:
                reasons.append("Кафедра автора строки не совпадает с кафедрами служебной записки")
            if host is None and not row.get("memo_department") and len(departments) == 1:
                host = departments[0]
            row["memo_subdivision_id"] = host
        document.recognition_json = json.dumps(value, ensure_ascii=False)
        order = event.latest_documents.get(DOC_ORDER)
        if reasons:
            result = _store(document, "needs_review", reasons)
        elif order is None or not order.has_requisites:
            result = _store(document, "pending_order", ["Служебная записка сохранена; ожидается распознанное и проверенное распоряжение или приказ"])
        elif order.doc_number != number or order.doc_date != day or order.order_type != order_type:
            result = _store(document, "needs_review", ["Номер, дата или вид распоряжения в СЗ не совпадают с подтверждённым документом"])
        else:
            from src.services.duplicate_source_roster import DuplicateSourceIdentityConflict
            try:
                await _save_memo_participants(event, repository, document,
                    MemoParticipantsBody(rows=[{"full_name": row["full_name"], "group_title": row["group_title"],
                        "profile_id": row["profile_id"], "study_group_id": row["study_group_id"],
                        "match_status": row["match_status"], "memo_subdivision_id": row.get("memo_subdivision_id")} for row in value["participants"]],
                        held_on=held_on, subdivision_ids=departments), session=session, settings=settings,
                    context=context, files_client=files_client, users_client=users_client, automatic=True)
            except DuplicateSourceIdentityConflict as exc:
                result = _store(document, "needs_review", [str(exc)])
            else:
                result = _store(document, "applied", [])
    else:
        return value
    await session.flush()
    await repository.load_relations(event)
    return result


async def apply_pending_memos(event, **kwargs):
    for document in sorted(event.documents, key=lambda doc: doc.sort_key):
        value = metadata(document)
        if '_documentary_ai_v1' in value:
            continue  # Full-document jobs resume their exact cache separately.
        if (document.kind == DOC_MEMO and document.confirmed_at is None
                and isinstance(value.get("auto_apply"), dict)
                and value["auto_apply"].get("status") in {"pending_order", "needs_review"}
                and not value.get("error")):
            await apply_recognized_document(event, document, **kwargs)
