from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlparse


def _env_flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(slots=True)
class Settings:
    app_env: str = os.getenv("APP_ENV", os.getenv("ENVIRONMENT", "development"))
    database_url: str = os.getenv("DATABASE_URL", "sqlite+pysqlite:///./priem-iptip.db")
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    taskiq_broker_url: str = os.getenv("TASKIQ_BROKER_URL", redis_url)
    taskiq_schedule_source_url: str = os.getenv(
        "TASKIQ_SCHEDULE_SOURCE_URL", redis_url
    )

    bot_service_internal_url: str = os.getenv(
        "BOT_SERVICE_INTERNAL_URL", "http://bot-service:8020"
    )
    users_service_internal_url: str = os.getenv(
        "USERS_SERVICE_INTERNAL_URL", "http://users-service:8010"
    )
    internal_service_token: str = os.getenv("INTERNAL_SERVICE_TOKEN", "")
    mirea_api_timeout_seconds: int = int(os.getenv("MIREA_API_TIMEOUT_SECONDS", "20"))
    mirea_api_retry_count: int = int(os.getenv("MIREA_API_RETRY_COUNT", "3"))
    admission_sync_enabled: bool = _env_flag("ADMISSION_SYNC_ENABLED", False)
    sync_interval_seconds: int = int(os.getenv("SYNC_INTERVAL_SECONDS", "900"))
    final_snapshot_time: str = os.getenv("FINAL_SNAPSHOT_TIME", "23:55")
    app_timezone: str = os.getenv("APP_TIMEZONE", "Europe/Moscow")
    max_allowed_chat_ids: str = os.getenv("MAX_ALLOWED_CHAT_IDS", "")

    max_report_user_ids: str = os.getenv("MAX_REPORT_USER_IDS", "")
    export_storage_dir: str = os.getenv("EXPORT_STORAGE_DIR", "./data/exports")
    frontend_origins_raw: str = os.getenv(
        "FRONTEND_ORIGINS",
        "http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:5000,http://localhost:5000",
    )

    def allowed_chat_ids(self) -> list[str]:
        """Возвращает разрешённые идентификаторы чатов."""
        return [
            item.strip()
            for item in self.max_allowed_chat_ids.split(",")
            if item.strip()
        ]

    def report_user_ids(self) -> list[str]:
        """Возвращает получателей служебных отчётов."""
        return [
            item.strip() for item in self.max_report_user_ids.split(",") if item.strip()
        ]

    def frontend_origins(self) -> list[str]:
        """Возвращает разрешённые адреса фронтенда."""
        origins: list[str] = []
        for raw in self.frontend_origins_raw.split(","):
            value = raw.strip().rstrip("/")
            if value:
                origins.append(value)
        return origins

    def is_trusted_origin(self, origin: str | None) -> bool:
        if not origin:
            return False
        candidate = origin.strip().rstrip("/")
        parsed = urlparse(candidate)
        if parsed.scheme not in {"http", "https"}:
            return False
        return candidate in self.frontend_origins()

    def security_warnings(self) -> list[str]:
        """Возвращает предупреждения о настройках безопасности."""
        warnings: list[str] = []
        if not self.internal_service_token.strip():
            warnings.append("internal_service_token_unconfigured")
        if not self.frontend_origins():
            warnings.append("frontend_origins_unconfigured")
        elif "*" in self.frontend_origins():
            warnings.append("frontend_origins_wildcard")
        return warnings

    def validate_startup_security(self) -> None:
        if (
            self.app_env.strip().lower() in {"prod", "production"}
            and not self.internal_service_token.strip()
        ):
            raise RuntimeError("INTERNAL_SERVICE_TOKEN must be set for production")


def get_settings() -> Settings:
    return Settings()
