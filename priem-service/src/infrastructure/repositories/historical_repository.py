from __future__ import annotations

import json
from datetime import date, datetime

from domain.models import HistoricalBaseline

from ..database.connection import database_kind, session_scope


def _date_value(value: date) -> date | str:
    return value if database_kind() == "postgresql" else value.isoformat()


def _encode(item: HistoricalBaseline) -> str:
    return json.dumps(
        {
            "id": item.id,
            "year": item.year,
            "snapshot_date": item.snapshot_date.isoformat(),
            "direction_name": item.direction_name,
            "direction_source_id": item.direction_source_id,
            "metric_key": item.metric_key,
            "metric_value": item.metric_value,
            "admission_type": item.admission_type,
            "source_file_name": item.source_file_name,
            "source_row_json": item.source_row_json,
            "imported_at": item.imported_at.isoformat() if item.imported_at else None,
        },
        ensure_ascii=False,
    )


def _decode(payload: str) -> HistoricalBaseline:
    data = json.loads(payload)
    return HistoricalBaseline(
        id=data.get("id"),
        year=int(data["year"]),
        snapshot_date=date.fromisoformat(data["snapshot_date"]),
        direction_name=data["direction_name"],
        direction_source_id=data.get("direction_source_id"),
        metric_key=data["metric_key"],
        metric_value=float(data["metric_value"]),
        admission_type=data.get("admission_type") or "budget",
        source_file_name=data.get("source_file_name"),
        source_row_json=dict(data.get("source_row_json") or {}),
        imported_at=None
        if data.get("imported_at") is None
        else datetime.fromisoformat(data["imported_at"]),
    )


class HistoricalRepository:
    def add_many(self, items: list[HistoricalBaseline]) -> list[HistoricalBaseline]:
        with session_scope() as conn:
            for item in items:
                conn.execute(
                    """
                    INSERT INTO historical_baselines(
                        year, snapshot_date, admission_type, direction_name,
                        direction_source_id, metric_key, metric_value, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.year,
                        _date_value(item.snapshot_date),
                        item.admission_type,
                        item.direction_name,
                        item.direction_source_id,
                        item.metric_key,
                        item.metric_value,
                        _encode(item),
                    ),
                )
        return items

    def list_for_day(
        self, snapshot_date: date, year: int, admission_type: str
    ) -> list[HistoricalBaseline]:
        try:
            baseline_date = snapshot_date.replace(year=year)
        except ValueError:
            return []
        with session_scope() as conn:
            rows = conn.execute(
                """
                SELECT id, payload_json
                FROM historical_baselines
                WHERE year = ?
                  AND admission_type = ?
                  AND snapshot_date = ?
                ORDER BY direction_name, metric_key, id
                """,
                (year, admission_type, _date_value(baseline_date)),
            ).fetchall()
        result = []
        for row in rows:
            item = _decode(row["payload_json"])
            item.id = int(row["id"])
            result.append(item)
        return result

    def list(self) -> list[HistoricalBaseline]:
        with session_scope() as conn:
            rows = conn.execute(
                "SELECT id, payload_json FROM historical_baselines ORDER BY id"
            ).fetchall()
        result = []
        for row in rows:
            item = _decode(row["payload_json"])
            item.id = int(row["id"])
            result.append(item)
        return result

    def delete(self, baseline_id: int) -> bool:
        with session_scope() as conn:
            cursor = conn.execute(
                "DELETE FROM historical_baselines WHERE id = ?", (baseline_id,)
            )
            return cursor.rowcount > 0

    def count(self) -> int:
        with session_scope() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM historical_baselines"
            ).fetchone()
        return int(row["n"]) if row else 0
