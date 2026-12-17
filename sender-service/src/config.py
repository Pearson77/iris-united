from __future__ import annotations

import os
from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_PUBLIC_SITE_URL = "https://irip24.ru"
LEGACY_PUBLIC_SITE_URL = "https://iris.mirea.ru"


def normalize_public_site_url(value: str) -> str:
    """Нормализует адрес портала и мигрирует прежний production-домен."""
    normalized = value.strip().rstrip("/")
    if not normalized or normalized == LEGACY_PUBLIC_SITE_URL:
        return DEFAULT_PUBLIC_SITE_URL
    return normalized


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    max_registration_bot_url: str = Field(default="https://max.ru/iris_digital_bot", alias="MAX_REGISTRATION_BOT_URL")
    telegram_registration_bot_url: str = Field(default="https://t.me/Nano_IPTIP_bot", alias="TELEGRAM_REGISTRATION_BOT_URL")
    callback_group_ttl_seconds: int = Field(default=120, ge=30, le=3600, alias="CALLBACK_GROUP_TTL_SECONDS")
    birthday_enabled: bool = Field(default=False, alias="BIRTHDAY_ENABLED")
    birthday_max_bot_id: int = Field(default=0, ge=0, alias="BIRTHDAY_MAX_BOT_ID")
    birthday_tick_seconds: int = Field(default=30, ge=5, le=300, alias="BIRTHDAY_TICK_SECONDS")
    birthday_card_path: str = Field(default="/app/src/assets/birthday-student-20261022.png", alias="BIRTHDAY_CARD_PATH")

    app_env: str = Field(default="development", alias="APP_ENV")

    bot_service_internal_url: str = Field(
        default="http://bot-service:8020", alias="BOT_SERVICE_INTERNAL_URL"
    )

    telegram_service_internal_url: str = Field(
        default="http://bot-service:8020", alias="TELEGRAM_SERVICE_INTERNAL_URL"
    )
    telegram_enabled: bool = Field(default=True, alias="TELEGRAM_ENABLED")
    email_enabled: bool = Field(default=False, alias="EMAIL_ENABLED")

    users_service_internal_url: str = Field(
        default="http://users-service:8010", alias="USERS_SERVICE_INTERNAL_URL"
    )
    internal_service_token: str = Field(default="", alias="INTERNAL_SERVICE_TOKEN")
    admin_ids_raw: str = Field(default="", alias="ADMIN_IDS")

    login_attempt_limit: int = Field(default=20, alias="LOGIN_ATTEMPT_LIMIT")
    login_attempt_window_seconds: int = Field(
        default=3600, alias="LOGIN_ATTEMPT_WINDOW_SECONDS"
    )
    database_url: str = Field(default="", alias="DATABASE_URL")
    redis_url: str = Field(default="redis://redis:6379/0", alias="REDIS_URL")
    taskiq_broker_url: str = Field(default="", alias="TASKIQ_BROKER_URL")
    taskiq_schedule_source_url: str = Field(
        default="", alias="TASKIQ_SCHEDULE_SOURCE_URL"
    )

    recurrence_tick_seconds: int = Field(default=60, alias="RECURRENCE_TICK_SECONDS")
    # Периодическая сверка чатов с MAX. Вебхуки дают почти реальное время, сверка
    # чинит расхождения, накопленные, пока сервис лежал, -- поэтому редкая.
    chat_sync_interval_seconds: int = Field(
        default=900, alias="CHAT_SYNC_INTERVAL_SECONDS"
    )
    # Абсолютный потолок для вложений (инфраструктурный лимит). Точные ограничения
    # по типам (изображение 50 МБ, видео 250 МБ, файл 1 ГБ) применяются в
    # BroadcastAttachmentService и не могут превысить это значение.
    upload_max_file_size_bytes: int = Field(
        default=1024 * 1024 * 1024, alias="UPLOAD_MAX_FILE_SIZE_BYTES"
    )

    files_service_internal_url: str = Field(
        default="http://files-service:8050", alias="FILES_SERVICE_INTERNAL_URL"
    )
    # «Инициативный студент»: баллы за ответ на опрос из рассылки. Пусто — не сообщать.
    proactive_service_internal_url: str = Field(
        default="http://proactive-students:8100", alias="PROACTIVE_SERVICE_INTERNAL_URL"
    )

    # Адрес портала, с которого администратор откроет переписку по ссылке из
    # уведомления `/admin_help`. Даже пустая переменная окружения откатывается к
    # production-адресу: уведомление без ссылки не выполняет назначение команды.
    public_site_url: str = Field(
        default=DEFAULT_PUBLIC_SITE_URL, alias="PUBLIC_SITE_URL"
    )

    @property
    def admin_ids(self) -> list[str]:
        """Возвращает идентификаторы администраторов."""
        return [item.strip() for item in self.admin_ids_raw.split(",") if item.strip()]

    @model_validator(mode="after")
    def require_remote_database(self) -> Settings:
        if not self.database_url:
            self.database_url = os.getenv("PG_DSN", "")
        if not self.taskiq_broker_url:
            self.taskiq_broker_url = self.redis_url
        if not self.taskiq_schedule_source_url:
            self.taskiq_schedule_source_url = self.taskiq_broker_url
        self.public_site_url = normalize_public_site_url(self.public_site_url)
        if (
            self.app_env.strip().lower() in {"prod", "production"}
            and not self.internal_service_token.strip()
        ):
            raise ValueError("INTERNAL_SERVICE_TOKEN must be set in production")
        return self


def _settings_cache_key() -> tuple[str | None, ...]:
    return tuple(
        os.getenv(name)
        for name in (
            "APP_ENV",
            "BIRTHDAY_ENABLED", "BIRTHDAY_MAX_BOT_ID", "BIRTHDAY_TICK_SECONDS", "BIRTHDAY_CARD_PATH",
            "BOT_SERVICE_INTERNAL_URL",
            "TELEGRAM_SERVICE_INTERNAL_URL",
            "TELEGRAM_ENABLED",
            "EMAIL_ENABLED",
            "USERS_SERVICE_INTERNAL_URL",
            "INTERNAL_SERVICE_TOKEN",
            "ADMIN_IDS",
            "LOGIN_ATTEMPT_LIMIT",
            "LOGIN_ATTEMPT_WINDOW_SECONDS",
            "DATABASE_URL",
            "REDIS_URL",
            "TASKIQ_BROKER_URL",
            "TASKIQ_SCHEDULE_SOURCE_URL",
            "RECURRENCE_TICK_SECONDS",
            "UPLOAD_MAX_FILE_SIZE_BYTES",
            "FILES_SERVICE_INTERNAL_URL",
            "PROACTIVE_SERVICE_INTERNAL_URL",
            "PUBLIC_SITE_URL",
        )
    )


def get_settings() -> Settings:
    return _get_settings(_settings_cache_key())


@lru_cache
def _get_settings(_cache_key: tuple[str | None, ...]) -> Settings:
    return Settings()
