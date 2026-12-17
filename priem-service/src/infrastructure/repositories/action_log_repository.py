from __future__ import annotations

from typing import Any

from app_logger import get_app_logger


def _as_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class ActionLogRepository:

    def add(self, payload: dict[str, object]) -> dict[str, object]:
        p = dict(payload or {})
        get_app_logger().action(
            actor_type=str(p.get("actor_type") or "system"),
            actor_id=_as_int(p.get("actor_id")),
            actor_name=str(p.get("actor_name") or "priem-service"),
            action=str(p.get("action") or "event")[:120],
            entity_type=str(p.get("entity_type") or "")[:120],
            entity_id=_as_int(p.get("entity_id")),
            summary=str(p.get("summary") or "")[:1000],
            details_json=p,
        )
        return payload

    def list(self) -> list[dict[str, object]]:
        return []

    def count(self) -> int:
        return 0
