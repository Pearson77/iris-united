from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="API_GATEWAY_",
        env_file=".env",
        extra="ignore",
    )

    service_name: str = "IRIP24 API Gateway"
    service_version: str = "2.0.0"

    users_service_url: str = "http://users-service:8010"
    priem_service_url: str = "http://priem-service:8000"
    sender_service_url: str = "http://sender-service:8007"
    bot_service_url: str = "http://bot-service:8020"
    logs_service_url: str = "http://logs-service:8030"
    files_service_url: str = "http://files-service:8050"
    events_service_url: str = "http://events-service:8060"
    requests_service_url: str = "http://requests-service:8070"
    proactive_service_url: str = "http://proactive-students:8100"
    science_service_url: str = "http://science-service:8110"

    redis_url: str = "redis://redis:6379/0"
    redis_required: bool = False
    cache_ttl_seconds: int = Field(default=15, ge=0, le=3600)
    openapi_cache_ttl_seconds: int = Field(default=60, ge=0, le=3600)
    cache_max_body_bytes: int = Field(default=2 * 1024 * 1024, ge=1024)

    rate_limit_requests: int = Field(default=120, ge=1)
    rate_limit_window_seconds: int = Field(default=60, ge=1)
    auth_rate_limit_requests: int = Field(default=20, ge=1)
    webhook_rate_limit_requests: int = Field(default=300, ge=1)

    connect_timeout_seconds: float = Field(default=5.0, gt=0)
    request_timeout_seconds: float = Field(default=180.0, gt=0)
    health_timeout_seconds: float = Field(default=3.0, gt=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()
