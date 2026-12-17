from __future__ import annotations

import os
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    database_url: str = Field(default="", alias="DATABASE_URL")
    db_schema: str = Field(default="logs", alias="LOGS_DB_SCHEMA")

    rabbitmq_url: str = Field(default="", alias="RABBITMQ_URL")
    rabbitmq_exchange: str = Field(default="iris.events", alias="RABBITMQ_EXCHANGE")
    rabbitmq_queue: str = Field(
        default="logs-service.events", alias="RABBITMQ_QUEUE"
    )
    rabbitmq_routing_key_actions: str = Field(
        default="audit.actions", alias="RABBITMQ_ROUTING_KEY_ACTIONS"
    )
    rabbitmq_routing_key_hooks: str = Field(
        default="bot.hooks", alias="RABBITMQ_ROUTING_KEY_HOOKS"
    )

    internal_service_token: str = Field(default="", alias="INTERNAL_SERVICE_TOKEN")
    action_retention_days: int = Field(
        default=730, ge=30, alias="LOGS_ACTION_RETENTION_DAYS"
    )
    webhook_retention_days: int = Field(
        default=90, ge=7, alias="LOGS_WEBHOOK_RETENTION_DAYS"
    )


def _settings_cache_key() -> tuple[str | None, ...]:
    return tuple(
        os.getenv(name)
        for name in (
            "DATABASE_URL",
            "LOGS_DB_SCHEMA",
            "RABBITMQ_URL",
            "RABBITMQ_EXCHANGE",
            "RABBITMQ_QUEUE",
            "RABBITMQ_ROUTING_KEY_ACTIONS",
            "RABBITMQ_ROUTING_KEY_HOOKS",
            "INTERNAL_SERVICE_TOKEN",
            "LOGS_ACTION_RETENTION_DAYS",
            "LOGS_WEBHOOK_RETENTION_DAYS",
        )
    )


def get_settings() -> Settings:
    return _get_settings(_settings_cache_key())


@lru_cache
def _get_settings(_cache_key: tuple[str | None, ...]) -> Settings:
    return Settings()
