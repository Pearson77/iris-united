from __future__ import annotations

import os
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

    # Соседи. Адреса приходят из окружения — сервис не знает о них ничего,
    # кроме URL, и не импортирует чужой код.
    users_service_url: str = Field(
        default="http://users-service:8010", alias="USERS_SERVICE_INTERNAL_URL"
    )
    files_service_url: str = Field(
        default="http://files-service:8050", alias="FILES_SERVICE_INTERNAL_URL"
    )
    # Уведомления автору в MAX или Telegram отправляет sender-service: он знает
    # каналы и то, к какому мессенджеру привязан человек.
    sender_service_url: str = Field(
        default="http://sender-service:8007", alias="SENDER_SERVICE_INTERNAL_URL"
    )
    # Баллы «Инициативного студента»: резерв и списание под заявку на приз.
    proactive_service_url: str = Field(
        default="http://proactive-students:8100", alias="PROACTIVE_SERVICE_INTERNAL_URL"
    )
    upstream_timeout_seconds: float = Field(
        default=30.0, alias="REQUESTS_UPSTREAM_TIMEOUT_SECONDS"
    )
    # Фото к новости грузятся через files-service в хранилище; десяток снимков
    # по 10 МБ в общий таймаут не укладывается.
    upload_timeout_seconds: float = Field(
        default=180.0, alias="REQUESTS_UPLOAD_TIMEOUT_SECONDS"
    )

    # Потолки на вложения заявки. Держать согласованными с FILES_MAX_UPLOAD_BYTES
    # и client_max_body_size на edge: весь multipart приходит одним запросом.
    max_attachment_bytes: int = Field(
        default=15 * 1024 * 1024, alias="REQUESTS_MAX_ATTACHMENT_BYTES"
    )
    max_attachments: int = Field(default=10, ge=1, alias="REQUESTS_MAX_ATTACHMENTS")

    # Адрес портала (`https://irip24.ru`) для ссылки на заявку в уведомлении.
    # Пусто -- уведомление уходит без ссылки.
    public_base_url: str = Field(default="", alias="REQUESTS_PUBLIC_BASE_URL")

    internal_service_token: str = Field(default="", alias="INTERNAL_SERVICE_TOKEN")

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        if self.app_env.strip().lower() in {"prod", "production"}:
            if not self.internal_service_token.strip():
                raise ValueError("INTERNAL_SERVICE_TOKEN must be set in production")
        return self


def _settings_cache_key() -> tuple[str | None, ...]:
    return tuple(
        os.getenv(name)
        for name in (
            "DATABASE_URL",
            "APP_ENV",
            "USERS_SERVICE_INTERNAL_URL",
            "FILES_SERVICE_INTERNAL_URL",
            "SENDER_SERVICE_INTERNAL_URL",
            "PROACTIVE_SERVICE_INTERNAL_URL",
            "REQUESTS_UPSTREAM_TIMEOUT_SECONDS",
            "REQUESTS_UPLOAD_TIMEOUT_SECONDS",
            "REQUESTS_MAX_ATTACHMENT_BYTES",
            "REQUESTS_MAX_ATTACHMENTS",
            "REQUESTS_PUBLIC_BASE_URL",
            "INTERNAL_SERVICE_TOKEN",
        )
    )


def get_settings() -> Settings:
    return _get_settings(_settings_cache_key())


@lru_cache
def _get_settings(_cache_key: tuple[str | None, ...]) -> Settings:
    return Settings()
