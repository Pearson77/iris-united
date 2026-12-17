from __future__ import annotations

import json
from datetime import datetime

from domain.models import DirectionSource
from core.datetime import utcnow
from ..database.connection import session_scope


def _encode(source: DirectionSource) -> str:
    return json.dumps(
        {
            "id": source.id,
            "name": source.name,
            "slug": source.slug,
            "source_url": source.source_url,
            "source_type": source.source_type,
            "competition_id": source.competition_id,
            "edu_level": source.edu_level,
            "edu_form_id": source.edu_form_id,
            "org_unit_id": source.org_unit_id,
            "target_plan": source.target_plan,
            "target_applications": source.target_applications,
            "enabled": source.enabled,
            "sort_order": source.sort_order,
            "created_at": source.created_at.isoformat() if source.created_at else None,
            "updated_at": source.updated_at.isoformat() if source.updated_at else None,
        },
        ensure_ascii=False,
    )


def _decode(payload: str) -> DirectionSource:
    data = json.loads(payload)
    return DirectionSource(
        id=data["id"],
        name=data["name"],
        slug=data["slug"],
        source_url=data["source_url"],
        source_type=data["source_type"],
        competition_id=data.get("competition_id"),
        edu_level=data.get("edu_level"),
        edu_form_id=data.get("edu_form_id"),
        org_unit_id=data.get("org_unit_id"),
        target_plan=data.get("target_plan"),
        target_applications=data.get("target_applications"),
        enabled=bool(data.get("enabled", True)),
        sort_order=int(data.get("sort_order", 0)),
        created_at=None
        if data.get("created_at") is None
        else datetime.fromisoformat(data["created_at"]),
        updated_at=None
        if data.get("updated_at") is None
        else datetime.fromisoformat(data["updated_at"]),
    )


class SourceRepository:
    def list(self) -> list[DirectionSource]:
        with session_scope() as conn:
            rows = conn.execute("SELECT payload_json FROM direction_sources").fetchall()
        items = [_decode(row["payload_json"]) for row in rows]
        return sorted(items, key=lambda item: (item.sort_order, item.name))

    def get(self, source_id: str) -> DirectionSource | None:
        with session_scope() as conn:
            row = conn.execute(
                "SELECT payload_json FROM direction_sources WHERE id = ?", (source_id,)
            ).fetchone()
        return None if row is None else _decode(row["payload_json"])

    def upsert(self, source: DirectionSource) -> DirectionSource:
        """Создаёт или обновляет запись."""
        source.updated_at = utcnow()
        source.created_at = source.created_at or utcnow()
        with session_scope() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO direction_sources(id, payload_json) VALUES (?, ?)",
                (source.id, _encode(source)),
            )
        return source

    def replace_all(self, sources: list[DirectionSource]) -> list[DirectionSource]:
        with session_scope() as conn:
            conn.execute("DELETE FROM direction_sources")
            for source in sources:
                source.created_at = source.created_at or utcnow()
                source.updated_at = source.updated_at or utcnow()
                conn.execute(
                    "INSERT OR REPLACE INTO direction_sources(id, payload_json) VALUES (?, ?)",
                    (source.id, _encode(source)),
                )
        return sources

    def count(self) -> int:
        with session_scope() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM direction_sources").fetchone()
        return int(row["n"]) if row else 0
