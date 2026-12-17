from __future__ import annotations

import os
from datetime import date
from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    app_env: str = Field(default="development", alias="APP_ENV")
    database_url: str = Field(default="", alias="DATABASE_URL")
    db_schema: str = Field(default="users", alias="USERS_DB_SCHEMA")

    internal_service_token: str = Field(default="", alias="INTERNAL_SERVICE_TOKEN")

    access_ttl_minutes: int = Field(default=15, alias="USERS_ACCESS_TTL_MINUTES")
    refresh_ttl_days: int = Field(default=30, alias="USERS_REFRESH_TTL_DAYS")
    cookie_secure: bool = Field(default=False, alias="USERS_COOKIE_SECURE")
    cookie_samesite: str = Field(default="lax", alias="USERS_COOKIE_SAMESITE")
    cookie_domain: str = Field(default="", alias="USERS_COOKIE_DOMAIN")

    bootstrap_admin_username: str = Field(default="", alias="ADMIN_USERNAME")
    bootstrap_admin_password: str = Field(default="", alias="ADMIN_PASSWORD")

    frontend_origins_raw: str = Field(default="", alias="FRONTEND_ORIGINS")

    files_service_internal_url: str = Field(
        default="http://files-service:8050", alias="FILES_SERVICE_INTERNAL_URL"
    )
    bot_service_internal_url: str = Field(
        default="http://bot-service:8020", alias="BOT_SERVICE_INTERNAL_URL"
    )
    sender_service_internal_url: str = Field(
        default="http://sender-service:8007", alias="SENDER_SERVICE_INTERNAL_URL"
    )
    proactive_service_internal_url: str = Field(
        default="http://proactive-students:8100", alias="PROACTIVE_SERVICE_INTERNAL_URL"
    )
    events_service_internal_url: str = Field(default="http://events-service:8060", alias="EVENTS_SERVICE_INTERNAL_URL")
    academic_cloud_share_url: str = Field(
        default="https://cloud.mirea.ru/index.php/s/GoACW4rgCFgeMbm", alias="ACADEMIC_CLOUD_SHARE_URL"
    )
    academic_reports_not_before: date = Field(
        default=date(2026, 9, 1), alias="ACADEMIC_REPORTS_NOT_BEFORE"
    )
    avatar_max_bytes: int = Field(
        default=5 * 1024 * 1024, alias="USERS_AVATAR_MAX_BYTES"
    )

    # Публичные имена ботов — из них собираются ссылки регистрации
    # (`https://t.me/<имя>?start=<токен>`). Токены живут здесь, поэтому и ссылку
    # собирает этот сервис: ходить за именем в bot-service ради строки в ответе
    # значило бы ставить выдачу ссылки в зависимость от его доступности, а право на
    # раздел «Боты» есть не у каждого, кто вправе регистрировать людей.
    # Пустое имя — канал в ссылках не участвует, отдаётся только токен.
    telegram_bot_username: str = Field(default="", alias="TELEGRAM_BOT_USERNAME")
    max_bot_username: str = Field(default="", alias="MAX_BOT_USERNAME")

    # Временное сокрытие персональных данных профиля: контактов, даты рождения и
    # личного номера. Данные остаются в БД и в схемах ответов — сервис просто
    # отдаёт их пустыми и игнорирует на записи, чтобы старый клиент не затёр их
    # пустотой. `false` возвращает прежнее поведение; на фронтенде тот же
    # переключатель живёт в `src/config/privacy.ts` и должен совпадать.
    # По умолчанию скрыто: забытая переменная окружения не должна раскрыть данные.
    hide_personal_fields: bool = Field(
        default=True, alias="USERS_HIDE_PERSONAL_FIELDS"
    )

    @model_validator(mode="after")
    def validate_production_security(self) -> Settings:
        if self.app_env.strip().lower() not in {"prod", "production"}:
            return self
        if not self.internal_service_token.strip():
            raise ValueError("INTERNAL_SERVICE_TOKEN must be set in production")
        if not self.cookie_secure:
            raise ValueError("USERS_COOKIE_SECURE must be true in production")
        origins = self.frontend_origins()
        if not origins or "*" in origins:
            raise ValueError("explicit FRONTEND_ORIGINS are required in production")
        return self

    def frontend_origins(self) -> list[str]:
        """Возвращает разрешённые адреса фронтенда."""
        origins: list[str] = []
        for raw in self.frontend_origins_raw.split(","):
            value = raw.strip().rstrip("/")
            if value:
                origins.append(value)
        return origins


def _settings_cache_key() -> tuple[str | None, ...]:
    return tuple(
        os.getenv(name)
        for name in (
            "DATABASE_URL",
            "APP_ENV",
            "USERS_DB_SCHEMA",
            "INTERNAL_SERVICE_TOKEN",
            "USERS_ACCESS_TTL_MINUTES",
            "USERS_REFRESH_TTL_DAYS",
            "USERS_COOKIE_SECURE",
            "USERS_COOKIE_SAMESITE",
            "USERS_COOKIE_DOMAIN",
            "ADMIN_USERNAME",
            "ADMIN_PASSWORD",
            "FRONTEND_ORIGINS",
            "FILES_SERVICE_INTERNAL_URL",
            "BOT_SERVICE_INTERNAL_URL",
            "SENDER_SERVICE_INTERNAL_URL",
            "PROACTIVE_SERVICE_INTERNAL_URL",
            "ACADEMIC_CLOUD_SHARE_URL",
            "ACADEMIC_REPORTS_NOT_BEFORE",
            "USERS_AVATAR_MAX_BYTES",
            "USERS_HIDE_PERSONAL_FIELDS",
            "TELEGRAM_BOT_USERNAME",
            "MAX_BOT_USERNAME",
        )
    )


def get_settings() -> Settings:
    return _get_settings(_settings_cache_key())


@lru_cache
def _get_settings(_cache_key: tuple[str | None, ...]) -> Settings:
    return Settings()
