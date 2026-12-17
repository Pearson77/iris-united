from __future__ import annotations

from application.interfaces.repositories import SnapshotRepositoryProtocol
from config import get_settings
from core.session import db_backend_kind


class HealthApplicationService:
    def __init__(
        self,
        snapshot_repository: SnapshotRepositoryProtocol,
    ) -> None:
        self._snapshot_repository = snapshot_repository

    def redis_status(self) -> dict[str, object]:
        """Возвращает состояние подключения к Redis."""
        url = get_settings().redis_url
        if not url:
            return {"status": "unconfigured"}
        try:
            from redis import Redis
        except Exception as exc:
            return {"status": "unavailable", "url": url, "error": str(exc)}
        try:
            client = Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)
            client.ping()
        except Exception as exc:
            return {"status": "error", "url": url, "error": str(exc)}
        return {"status": "ok", "url": url}

    def payload(self) -> dict[str, object]:
        """Формирует данные ответа."""
        settings = get_settings()
        latest_snapshot = self._snapshot_repository.latest()
        return {
            "status": "ok",
            "database": {
                "kind": db_backend_kind(),
                "snapshot_count": self._snapshot_repository.count(),
            },
            "redis": self.redis_status(),
            "last_sync": None
            if latest_snapshot is None
            else latest_snapshot.captured_at.isoformat(),
            "security": {
                "warnings": settings.security_warnings(),
            },
        }
