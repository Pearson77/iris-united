from __future__ import annotations

from typing import Any

from src.app_logger import get_app_logger


class ActionLogService:

    def __init__(self, repo: Any = None) -> None:
        self.repo = repo

    async def record(
        self,
        *,
        actor_type: str,
        actor_id: int | None,
        actor_name: str,
        action: str,
        entity_type: str,
        entity_id: int | None = None,
        summary: str = "",
        details_json: dict[str, Any] | None = None,
    ) -> None:
        get_app_logger().action(
            actor_type=actor_type,
            actor_id=actor_id,
            actor_name=actor_name,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            summary=summary,
            details_json=details_json or {},
        )
