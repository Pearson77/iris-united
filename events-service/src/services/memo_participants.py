"""Per-scan participant ownership without changing historical rows or database schema.

Metadata lives with the document, survives OCR retries and is scoped to this event.
Only rows created by this mechanism and still identical to its snapshot are removable.
"""
from __future__ import annotations
import json
from src.db.models import DOC_MEMO

KEY = "_memo_participants_v1"
FIELDS = ("profile_id", "full_name", "study_group_id", "study_group_title", "match_status", "source")


def metadata(document):
    try:
        value = json.loads(document.recognition_json or "{}")
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def snapshot(row):
    return {key: getattr(row, key) for key in FIELDS}


def identity(row):
    if row.profile_id is not None:
        return ("profile", row.profile_id)
    # Unresolved names only deduplicate with their group; never infer identity
    # from a name alone or merge an unresolved row with a known profile.
    return ("unresolved", " ".join(row.full_name.casefold().split()),
            " ".join(row.study_group_title.casefold().split()))


def contribution(document):
    value = metadata(document).get(KEY, {})
    rows = value.get("rows", []) if isinstance(value, dict) else []
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


async def apply_memo_participants(session, event, document, incoming, *, removing=False, duplicate_source_proof=None, allow_accepted_manual=False):
    """Replace this scan's contribution, preserving manual/import/other scan rows.

    The caller locks the event row; every participant mutation uses that lock too.
    Old memo rows without ownership metadata remain untouched on purpose.
    """
    if not removing and event.review_status == 'accepted' and not allow_accepted_manual:
        raise ValueError('Принятый фактический состав не изменяется автоматически')
    existing = list(event.participants)
    from src.services.duplicate_source_roster import reuse_rows, checked, pair, KEY as SOURCE_KEY, REUSE_KEY
    reuse, reuse_audit = reuse_rows(event, document, incoming, duplicate_source_proof) if not removing else ({},None)
    from collections import Counter, defaultdict
    preserve_occurrences = (not removing and checked(duplicate_source_proof)
        and duplicate_source_proof.get('verified_full') is True
        and Counter(pair(row) for row in incoming) == Counter(pair(row) for row in duplicate_source_proof['rows']))
    by_key = {identity(row): row for row in existing}
    buckets = defaultdict(list)
    for row in existing: buckets[identity(row)].append(row)
    previous = contribution(document)
    from src.services.documentary_evidence_application import documentary_ownership
    other = [entry for doc in event.documents if (doc.kind == DOC_MEMO or documentary_ownership(doc) is not None) and doc.id != document.id
             for entry in contribution(doc)]
    referenced_elsewhere = {entry.get("participant_id") for entry in other}
    ownership = {entry.get("participant_id"): entry for entry in [*previous, *other]
                 if entry.get("managed") is True}
    desired = []
    used = set()
    used_objects = set()
    next_row = max((row.row_number or 0 for row in existing), default=0)
    for index, proposed in enumerate(incoming):
        key = identity(proposed)
        repeated_unknown = preserve_occurrences and key[0] == 'unresolved'
        if not repeated_unknown and key in used:
            continue
        used.add(key)
        row = reuse.get(index)
        if row is None:
            row = (next((candidate for candidate in buckets[key] if id(candidate) not in used_objects),None)
                if repeated_unknown else by_key.get(key))
        if row is not None and id(row) in used_objects:
            continue  # Proven copies of one canonical person remain one row.
        managed = False
        if row is None:
            next_row += 1
            proposed.event_id = event.id
            proposed.row_number = next_row
            session.add(proposed)
            row = proposed
            by_key[key] = row
            buckets[key].append(row)
            managed = True
        else:
            entry = ownership.get(row.id)
            managed = bool(entry and entry.get("snapshot") == snapshot(row))
        used_objects.add(id(row))
        desired.append((row, managed))
    await session.flush()
    keep_ids = {row.id for row, _ in desired} | referenced_elsewhere
    by_id = {row.id: row for row in existing}
    for entry in previous:
        row = by_id.get(entry.get("participant_id"))
        if (row is not None and row.id not in keep_ids and entry.get("managed") is True
                and entry.get("snapshot") == snapshot(row)):
            await session.delete(row)
    if not removing:
        value = metadata(document)
        value[KEY] = {"rows": [{"participant_id": row.id, "managed": managed,
                                "snapshot": snapshot(row)} for row, managed in desired]}
        if checked(duplicate_source_proof):
            value[SOURCE_KEY] = duplicate_source_proof
        if reuse_audit is not None:
            value[REUSE_KEY] = reuse_audit
        document.recognition_json = json.dumps(value, ensure_ascii=False)
    await session.flush()
