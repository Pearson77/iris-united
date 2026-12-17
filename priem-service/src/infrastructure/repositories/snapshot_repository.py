from __future__ import annotations

import json
from datetime import date, datetime

from domain.models import DailySnapshot

from ..database.connection import database_kind, session_scope


def _db_value(value: date | datetime) -> date | datetime | str:
    return value if database_kind() == "postgresql" else value.isoformat()


def _encode(item: DailySnapshot) -> str:
    return json.dumps(
        {
            "direction_source_id": item.direction_source_id,
            "snapshot_date": item.snapshot_date.isoformat(),
            "captured_at": item.captured_at.isoformat(),
            "source_updated_at": item.source_updated_at.isoformat()
            if item.source_updated_at
            else None,
            "total_applications": item.total_applications,
            "priority_1_count": item.priority_1_count,
            "priority_2_count": item.priority_2_count,
            "consent_count": item.consent_count,
            "original_priority_1_count": item.original_priority_1_count,
            "original_priority_2_count": item.original_priority_2_count,
            "consent_priority_1_count": item.consent_priority_1_count,
            "consent_priority_2_count": item.consent_priority_2_count,
            "plan": item.plan,
            "target_plan": item.target_plan,
            "target_applications": item.target_applications,
            "app_original_count": item.app_original_count,
            "is_final_for_day": item.is_final_for_day,
            "verification_status": item.verification_status,
            "verification_notes": item.verification_notes,
        },
        ensure_ascii=False,
    )


def _decode(payload: str) -> DailySnapshot:
    data = json.loads(payload)
    return DailySnapshot(
        direction_source_id=data["direction_source_id"],
        snapshot_date=date.fromisoformat(data["snapshot_date"]),
        captured_at=datetime.fromisoformat(data["captured_at"]),
        source_updated_at=None
        if data.get("source_updated_at") is None
        else datetime.fromisoformat(data["source_updated_at"]),
        total_applications=int(data["total_applications"]),
        priority_1_count=int(data["priority_1_count"]),
        priority_2_count=int(data["priority_2_count"]),
        consent_count=int(data["consent_count"]),
        original_priority_1_count=int(data["original_priority_1_count"]),
        original_priority_2_count=int(data["original_priority_2_count"]),
        consent_priority_1_count=int(data.get("consent_priority_1_count", 0)),
        consent_priority_2_count=int(data.get("consent_priority_2_count", 0)),
        plan=data.get("plan"),
        target_plan=data.get("target_plan"),
        target_applications=int(data.get("target_applications", 0)),
        app_original_count=data.get("app_original_count"),
        is_final_for_day=bool(data.get("is_final_for_day", False)),
        verification_status=data.get("verification_status", "verified"),
        verification_notes=list(data.get("verification_notes", [])),
    )


class SnapshotRepository:
    # Таблица со срезами бюджетного приёма; PaidSnapshotRepository хранит
    # аналогичные срезы платного приёма в своей таблице.
    _table = "snapshots"

    def add(self, snapshot: DailySnapshot) -> DailySnapshot:
        with session_scope() as conn:
            conn.execute(
                f"""
                INSERT INTO {self._table}(direction_source_id, snapshot_date, captured_at, payload_json)
                VALUES (?, ?, ?, ?)
                """,
                (
                    snapshot.direction_source_id,
                    _db_value(snapshot.snapshot_date),
                    _db_value(snapshot.captured_at),
                    _encode(snapshot),
                ),
            )
        return snapshot

    def all(self) -> list[DailySnapshot]:
        with session_scope() as conn:
            rows = conn.execute(
                f"SELECT payload_json FROM {self._table} ORDER BY snapshot_date, captured_at, id"
            ).fetchall()
        return [_decode(row["payload_json"]) for row in rows]

    def list_by_source(self, source_id: str) -> list[DailySnapshot]:
        with session_scope() as conn:
            rows = conn.execute(
                f"""
                SELECT payload_json
                FROM {self._table}
                WHERE direction_source_id = ?
                ORDER BY snapshot_date, captured_at, id
                """,
                (source_id,),
            ).fetchall()
        return [_decode(row["payload_json"]) for row in rows]

    def list_by_date(self, snapshot_date: date) -> list[DailySnapshot]:
        with session_scope() as conn:
            rows = conn.execute(
                f"""
                SELECT payload_json
                FROM {self._table}
                WHERE snapshot_date = ?
                ORDER BY captured_at, id
                """,
                (_db_value(snapshot_date),),
            ).fetchall()
        return [_decode(row["payload_json"]) for row in rows]

    def latest(self) -> DailySnapshot | None:
        with session_scope() as conn:
            row = conn.execute(
                f"""
                SELECT payload_json
                FROM {self._table}
                ORDER BY snapshot_date DESC, captured_at DESC, id DESC
                LIMIT 1
                """
            ).fetchone()
        return None if row is None else _decode(row["payload_json"])

    def latest_for_day(self, snapshot_date: date) -> list[DailySnapshot]:
        return self.list_by_date(snapshot_date)

    def count(self) -> int:
        with session_scope() as conn:
            row = conn.execute(f"SELECT COUNT(*) AS n FROM {self._table}").fetchone()
        return int(row["n"]) if row else 0


class PaidSnapshotRepository(SnapshotRepository):
    _table = "paid_snapshots"
