from __future__ import annotations

from typing import Any

from src.db.models import (
    INDEXING_DATABASES,
    PUBLICATION_TYPES,
    FoundPublication,
    Publication,
    SearchJob,
    StaffIdentifiers,
    IDENTIFIER_FIELDS,
)
from src.services.text_utils import raw_string, raw_year

SOURCE_TITLES = {
    "OPENALEX": "OpenAlex",
    "ORCID": "ORCID",
    "CROSSREF": "CrossRef",
    "CYBERLENINKA": "CyberLeninka",
    "MANUAL": "Добавлена вручную",
}


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def publication_dict(pub: Publication, *, can_delete: bool = False) -> dict[str, Any]:
    return {
        "id": pub.id,
        "title": pub.title,
        "title_en": pub.title_en,
        "publication_type": pub.publication_type,
        "publication_type_title": PUBLICATION_TYPES.get(pub.publication_type, "Другое"),
        "authors": pub.authors,
        "author_count": pub.author_count,
        "year": pub.year,
        "journal": pub.journal,
        "volume": pub.volume,
        "issue": pub.issue,
        "pages_from": pub.pages_from,
        "pages_to": pub.pages_to,
        "publisher": pub.publisher,
        "doi": pub.doi,
        "issn": pub.issn,
        "isbn": pub.isbn,
        "full_citation": pub.full_citation,
        "annotation": pub.annotation,
        "indexing": [
            {"code": code, "title": INDEXING_DATABASES.get(code, code)} for code in (pub.indexing or [])
        ],
        "data_source": pub.data_source,
        "data_source_title": SOURCE_TITLES.get(pub.data_source, pub.data_source),
        "needs_review": pub.needs_review,
        "staff_authors": [
            {"profile_id": link.profile_id, "full_name": link.full_name} for link in pub.authors_links
        ],
        "created_at": _iso(pub.created_at),
        "can_delete": can_delete,
    }


def found_dict(item: FoundPublication, *, can_decide: bool = False, can_confirm: bool = False, can_reject: bool | None = None, can_edit: bool | None = None) -> dict[str, Any]:
    raw = item.raw_data or {}
    return {
        "id": item.id,
        "profile_id": item.profile_id,
        "full_name": item.full_name,
        "title": item.title,
        "authors": item.authors,
        "doi": item.doi,
        "journal": raw_string(raw, "journal") or raw_string(raw, "journal_title"),
        "year": raw_year(raw),
        "source": item.source,
        "source_title": SOURCE_TITLES.get(item.source, item.source),
        "confidence_score": item.confidence_score,
        "match_method": item.match_method,
        "status": item.status,
        "publication_id": item.publication_id,
        "created_at": _iso(item.created_at),
        "decided_at": _iso(item.decided_at),
        "can_decide": can_decide or can_confirm,
        "can_confirm": can_confirm,
        "can_reject": can_decide if can_reject is None else can_reject,
        "can_edit": can_decide if can_edit is None else can_edit,
    }


def identifiers_dict(row: StaffIdentifiers | None) -> dict[str, str]:
    return {name: (getattr(row, name) if row is not None else "") for name in IDENTIFIER_FIELDS}


def job_dict(job: SearchJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "kind": job.kind,
        "status": job.status,
        "result": job.result or {},
        "error": job.error,
        "created_at": _iso(job.created_at),
        "started_at": _iso(job.started_at),
        "finished_at": _iso(job.finished_at),
    }
