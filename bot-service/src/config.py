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

    # --- MAX ---------------------------------------------------------------------------

    max_bot_token: str = Field(default="", alias="MAX_BOT_TOKEN")
    max_bot_username: str = Field(default="", alias="MAX_BOT_USERNAME")
    max_api_base: str = Field(
        default="https://platform-api.max.ru", alias="MAX_API_BASE"
    )

    max_webhook_secret: str = Field(default="", alias="MAX_WEBHOOK_SECRET")

    # --- Telegram ----------------------------------------------------------------------

    telegram_bot_token: str = Field(default="", alias="TELEGRAM_BOT_TOKEN")
    telegram_bot_username: str = Field(default="", alias="TELEGRAM_BOT_USERNAME")

    telegram_webhook_secret: str = Field(default="", alias="TELEGRAM_WEBHOOK_SECRET")
    webhook_max_body_bytes: int = Field(
        default=1024 * 1024, ge=1024, le=16 * 1024 * 1024, alias="WEBHOOK_MAX_BODY_BYTES"
    )

    telegram_max_messages_per_second: float = Field(
        default=25.0, alias="TELEGRAM_MAX_MESSAGES_PER_SECOND"
    )

    telegram_api_proxy: str = Field(default="", alias="TELEGRAM_API_PROXY")
    telegram_api_base: str = Field(default="", alias="TELEGRAM_API_BASE")
    # Семейство адресов для Bot API: auto / ipv4 / ipv6.
    # `api.telegram.org` резолвится и в A, и в AAAA. Если одно из семейств блокируется
    # молчаливым дропом TCP (пакеты не отвергаются, а теряются), попытка по нему висит до
    # таймаута. `auto` полагается на happy eyeballs aiohttp, явное значение убирает гонку.
    telegram_api_ip_family: str = Field(default="auto", alias="TELEGRAM_API_IP_FAMILY")

    telegram_api_timeout_seconds: float = Field(
        default=20.0, alias="TELEGRAM_API_TIMEOUT_SECONDS"
    )

    database_url: str = Field(default="", alias="DATABASE_URL")
    db_schema: str = Field(default="bot", alias="BOT_DB_SCHEMA")

    internal_service_token: str = Field(default="", alias="INTERNAL_SERVICE_TOKEN")

    priem_service_internal_url: str = Field(
        default="http://priem-service:8000", alias="PRIEM_SERVICE_INTERNAL_URL"
    )
    sender_service_internal_url: str = Field(
        default="http://sender-service:8007", alias="SENDER_SERVICE_INTERNAL_URL"
    )
    users_service_internal_url: str = Field(
        default="http://users-service:8010", alias="USERS_SERVICE_INTERNAL_URL"
    )
    internal_http_timeout_seconds: float = Field(
        default=10.0, alias="INTERNAL_HTTP_TIMEOUT_SECONDS"
    )

    auto_register_bot_users: bool = Field(
        default=False, alias="AUTO_REGISTER_BOT_USERS"
    )

    @model_validator(mode="after")
    def validate_production_security(self) -> Settings:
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
            "MAX_BOT_TOKEN",
            "MAX_BOT_USERNAME",
            "MAX_API_BASE",
            "MAX_WEBHOOK_SECRET",
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_BOT_USERNAME",
            "TELEGRAM_WEBHOOK_SECRET",
            "WEBHOOK_MAX_BODY_BYTES",
            "TELEGRAM_MAX_MESSAGES_PER_SECOND",
            "TELEGRAM_API_PROXY",
            "TELEGRAM_API_BASE",
            "TELEGRAM_API_IP_FAMILY",
            "TELEGRAM_API_TIMEOUT_SECONDS",
            "DATABASE_URL",
            "BOT_DB_SCHEMA",
            "INTERNAL_SERVICE_TOKEN",
            "PRIEM_SERVICE_INTERNAL_URL",
            "SENDER_SERVICE_INTERNAL_URL",
            "USERS_SERVICE_INTERNAL_URL",
            "INTERNAL_HTTP_TIMEOUT_SECONDS",
            "AUTO_REGISTER_BOT_USERS",
        )
    )


def get_settings() -> Settings:
    return _get_settings(_settings_cache_key())


@lru_cache
def _get_settings(_cache_key: tuple[str | None, ...]) -> Settings:
    return Settings()
