from __future__ import annotations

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

    app_env: str = Field(default="development", alias="APP_ENV")
    database_url: str = Field(default="", alias="DATABASE_URL")
    db_schema: str = Field(default="science", alias="SCIENCE_DB_SCHEMA")

    # Соседи. Адреса приходят из окружения -- сервис не знает о них ничего,
    # кроме URL, и не импортирует чужой код.
    users_service_url: str = Field(
        default="http://users-service:8010", alias="USERS_SERVICE_INTERNAL_URL"
    )
    upstream_timeout_seconds: float = Field(
        default=30.0, alias="SCIENCE_UPSTREAM_TIMEOUT_SECONDS"
    )

    # Общий служебный токен для /internal/* соседей.
    internal_service_token: str = Field(default="", alias="INTERNAL_SERVICE_TOKEN")

    # --- Поиск статей во внешних источниках --------------------------------
    # ROR is an optional affiliation hint, not a discovery restriction.
    openalex_ror: str = Field(default="04qrtgy16", alias="SCIENCE_OPENALEX_ROR")
    # Адрес для «вежливого пула» OpenAlex и CrossRef (User-Agent mailto:).
    # Пусто -- запросы идут без него, просто медленнее.
    polite_email: str = Field(default="", alias="SCIENCE_POLITE_EMAIL")
    source_timeout_seconds: float = Field(default=30.0, alias="SCIENCE_SOURCE_TIMEOUT_SECONDS")

    # All four sources daily, Europe/Moscow hour; -1 disables scheduling.
    schedule_hour: int = Field(default=5, ge=-1, le=23, alias="SCIENCE_SCHEDULE_HOUR")
    # Как часто воркер смотрит в очередь заданий.
    worker_poll_seconds: float = Field(default=3.0, gt=0, alias="SCIENCE_WORKER_POLL_SECONDS")
    # Задание, которое «работает» дольше этого, считается брошенным упавшим
    # воркером и возвращается в очередь.
    worker_stale_minutes: int = Field(default=60, ge=1, alias="SCIENCE_WORKER_STALE_MINUTES")

    # Найденная статья с высокой уверенностью (>= 0.90) в исходном портале
    # подтверждалась сама. Здесь по умолчанию выключено: каждую находку
    # подтверждает автор или администрация на странице «Найденные статьи».
    auto_confirm: bool = Field(default=False, alias="SCIENCE_AUTO_CONFIRM")


@lru_cache
def get_settings() -> Settings:
    return Settings()
