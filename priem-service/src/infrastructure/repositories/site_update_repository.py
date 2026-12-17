from __future__ import annotations

import json
from typing import Any

from ..database.connection import database_kind, session_scope


class SiteUpdateRepository:
    def add(self, payload: dict[str, object]) -> dict[str, object]:
        detected_at = str(payload.get("detected_at", ""))
        with session_scope() as conn:
            conn.execute(
                "INSERT INTO site_updates(detected_at, payload_json) VALUES (?, ?)",
                (detected_at, json.dumps(payload, ensure_ascii=False)),
            )
            if database_kind() == "postgresql":
                row = conn.execute(
                    "SELECT currval(pg_get_serial_sequence('site_updates', 'id')) AS id"
                ).fetchone()
            else:
                row = conn.execute("SELECT last_insert_rowid() AS id").fetchone()
        created = dict(payload)
        if row is not None:
            created["id"] = int(row["id"])
        return created

    def add_if_absent(
        self, payload: dict[str, object], state_key: str
    ) -> dict[str, object] | None:
        detected_at = str(payload.get("detected_at", ""))
        with session_scope() as conn:
            cursor = conn.execute(
                """
                INSERT INTO site_updates(detected_at, state_key, payload_json)
                VALUES (?, ?, ?)
                ON CONFLICT DO NOTHING
                """,
                (
                    detected_at,
                    state_key,
                    json.dumps(payload, ensure_ascii=False),
                ),
            )
            if cursor.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT id FROM site_updates WHERE state_key = ?", (state_key,)
            ).fetchone()
        created = dict(payload)
        if row is not None:
            created["id"] = int(row["id"])
        return created

    def update(self, update_id: int, payload: dict[str, object]) -> dict[str, object]:
        with session_scope() as conn:
            conn.execute(
                "UPDATE site_updates SET payload_json = ? WHERE id = ?",
                (json.dumps(payload, ensure_ascii=False), update_id),
            )
        updated = dict(payload)
        updated["id"] = update_id
        return updated

    def list(self) -> list[dict[str, object]]:
        with session_scope() as conn:
            rows = conn.execute(
                "SELECT id, payload_json FROM site_updates ORDER BY id DESC"
            ).fetchall()
        result: list[dict[str, object]] = []
        for row in rows:
            payload = json.loads(row["payload_json"])
            payload["id"] = int(row["id"])
            result.append(payload)
        return result

    def get(self, update_id: int) -> dict[str, object] | None:
        with session_scope() as conn:
            row = conn.execute(
                "SELECT id, payload_json FROM site_updates WHERE id = ?", (update_id,)
            ).fetchone()
        if row is None:
            return None
        payload: dict[str, Any] = json.loads(row["payload_json"])
        payload["id"] = int(row["id"])
        return payload

    def latest(self) -> dict[str, object] | None:
        with session_scope() as conn:
            row = conn.execute(
                "SELECT id, payload_json FROM site_updates ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        payload: dict[str, Any] = json.loads(row["payload_json"])
        payload["id"] = int(row["id"])
        return payload

    def count(self) -> int:
        with session_scope() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM site_updates").fetchone()
        return int(row["n"]) if row else 0
