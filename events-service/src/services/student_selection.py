"""Pre-event memo roster. It never creates attendance or awards initiative points."""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import json
from fastapi import HTTPException
from src.db.models import DOC_MEMO
from src.services.memo_participants import metadata as document_metadata

KEY = "student_selection_v1"
SYNC_KEY = "student_selection_sync"
SOURCE_KEY = "_memo_selection_source_rows"


def event_metadata(event):
    try:
        value = json.loads(event.templates_json or "{}")
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def signed_hosts(event):
    ids = set()
    for doc in event.documents:
        if doc.kind != DOC_MEMO or doc.confirmed_at is None:
            continue
        value = document_metadata(doc)
        covered = value.get("_memo_subdivision_ids") or (list(event.unit_ids) if len(event.unit_ids) == 1 else [])
        ids.update(item for item in covered if item in event.unit_ids)
    return ids


def selection_payload(event):
    metadata = event_metadata(event)
    value = metadata.get(KEY) or {}
    signed = signed_hosts(event)
    previous = {item["subdivision_id"]: item for item in value.get("departments", [])}
    departments = []
    for unit in sorted(event.unit_ids):
        item = dict(previous.get(unit) or {"subdivision_id": unit, "added": [], "removed": []})
        item["status"] = "verified" if unit in signed else "draft"
        item.setdefault("comparison_status", "pending")
        item.setdefault("comparison_error", "")
        departments.append(item)
    sync = metadata.get(SYNC_KEY) or {"status": "done", "error": ""}
    return {"version": int(value.get("version") or 0), "rows": list(value.get("rows") or []),
            "departments": departments, "template_status": dict(sync)}


def catalog_defaults(catalog, context):
    groups = catalog.get("groups", [])
    available = {group["subdivision_id"] for group in groups}
    own = available & context.subdivision_ids
    ne = next((group["subdivision_id"] for group in groups if (group.get("subdivision_short_name") or "").strip().casefold() == "нэ"), None)
    department = (ne if ne in own else min(own)) if own else ne
    scoped = [group for group in groups if department is None or group["subdivision_id"] == department]
    levels = [value for value in ["bachelor", "specialist"] if any(group["education_level"] == value for group in scoped)]
    courses = [f"{value}:1" for value in levels if any(group["education_level"] == value and group["course"] == 1 for group in scoped)]
    return {"department_ids": [department] if department is not None else [],
            "education_levels": levels, "courses": courses, "selected_students": []}


def validate_saved_rows(event, current, requested, resolved):
    hosts = set(event.unit_ids)
    found = {(row["profile_id"], row["study_group_id"]): row for row in resolved}
    locked = signed_hosts(event)
    historical = {(row.get("memo_subdivision_id"), row["profile_id"], row["study_group_id"]): row for row in current["rows"]}
    output = []
    seen = {}
    for row in requested:
        host = row.memo_subdivision_id
        if host is None and len(hosts) == 1:
            host = next(iter(hosts))
        if host not in hosts:
            raise HTTPException(status_code=422, detail="Выберите кафедру автора служебной записки из кафедр мероприятия")
        key = (host, row.profile_id)
        if key in seen:
            if seen[key] != row.study_group_id:
                raise HTTPException(status_code=422, detail="В одной СЗ студент может иметь только одну выбранную учебную группу")
            continue
        seen[key] = row.study_group_id
        actual = historical.get((host, row.profile_id, row.study_group_id)) if host in locked else found.get((row.profile_id, row.study_group_id))
        if actual is None:
            raise HTTPException(status_code=422, detail="Студент или выбранное обучение больше не доступны; обновите список")
        host_name = next((unit.name for unit in event.subdivisions if unit.subdivision_id == host), event.subdivision_name)
        output.append({**actual, "memo_subdivision_id": host, "memo_subdivision_name": host_name})
    locked = signed_hosts(event)
    signature = lambda row: (row["memo_subdivision_id"], row["profile_id"], row["study_group_id"])
    before = {signature(row) for row in current["rows"] if row["memo_subdivision_id"] in locked}
    after = {signature(row) for row in output if row["memo_subdivision_id"] in locked}
    if before != after:
        raise HTTPException(status_code=409, detail="Для подписанных СЗ предварительный список больше не изменяется; исправьте состав через скан")
    return sorted(output, key=lambda row: (row["memo_subdivision_id"], row["full_name"].casefold().replace("ё", "е"), row["study_group_title"], row["profile_id"]))


def store_selection(event, rows, current):
    metadata = event_metadata(event)
    value = {"version": current["version"] + 1, "rows": rows, "departments": current["departments"],
             "updated_at": datetime.now(timezone.utc).isoformat()}
    metadata[KEY] = value
    metadata[SYNC_KEY] = {"version": value["version"], "status": "pending", "error": ""}
    event.templates_json = json.dumps(metadata, ensure_ascii=False)
    return value["version"]


def compare_signed_selection(event, document, source_rows, covered):
    """Compare raw rows before attendance dedup; never guess combined memo hosts."""
    normalized = []
    for row in source_rows:
        host = row.get("memo_subdivision_id")
        if host is None and len(covered) == 1:
            host = next(iter(covered))
        normalized.append({"profile_id": row.get("profile_id"), "full_name": row.get("full_name") or "",
            "study_group_id": row.get("study_group_id"), "study_group_title": row.get("study_group_title") or "",
            "memo_subdivision_id": host if host in covered else None})
    value = document_metadata(document)
    digest = hashlib.sha256(json.dumps([sorted(covered), normalized], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    value[SOURCE_KEY] = normalized
    value["_memo_selection_source_digest"] = digest
    document.recognition_json = json.dumps(value, ensure_ascii=False)
    return refresh_signed_selection(event, covered)


def refresh_signed_selection(event, covered):
    metadata = event_metadata(event)
    if KEY not in metadata:
        return None
    selection = metadata[KEY]
    planned = selection.get("rows") or []
    previous_list = selection.get("departments", [])
    previous = {item["subdivision_id"]: dict(item) for item in previous_list}
    locked = signed_hosts(event)
    for host in covered:
        item = previous.setdefault(host, {"subdivision_id": host})
        if host not in locked:
            item.update(status="draft", comparison_status="pending", comparison_error="", added=[], removed=[], changed=[])
            item.pop("actual_count", None)
            item.pop("selected_count", None)
            continue
        actual = []
        uncertain = False
        for doc in sorted(event.documents, key=lambda item: item.sort_key):
            if doc.kind != DOC_MEMO or doc.confirmed_at is None:
                continue
            doc_meta = document_metadata(doc)
            doc_hosts = set(doc_meta.get("_memo_subdivision_ids") or (list(event.unit_ids) if len(event.unit_ids) == 1 else []))
            if host not in doc_hosts:
                continue
            entries = doc_meta.get(SOURCE_KEY)
            if entries is None:
                uncertain = True
                continue
            for row in entries:
                if row.get("memo_subdivision_id") is None:
                    uncertain = True
                elif row["memo_subdivision_id"] == host:
                    actual.append(row)
        item["status"] = "verified"
        educations = {}
        for row in actual:
            identity = row.get("study_group_id") or (row.get("study_group_title") or "").strip().casefold()
            educations.setdefault(row.get("profile_id"), set()).add(identity)
        conflicting_education = any(len(values) > 1 for values in educations.values())
        if uncertain or conflicting_education or any(not row.get("profile_id") for row in actual):
            item.update(comparison_status="needs_review", comparison_error="Не удалось однозначно распределить строки скана по СЗ кафедр или выбранному обучению", added=[], removed=[], changed=[])
            item.pop("actual_count", None)
            item.pop("selected_count", None)
            continue
        planned_by_id = {row["profile_id"]: row for row in planned if row.get("memo_subdivision_id") == host}
        actual_by_id = {row["profile_id"]: row for row in actual}
        item.update(comparison_status="verified", comparison_error="",
            added=[actual_by_id[pid] for pid in sorted(actual_by_id) if pid not in planned_by_id],
            removed=[planned_by_id[pid] for pid in sorted(planned_by_id) if pid not in actual_by_id],
            changed=[{"planned": planned_by_id[pid], "actual": actual_by_id[pid]} for pid in sorted(planned_by_id.keys() & actual_by_id.keys())
                     if planned_by_id[pid].get("study_group_id") != actual_by_id[pid].get("study_group_id")
                     or planned_by_id[pid]["study_group_title"].strip().casefold() != actual_by_id[pid]["study_group_title"].strip().casefold()],
            selected_count=len(planned_by_id), actual_count=len(actual_by_id))
    departments = [previous[host] for host in sorted(previous)]
    if departments == previous_list:
        return None
    selection["departments"] = departments
    selection["version"] = int(selection.get("version") or 0) + 1
    metadata[KEY] = selection
    metadata[SYNC_KEY] = {"version": selection["version"], "status": "pending", "error": ""}
    event.templates_json = json.dumps(metadata, ensure_ascii=False)
    return selection["version"]
