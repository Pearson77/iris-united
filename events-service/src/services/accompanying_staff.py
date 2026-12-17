"""Department companion snapshots, separate from attendance and access rights."""
from __future__ import annotations
import json
from src.db.models import DOC_MEMO
from src.services.memo_participants import metadata
from src.services.users_client import UsersServiceError

KEY = "_memo_accompanying_staff"


def _entries(document):
    value = metadata(document).get(KEY, [])
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def accompanying_staff_payload(event):
    """Pure serialization: no network and no changes to historical event fields."""
    from src.services.historical_source_details import accompanying_staff as historical_staff
    historical = historical_staff(event)
    if historical is not None:
        return historical
    by_pair = {}
    for document in sorted(event.documents, key=lambda item: item.sort_key):
        if document.kind == DOC_MEMO and document.confirmed_at is not None:
            for item in _entries(document):
                by_pair[(item.get("subdivision_id"), item.get("profile_id"))] = item
    pending = {}
    unattributed = []
    for document in sorted(event.documents, key=lambda item: item.sort_key):
        if document.kind == DOC_MEMO and document.confirmed_at is not None:
            for item in metadata(document).get("_memo_unresolved_accompanying_staff", []):
                if item.get("subdivision_id") is None:
                    unattributed.append(item)
                else:
                    pending[item["subdivision_id"]] = item
    names = getattr(event, "_accompanying_profile_names", {})
    result = []
    for unit in event.subdivisions:
        if unit.subdivision_id in pending:
            result.append(pending[unit.subdivision_id])
            continue
        pid = unit.accompanying_profile_id
        if pid is None:
            continue
        saved = by_pair.get((unit.subdivision_id, pid), {})
        name = names.get(pid) or saved.get("full_name") or (
            event.responsible_name if event.responsible_profile_id == pid else "")
        result.append({"profile_id": pid, "full_name": name, "position": saved.get("position") or "",
                       "subdivision_id": unit.subdivision_id, "subdivision_name": unit.name,
                       "source": "scan" if saved else "card", "needs_review": False})
    return result + unattributed


async def enrich_accompanying_names(event, users_client):
    ids = sorted({unit.accompanying_profile_id for unit in event.subdivisions if unit.accompanying_profile_id})
    if users_client is not None and ids:
        event._accompanying_profile_names = await users_client.profile_names(ids)


async def apply_recognized_companions(event, document, users_client):
    from src.services.automatic_document_application import norm, _department_ids
    value = metadata(document)
    people = value.get("companions")
    reasons = []
    prepared = []
    if not isinstance(people, list) or not people:
        reasons.append("Сопровождающие не распознаны; сохранены сотрудники из карточки мероприятия")
    covered = set(value.get("_memo_subdivision_ids") or [])
    for index, person in enumerate(people or []):
        ids, error = _department_ids(event, [person.get("department")])
        if error or len(ids) != 1 or ids[0] not in covered:
            reasons.append("Кафедра сопровождающего требует проверки")
            continue
        prepared.append({"full_name": person.get("full_name") or "", "subdivision_id": ids[0],
                         "key": str(index), "position": person.get("position") or ""})
    matches = []
    if not reasons and users_client is not None:
        try:
            matches = await users_client.match_staff([{key: item[key] for key in ("full_name", "subdivision_id", "key")}
                                                     for item in prepared])
        except UsersServiceError:
            reasons.append("Общая база сотрудников недоступна; сопровождающие сохранены без изменений")
    elif not reasons:
        reasons.append("Общая база сотрудников недоступна; сопровождающие сохранены без изменений")
    by_key = {str(item.get("key")): item for item in matches}
    resolved = []
    for item in prepared:
        match = by_key.get(item["key"], {})
        if (match.get("match_status") != "matched" or not isinstance(match.get("profile_id"), int)
                or match["profile_id"] <= 0 or norm(item["full_name"]) != norm(match.get("full_name"))):
            reasons.append("ФИО сопровождающего не совпало точно и однозначно с профилем сотрудника")
            continue
        resolved.append({**item, "profile_id": match["profile_id"], "full_name": match["full_name"]})
    units = {unit.subdivision_id: unit for unit in event.subdivisions}
    peers = [item for doc in event.documents if doc.kind == DOC_MEMO and doc.id != document.id
             and doc.confirmed_at is not None for item in _entries(doc)]
    previous_entries = _entries(document)
    for item in resolved:
        if item["subdivision_id"] not in units:
            reasons.append("Не найдена кафедра сопровождающего в карточке")
        if any(other["subdivision_id"] == item["subdivision_id"] and other["profile_id"] != item["profile_id"]
               for other in resolved):
            reasons.append("Для одной кафедры указаны разные сопровождающие; требуется проверка")
        if any(other.get("subdivision_id") == item["subdivision_id"] and other.get("profile_id") != item["profile_id"]
               for other in peers):
            reasons.append("Другая подтверждённая СЗ этой кафедры указывает другого сопровождающего")
    if reasons:
        unresolved = []
        for person in people or []:
            ids, _ = _department_ids(event, [person.get("department")])
            unit = units.get(ids[0]) if len(ids) == 1 else None
            unresolved.append({"profile_id": None, "full_name": person.get("full_name") or "",
                "position": person.get("position") or "", "subdivision_id": unit.subdivision_id if unit else None,
                "subdivision_name": unit.name if unit else person.get("department") or "",
                "source": "scan", "needs_review": True})
        value["_memo_unresolved_accompanying_staff"] = unresolved
        value["accompanying_auto_apply"] = {"status": "needs_review", "reasons": list(dict.fromkeys(reasons))}
    else:
        snapshots = []
        seen = set()
        for item in resolved:
            unit = units[item["subdivision_id"]]
            pair = (unit.subdivision_id, item["profile_id"])
            if pair in seen:
                continue
            seen.add(pair)
            prior = next((old for old in [*previous_entries, *peers] if old.get("managed") is True
                          and old.get("subdivision_id") == unit.subdivision_id and old.get("profile_id") == unit.accompanying_profile_id), None)
            previous_id = prior.get("previous_profile_id") if prior else unit.accompanying_profile_id
            managed = bool(prior) or unit.accompanying_profile_id != item["profile_id"]
            snapshots.append({"profile_id": item["profile_id"], "full_name": item["full_name"],
                "position": item["position"], "subdivision_id": unit.subdivision_id, "subdivision_name": unit.name,
                "previous_profile_id": previous_id, "managed": managed})
            unit.accompanying_profile_id = item["profile_id"]
        value[KEY] = snapshots
        value.pop("_memo_unresolved_accompanying_staff", None)
        value["accompanying_auto_apply"] = {"status": "applied", "reasons": []}
    document.recognition_json = json.dumps(value, ensure_ascii=False)


def remove_companion_contribution(event, document):
    units = {unit.subdivision_id: unit for unit in event.subdivisions}
    peers = [item for doc in event.documents if doc.id != document.id and doc.kind == DOC_MEMO
             and doc.confirmed_at is not None for item in _entries(doc)]
    for item in _entries(document):
        unit = units.get(item.get("subdivision_id"))
        shared = any(peer.get("subdivision_id") == item.get("subdivision_id")
                     and peer.get("profile_id") == item.get("profile_id") for peer in peers)
        if unit is not None and item.get("managed") is True and not shared and unit.accompanying_profile_id == item.get("profile_id"):
            unit.accompanying_profile_id = item.get("previous_profile_id")
